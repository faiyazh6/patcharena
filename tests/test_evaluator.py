from pathlib import Path
import subprocess

import pytest

from patcharena.evaluator import EvaluationError, evaluate_request, parse_check_command


def git(repository: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repository, check=True, capture_output=True)


@pytest.fixture()
def repository(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "maths.py").write_text("def answer():\n    return 40\n", encoding="utf-8")
    (repo / "test_maths.py").write_text(
        "import unittest\n"
        "from maths import answer\n\n"
        "class TestMaths(unittest.TestCase):\n"
        "    def test_answer(self):\n"
        "        self.assertEqual(answer(), 42)\n",
        encoding="utf-8",
    )
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Test User")
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "base")
    return repo


PASSING_PATCH = """--- a/maths.py
+++ b/maths.py
@@ -1,2 +1,2 @@
 def answer():
-    return 40
+    return 42
"""

FAILING_PATCH = """--- a/maths.py
+++ b/maths.py
@@ -1,2 +1,2 @@
 def answer():
-    return 40
+    return 41
"""


def test_evaluates_two_candidates_and_preserves_repository(repository: Path) -> None:
    response = evaluate_request(
        {
            "repositoryPath": str(repository),
            "checkCommand": "python3 -m unittest -q",
            "timeoutSeconds": 20,
            "candidates": [
                {"name": "Correct", "patch": PASSING_PATCH},
                {"name": "Almost", "patch": FAILING_PATCH},
            ],
        }
    )

    assert response["results"][0]["passed"] is True
    assert response["results"][1]["passed"] is False
    assert response["results"][0]["changed_files"] == ["maths.py"]
    assert response["results"][0]["additions"] == 1
    assert response["results"][0]["deletions"] == 1
    assert (repository / "maths.py").read_text(encoding="utf-8").endswith("return 40\n")


def test_patch_that_does_not_apply_is_reported(repository: Path) -> None:
    response = evaluate_request(
        {
            "repositoryPath": str(repository),
            "checkCommand": "python3 -m unittest -q",
            "candidates": [
                {"name": "Broken", "patch": "not a patch"},
                {"name": "Correct", "patch": PASSING_PATCH},
            ],
        }
    )

    assert response["results"][0]["patch_applied"] is False
    assert "did not apply" in response["results"][0]["error"]
    assert response["results"][1]["passed"] is True


def test_requires_exactly_two_candidates(repository: Path) -> None:
    with pytest.raises(EvaluationError, match="Exactly two"):
        evaluate_request(
            {
                "repositoryPath": str(repository),
                "checkCommand": "python3 -m unittest -q",
                "candidates": [],
            }
        )


def test_check_command_is_parsed_without_shell() -> None:
    assert parse_check_command('python3 -m pytest "tests/unit tests"') == [
        "python3",
        "-m",
        "pytest",
        "tests/unit tests",
    ]

