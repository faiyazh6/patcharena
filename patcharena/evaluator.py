"""Core patch evaluation engine.

Each candidate is applied to a disposable Git worktree based on the target
repository's committed HEAD. The requested check command is executed without a
shell, then the worktree is removed.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
import os
import shlex
import subprocess
import tempfile
import time
from typing import Any


MAX_PATCH_BYTES = 1_000_000
MAX_OUTPUT_CHARS = 24_000
DEFAULT_TIMEOUT_SECONDS = 120
MAX_TIMEOUT_SECONDS = 600


class EvaluationError(ValueError):
    """Raised when an evaluation request is invalid."""


@dataclass
class CandidateResult:
    name: str
    patch_applied: bool
    passed: bool
    exit_code: int | None
    timed_out: bool
    duration_ms: int
    changed_files: list[str]
    additions: int
    deletions: int
    diff_stat: str
    stdout: str
    stderr: str
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _run(
    args: list[str],
    *,
    cwd: Path,
    timeout: int = 30,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        input=input_text,
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )


def resolve_repository(path_text: str) -> Path:
    if not path_text or not path_text.strip():
        raise EvaluationError("Choose a Git repository first.")

    candidate = Path(path_text).expanduser().resolve()
    if not candidate.is_dir():
        raise EvaluationError("The repository path does not exist or is not a directory.")

    probe = _run(["git", "rev-parse", "--show-toplevel"], cwd=candidate)
    if probe.returncode != 0:
        raise EvaluationError("That directory is not inside a Git repository.")
    return Path(probe.stdout.strip()).resolve()


def parse_check_command(command: str) -> list[str]:
    if not command or not command.strip():
        raise EvaluationError("Add a test or check command to run.")
    try:
        parts = shlex.split(command)
    except ValueError as exc:
        raise EvaluationError(f"The check command could not be parsed: {exc}") from exc
    if not parts:
        raise EvaluationError("Add a test or check command to run.")
    return parts


def _truncate(text: str) -> str:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    omitted = len(text) - MAX_OUTPUT_CHARS
    return text[:MAX_OUTPUT_CHARS] + f"\n\n… {omitted:,} characters omitted"


def _diff_metrics(worktree: Path) -> tuple[list[str], int, int, str]:
    names = _run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACDMRT"],
        cwd=worktree,
    )
    numstat = _run(["git", "diff", "--cached", "--numstat"], cwd=worktree)
    stat = _run(["git", "diff", "--cached", "--stat"], cwd=worktree)

    additions = 0
    deletions = 0
    for line in numstat.stdout.splitlines():
        columns = line.split("\t", 2)
        if len(columns) < 2:
            continue
        if columns[0].isdigit():
            additions += int(columns[0])
        if columns[1].isdigit():
            deletions += int(columns[1])

    files = [line for line in names.stdout.splitlines() if line.strip()]
    return files, additions, deletions, stat.stdout.strip()


def evaluate_candidate(
    repository: Path,
    *,
    name: str,
    patch: str,
    check_args: list[str],
    timeout_seconds: int,
) -> CandidateResult:
    if not patch.strip():
        return CandidateResult(
            name=name,
            patch_applied=False,
            passed=False,
            exit_code=None,
            timed_out=False,
            duration_ms=0,
            changed_files=[],
            additions=0,
            deletions=0,
            diff_stat="",
            stdout="",
            stderr="",
            error="This candidate has no patch.",
        )
    if len(patch.encode("utf-8")) > MAX_PATCH_BYTES:
        return CandidateResult(
            name=name,
            patch_applied=False,
            passed=False,
            exit_code=None,
            timed_out=False,
            duration_ms=0,
            changed_files=[],
            additions=0,
            deletions=0,
            diff_stat="",
            stdout="",
            stderr="",
            error="Patch is larger than the 1 MB evaluation limit.",
        )

    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="patcharena-") as temporary_root:
        worktree = Path(temporary_root) / "candidate"
        add_result = _run(
            ["git", "worktree", "add", "--detach", str(worktree), "HEAD"],
            cwd=repository,
            timeout=60,
        )
        if add_result.returncode != 0:
            return CandidateResult(
                name=name,
                patch_applied=False,
                passed=False,
                exit_code=None,
                timed_out=False,
                duration_ms=int((time.monotonic() - started) * 1000),
                changed_files=[],
                additions=0,
                deletions=0,
                diff_stat="",
                stdout="",
                stderr=_truncate(add_result.stderr),
                error="Git could not create an isolated worktree.",
            )

        try:
            apply_result = _run(
                ["git", "apply", "--index", "--whitespace=nowarn", "-"],
                cwd=worktree,
                timeout=60,
                input_text=patch,
            )
            if apply_result.returncode != 0:
                return CandidateResult(
                    name=name,
                    patch_applied=False,
                    passed=False,
                    exit_code=None,
                    timed_out=False,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    changed_files=[],
                    additions=0,
                    deletions=0,
                    diff_stat="",
                    stdout=_truncate(apply_result.stdout),
                    stderr=_truncate(apply_result.stderr),
                    error="The patch did not apply cleanly to the committed HEAD.",
                )

            files, additions, deletions, diff_stat = _diff_metrics(worktree)
            timed_out = False
            try:
                check = _run(
                    check_args,
                    cwd=worktree,
                    timeout=timeout_seconds,
                )
                exit_code = check.returncode
                stdout = check.stdout
                stderr = check.stderr
            except subprocess.TimeoutExpired as exc:
                timed_out = True
                exit_code = None
                stdout = exc.stdout or ""
                stderr = exc.stderr or ""
                if isinstance(stdout, bytes):
                    stdout = stdout.decode(errors="replace")
                if isinstance(stderr, bytes):
                    stderr = stderr.decode(errors="replace")

            return CandidateResult(
                name=name,
                patch_applied=True,
                passed=exit_code == 0 and not timed_out,
                exit_code=exit_code,
                timed_out=timed_out,
                duration_ms=int((time.monotonic() - started) * 1000),
                changed_files=files,
                additions=additions,
                deletions=deletions,
                diff_stat=diff_stat,
                stdout=_truncate(stdout),
                stderr=_truncate(stderr),
                error=(
                    f"The check exceeded the {timeout_seconds}-second timeout."
                    if timed_out
                    else None
                ),
            )
        finally:
            _run(
                ["git", "worktree", "remove", "--force", str(worktree)],
                cwd=repository,
                timeout=60,
            )
            _run(["git", "worktree", "prune"], cwd=repository)


def evaluate_request(payload: dict[str, Any]) -> dict[str, Any]:
    repository = resolve_repository(str(payload.get("repositoryPath", "")))
    check_args = parse_check_command(str(payload.get("checkCommand", "")))

    raw_timeout = payload.get("timeoutSeconds", DEFAULT_TIMEOUT_SECONDS)
    try:
        timeout_seconds = int(raw_timeout)
    except (TypeError, ValueError) as exc:
        raise EvaluationError("Timeout must be a number of seconds.") from exc
    timeout_seconds = max(1, min(timeout_seconds, MAX_TIMEOUT_SECONDS))

    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or len(candidates) != 2:
        raise EvaluationError("Exactly two candidates are required.")

    results = []
    for index, candidate in enumerate(candidates):
        if not isinstance(candidate, dict):
            raise EvaluationError("Each candidate must contain a name and patch.")
        default_name = "Candidate A" if index == 0 else "Candidate B"
        results.append(
            evaluate_candidate(
                repository,
                name=str(candidate.get("name") or default_name)[:80],
                patch=str(candidate.get("patch") or ""),
                check_args=check_args,
                timeout_seconds=timeout_seconds,
            ).to_dict()
        )

    return {
        "repository": str(repository),
        "commit": _run(["git", "rev-parse", "HEAD"], cwd=repository).stdout.strip(),
        "checkCommand": shlex.join(check_args),
        "results": results,
    }
