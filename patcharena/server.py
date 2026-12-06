"""Dependency-free web server for PatchArena."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import difflib
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import subprocess
import threading
import uuid
from typing import Any
from urllib.parse import urlparse

from .evaluator import EvaluationError, evaluate_request


PACKAGE_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_ROOT.parent
STATIC_ROOT = PACKAGE_ROOT / "static"
DEFAULT_DATA_ROOT = PROJECT_ROOT / "data"
MAX_REQUEST_BYTES = 2_500_000


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def safe_identifier(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "", value)[:80]


class JsonStore:
    def __init__(self, root: Path):
        self.root = root
        self.runs = root / "runs"
        self.reviews = root / "reviews"
        self.runs.mkdir(parents=True, exist_ok=True)
        self.reviews.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def save_run(self, payload: dict[str, Any]) -> dict[str, Any]:
        run_id = uuid.uuid4().hex[:12]
        document = {
            "id": run_id,
            "createdAt": utc_now(),
            "task": str(payload.get("task") or "Untitled comparison")[:500],
            "repository": payload["evaluation"]["repository"],
            "commit": payload["evaluation"]["commit"],
            "checkCommand": payload["evaluation"]["checkCommand"],
            "results": payload["evaluation"]["results"],
        }
        self._write(self.runs / f"{run_id}.json", document)
        return document

    def save_review(self, payload: dict[str, Any]) -> dict[str, Any]:
        run_id = safe_identifier(str(payload.get("runId") or ""))
        if not run_id or not (self.runs / f"{run_id}.json").exists():
            raise EvaluationError("The evaluation run could not be found.")
        winner = str(payload.get("winner") or "")
        if winner not in {"A", "B", "Tie", "Neither"}:
            raise EvaluationError("Choose Candidate A, Candidate B, Tie, or Neither.")
        document = {
            "id": uuid.uuid4().hex[:12],
            "runId": run_id,
            "createdAt": utc_now(),
            "winner": winner,
            "rationale": str(payload.get("rationale") or "")[:5000],
            "criteria": payload.get("criteria") if isinstance(payload.get("criteria"), list) else [],
        }
        self._write(self.reviews / f"{document['id']}.json", document)
        return document

    def list_runs(self) -> list[dict[str, Any]]:
        reviews_by_run: dict[str, dict[str, Any]] = {}
        for path in self.reviews.glob("*.json"):
            try:
                review = json.loads(path.read_text(encoding="utf-8"))
                reviews_by_run[review["runId"]] = review
            except (OSError, json.JSONDecodeError, KeyError):
                continue

        runs: list[dict[str, Any]] = []
        for path in self.runs.glob("*.json"):
            try:
                run = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            run["review"] = reviews_by_run.get(run.get("id"))
            runs.append(run)
        runs.sort(key=lambda item: item.get("createdAt", ""), reverse=True)
        return runs[:50]

    def _write(self, path: Path, document: dict[str, Any]) -> None:
        temporary = path.with_suffix(".tmp")
        encoded = json.dumps(document, indent=2, ensure_ascii=False)
        with self._lock:
            temporary.write_text(encoded, encoding="utf-8")
            temporary.replace(path)


BASE_CALCULATOR = '''"""Small calculator with two deliberately missing edge cases."""


def divide(a, b):
    return a / b


def percentage(part, total):
    return (part / total) * 100
'''

CANDIDATE_A_CALCULATOR = '''"""Small calculator with two deliberately missing edge cases."""


def divide(a, b):
    if b == 0:
        return None
    return a / b


def percentage(part, total):
    if total == 0:
        return 0
    return (part / total) * 100
'''

CANDIDATE_B_CALCULATOR = '''"""Small calculator with two deliberately missing edge cases."""


def divide(a, b):
    try:
        return a / b
    except Exception:
        return 0


def percentage(part, total):
    return (part / total) * 100
'''

DEMO_TESTS = '''import unittest

from calculator import divide, percentage


class CalculatorTests(unittest.TestCase):
    def test_divide(self):
        self.assertEqual(divide(12, 3), 4)

    def test_divide_by_zero_has_no_numeric_answer(self):
        self.assertIsNone(divide(5, 0))

    def test_percentage(self):
        self.assertEqual(percentage(25, 200), 12.5)

    def test_percentage_of_empty_total(self):
        self.assertEqual(percentage(5, 0), 0)


if __name__ == "__main__":
    unittest.main()
'''


def make_patch(before: str, after: str, filename: str) -> str:
    return "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=f"a/{filename}",
            tofile=f"b/{filename}",
        )
    )


def ensure_demo_repository(data_root: Path) -> dict[str, Any]:
    repository = data_root / "demo-repository"
    git_directory = repository / ".git"
    if not git_directory.exists():
        (repository / "tests").mkdir(parents=True, exist_ok=True)
        (repository / "calculator.py").write_text(BASE_CALCULATOR, encoding="utf-8")
        (repository / "tests" / "test_calculator.py").write_text(DEMO_TESTS, encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=repository, check=True)
        subprocess.run(["git", "config", "user.name", "PatchArena Demo"], cwd=repository, check=True)
        subprocess.run(
            ["git", "config", "user.email", "demo@patcharena.local"],
            cwd=repository,
            check=True,
        )
        subprocess.run(["git", "add", "."], cwd=repository, check=True)
        subprocess.run(
            ["git", "commit", "-q", "-m", "Create calculator demo"],
            cwd=repository,
            check=True,
        )
    return {
        "repositoryPath": str(repository),
        "task": "Handle zero-valued denominators without hiding unrelated errors.",
        "checkCommand": "python3 -m unittest discover -s tests -v",
        "candidateA": {
            "name": "Guard clauses",
            "patch": make_patch(BASE_CALCULATOR, CANDIDATE_A_CALCULATOR, "calculator.py"),
        },
        "candidateB": {
            "name": "Broad exception handler",
            "patch": make_patch(BASE_CALCULATOR, CANDIDATE_B_CALCULATOR, "calculator.py"),
        },
    }


class PatchArenaServer(ThreadingHTTPServer):
    def __init__(self, address: tuple[str, int], data_root: Path):
        super().__init__(address, PatchArenaHandler)
        self.store = JsonStore(data_root)
        self.data_root = data_root


class PatchArenaHandler(BaseHTTPRequestHandler):
    server: PatchArenaServer

    def log_message(self, format_string: str, *args: Any) -> None:
        print(f"[{self.log_date_time_string()}] {format_string % args}")

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/api/health":
            self._json({"status": "ok", "version": "0.1.0"})
            return
        if path == "/api/demo":
            try:
                self._json(ensure_demo_repository(self.server.data_root))
            except (OSError, subprocess.SubprocessError) as exc:
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, f"Could not create the demo: {exc}")
            return
        if path == "/api/runs":
            self._json({"runs": self.server.store.list_runs()})
            return
        self._serve_static(path)

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            payload = self._read_json()
            if path == "/api/evaluate":
                evaluation = evaluate_request(payload)
                run = self.server.store.save_run(
                    {"task": payload.get("task"), "evaluation": evaluation}
                )
                self._json(run, status=HTTPStatus.CREATED)
                return
            if path == "/api/reviews":
                review = self.server.store.save_review(payload)
                self._json(review, status=HTTPStatus.CREATED)
                return
            self._error(HTTPStatus.NOT_FOUND, "Route not found.")
        except EvaluationError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
        except json.JSONDecodeError:
            self._error(HTTPStatus.BAD_REQUEST, "The request body is not valid JSON.")
        except ValueError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
        except Exception as exc:  # keep the local UI useful while preserving server logs
            print(f"Unhandled request error: {exc!r}")
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "The evaluation could not be completed.")

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ValueError("Invalid Content-Length header.") from exc
        if length <= 0:
            raise ValueError("A JSON request body is required.")
        if length > MAX_REQUEST_BYTES:
            raise ValueError("The request is larger than the 2.5 MB limit.")
        decoded = self.rfile.read(length).decode("utf-8")
        payload = json.loads(decoded)
        if not isinstance(payload, dict):
            raise ValueError("The request body must be a JSON object.")
        return payload

    def _json(self, payload: Any, *, status: HTTPStatus = HTTPStatus.OK) -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status.value)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def _error(self, status: HTTPStatus, message: str) -> None:
        self._json({"error": message}, status=status)

    def _serve_static(self, request_path: str) -> None:
        relative = "index.html" if request_path in {"", "/"} else request_path.lstrip("/")
        candidate = (STATIC_ROOT / relative).resolve()
        try:
            candidate.relative_to(STATIC_ROOT.resolve())
        except ValueError:
            self._error(HTTPStatus.NOT_FOUND, "File not found.")
            return
        if not candidate.is_file():
            self._error(HTTPStatus.NOT_FOUND, "File not found.")
            return

        content_types = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".svg": "image/svg+xml",
        }
        encoded = candidate.read_bytes()
        self.send_response(HTTPStatus.OK.value)
        self.send_header("Content-Type", content_types.get(candidate.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the PatchArena local web application.")
    parser.add_argument("--host", default="127.0.0.1", help="Host interface (default: 127.0.0.1)")
    parser.add_argument("--port", default=8080, type=int, help="Port (default: 8080)")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_ROOT,
        help="Directory for local runs and reviews",
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    server = PatchArenaServer((args.host, args.port), args.data_dir.resolve())
    print(f"PatchArena is running at http://{args.host}:{args.port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping PatchArena.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
