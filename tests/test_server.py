import json
from pathlib import Path

from patcharena.server import JsonStore, ensure_demo_repository


def test_demo_repository_is_created_once(tmp_path: Path) -> None:
    first = ensure_demo_repository(tmp_path)
    second = ensure_demo_repository(tmp_path)

    assert first == second
    assert (Path(first["repositoryPath"]) / ".git").is_dir()
    assert "calculator.py" in first["candidateA"]["patch"]
    assert first["candidateA"]["patch"] != first["candidateB"]["patch"]


def test_store_connects_review_to_run(tmp_path: Path) -> None:
    store = JsonStore(tmp_path)
    run = store.save_run(
        {
            "task": "Fix it",
            "evaluation": {
                "repository": "/example/repository",
                "commit": "abc123",
                "checkCommand": "pytest",
                "results": [{"passed": True}, {"passed": False}],
            },
        }
    )
    review = store.save_review(
        {"runId": run["id"], "winner": "A", "criteria": ["Correctness"], "rationale": "Passes"}
    )

    listed = store.list_runs()
    assert listed[0]["review"]["id"] == review["id"]
    assert listed[0]["review"]["winner"] == "A"
    assert json.loads((tmp_path / "runs" / f"{run['id']}.json").read_text())["task"] == "Fix it"

