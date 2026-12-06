# PatchArena

**Evidence before instinct.** PatchArena is a local developer tool for comparing two proposed code patches against the same repository, commit, and check command. It creates disposable Git worktrees, applies each patch independently, runs the checks, and gives a human reviewer a focused place to record the final decision.

![PatchArena status](https://img.shields.io/badge/status-MVP-1f765f) ![Python](https://img.shields.io/badge/python-3.10%2B-155343) ![License](https://img.shields.io/badge/license-MIT-eb7c63)

## Why this exists

AI coding tools can produce multiple plausible answers in seconds. Reviewing them still requires careful engineering judgment: Does the patch apply? Do the tests pass? Is the change appropriately scoped? Does it hide a deeper error?

PatchArena makes that comparison reproducible. The machine gathers evidence; the human makes the call.

## Current features

- Compare exactly two unified Git diffs.
- Evaluate both candidates from the target repository's committed `HEAD`.
- Isolate changes in disposable Git worktrees.
- Run one identical, shell-free check command for each candidate.
- Capture exit status, duration, changed files, diff size, and output.
- Record a winner, evaluation criteria, and rationale.
- Browse locally saved evaluation history.
- Try the complete workflow using a built-in demo repository.
- Run without third-party runtime dependencies.

## Quick start

Requirements: Python 3.10+ and Git.

```bash
git clone <your-repository-url>
cd patcharena
python3 -m patcharena
```

Open [http://127.0.0.1:8080](http://127.0.0.1:8080), choose **Load the guided demo**, and run both candidates.

To use another port:

```bash
python3 -m patcharena --port 9000
```

## Running an evaluation

1. Commit the base version of the project you want to evaluate.
2. Enter its local path and the task being solved.
3. Enter a check command such as `python3 -m pytest -q` or `npm test`.
4. Paste two unified diffs, produced for example by `git diff`.
5. Run both candidates and review the evidence.
6. Record which response is better and why.

PatchArena reads from committed `HEAD`. Existing uncommitted edits in the target working directory are not copied into candidate worktrees.

## Architecture

```text
Browser UI
   │ JSON over localhost
   ▼
Python HTTP server ─────► JSON run/review store
   │
   ├──► Candidate A temporary Git worktree ──► check command
   │
   └──► Candidate B temporary Git worktree ──► check command
```

The application deliberately uses Python's standard library for the MVP. The frontend is plain HTML, CSS, and JavaScript served by the same local process. The core evaluator is kept separate from the HTTP layer so it can later power a CLI, job queue, or hosted service.

## Safety model

PatchArena uses disposable Git worktrees to protect the target working tree from candidate changes. It also parses the check command without invoking a shell, so shell operators such as pipes and redirections are not interpreted.

The check command still executes as your local user and candidate code may be untrusted. Only evaluate code you trust. Container-based execution with explicit CPU, memory, filesystem, and network limits is the highest-priority roadmap item before evaluating unknown third-party patches.

## Development

Run the tests:

```bash
python3 -m pytest
```

The repository contains no generated frontend build artifacts and does not require an install step for development.

## Roadmap

- Docker or sandboxed runners with resource limits.
- Import candidate patches directly from GitHub pull requests.
- Per-repository evaluation profiles and multiple check commands.
- Rubric scoring and blinded candidate order.
- Generated adversarial tests for edge-case discovery.
- Exportable Markdown evaluation reports.
- Aggregate model and task-type performance dashboards.

## License

MIT
