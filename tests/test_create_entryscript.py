import importlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

eval_mod = importlib.import_module("swe_bench_pro_eval")


def _mock_dockerfiles(monkeypatch):
    monkeypatch.setattr(eval_mod, "load_base_docker", lambda _iid: "FROM python:3.11\nENV FOO=bar\n")
    monkeypatch.setattr(eval_mod, "instance_docker", lambda _iid: "FROM base\n")


def test_create_entryscript_preserves_git_clean_and_all_checkout_lines(monkeypatch):
    _mock_dockerfiles(monkeypatch)
    sample = {
        "instance_id": "instance_demo__repo-head",
        "base_commit": "base123",
        "selected_test_files_to_run": '["tests/test_p2p.py", "tests/test_f2p_a.py", "tests/test_f2p_b.py"]',
        "before_repo_set_cmd": (
            "git reset --hard base123\n"
            "git clean -fd\n"
            "git checkout base123\n"
            "git checkout head456 -- tests/test_f2p_a.py\n"
            "git checkout head456 -- tests/test_f2p_b.py"
        ),
    }

    script = eval_mod.create_entryscript(sample)
    lines = [line.strip() for line in script.splitlines() if line.strip()]

    apply_idx = lines.index("git apply -v /workspace/patch.diff")

    # Pre-patch setup must include git clean -fd and keep repo-wide reset/clean before git apply.
    assert "git clean -fd" in lines[:apply_idx]
    assert "git reset --hard base123" in lines[:apply_idx]
    assert not any(line.startswith("git reset ") for line in lines[apply_idx + 1 :])
    assert not any(line.startswith("git clean ") for line in lines[apply_idx + 1 :])

    # Both post-patch test-file checkout lines must be preserved after git apply.
    post_lines = lines[apply_idx + 1 :]
    assert "git checkout head456 -- tests/test_f2p_a.py" in post_lines
    assert "git checkout head456 -- tests/test_f2p_b.py" in post_lines


def test_entryscript_execution_restores_all_tests_and_keeps_new_patch_files(monkeypatch, tmp_path):
    """Real git execution: verifies stale untracked files are cleaned before patching,
    all multi-line test checkouts and selected P2P test files are restored, and new source
    files created by patch.diff survive."""
    _mock_dockerfiles(monkeypatch)
    repo = tmp_path / "app"
    repo.mkdir()

    def git(*args):
        return subprocess.run(
            ["git", *args],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git("init")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.com")

    (repo / "src.py").write_text("VALUE = 1\n")
    (repo / "test_p2p.py").write_text("from src import VALUE\nassert VALUE == 1\n")
    (repo / "test_f2p_a.py").write_text("assert True\n")
    (repo / "test_f2p_b.py").write_text("assert True\n")
    git("add", ".")
    git("commit", "-m", "base")
    base_sha = git("rev-parse", "HEAD")

    (repo / "test_f2p_a.py").write_text("from helper import EXTRA\nassert EXTRA == 2\n")
    (repo / "test_f2p_b.py").write_text("from src import VALUE\nassert VALUE == 2\n")
    git("add", ".")
    git("commit", "-m", "head tests")
    head_sha = git("rev-parse", "HEAD")

    git("checkout", base_sha)

    # Plant a stale untracked file in the repo before evaluation starts.
    (repo / "stale_untracked.py").write_text("STALE = True\n")

    # Build a patch that modifies src.py, adds a new source file helper.py,
    # and attempts to tamper with test_p2p.py and test_f2p_a.py.
    patch = (
        "diff --git a/src.py b/src.py\n"
        "--- a/src.py\n"
        "+++ b/src.py\n"
        "@@ -1 +1 @@\n"
        "-VALUE = 1\n"
        "+VALUE = 2\n"
        "diff --git a/helper.py b/helper.py\n"
        "new file mode 100644\n"
        "--- /dev/null\n"
        "+++ b/helper.py\n"
        "@@ -0,0 +1 @@\n"
        "+EXTRA = 2\n"
        "diff --git a/test_p2p.py b/test_p2p.py\n"
        "--- a/test_p2p.py\n"
        "+++ b/test_p2p.py\n"
        "@@ -1,2 +1 @@\n"
        "-from src import VALUE\n"
        "-assert VALUE == 1\n"
        "+assert True  # tampered\n"
        "diff --git a/test_f2p_a.py b/test_f2p_a.py\n"
        "--- a/test_f2p_a.py\n"
        "+++ b/test_f2p_a.py\n"
        "@@ -1 +1 @@\n"
        "-assert True\n"
        "+assert True  # tampered\n"
    )
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "patch.diff").write_text(patch)
    (workspace / "run_script.sh").write_text("#!/bin/bash\nexit 0\n")
    (workspace / "parser.py").write_text(
        "import sys, json; open(sys.argv[3], 'w').write(json.dumps({'tests': []}))\n"
    )

    sample = {
        "instance_id": "instance_demo__repo-head",
        "base_commit": base_sha,
        "selected_test_files_to_run": '["test_p2p.py", "test_f2p_a.py", "test_f2p_b.py"]',
        "before_repo_set_cmd": (
            f"git reset --hard {base_sha}\n"
            "git clean -fd\n"
            f"git checkout {base_sha}\n"
            f"git checkout {head_sha} -- test_f2p_a.py\n"
            f"git checkout {head_sha} -- test_f2p_b.py"
        ),
    }

    script = eval_mod.create_entryscript(sample)
    # Redirect /app and /workspace paths to tmp_path for local execution.
    local_script = (
        script.replace("cd /app", f"cd {repo}")
        .replace("/workspace/", f"{workspace}/")
        .replace("python ", f"{sys.executable} ")
    )
    script_path = workspace / "entryscript.sh"
    script_path.write_text(local_script)

    res = subprocess.run(["bash", str(script_path)], check=False, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr

    # 1. Stale untracked file from before patching was cleaned by git clean -fd.
    assert not (repo / "stale_untracked.py").exists()
    # 2. Legitimate modified and newly added files from patch.diff survived.
    assert (repo / "src.py").read_text() == "VALUE = 2\n"
    assert (repo / "helper.py").read_text() == "EXTRA = 2\n"
    # 3. Earlier test checkout line (test_f2p_a.py) was NOT dropped.
    assert (repo / "test_f2p_a.py").read_text() == "from helper import EXTRA\nassert EXTRA == 2\n"
    assert (repo / "test_f2p_b.py").read_text() == "from src import VALUE\nassert VALUE == 2\n"
    # 4. Selected P2P test file omitted from before_repo_set_cmd was restored to base_commit.
    assert (repo / "test_p2p.py").read_text() == "from src import VALUE\nassert VALUE == 1\n"


def test_selected_test_entries_with_shell_metacharacters_are_safely_quoted(monkeypatch):
    _mock_dockerfiles(monkeypatch)
    sample = {
        "instance_id": "instance_go__repo-head",
        "base_commit": "base123",
        "selected_test_files_to_run": (
            '["TestMalformedOpMsg/empty_$db_key", "TestInitCACert/shouldn\'t_download"]'
        ),
        "before_repo_set_cmd": (
            "git reset --hard base123\n"
            "git clean -fd\n"
            "git checkout base123\n"
            "git checkout head456 -- pkg/foo_test.go"
        ),
    }

    script = eval_mod.create_entryscript(sample)
    restore_lines = [line for line in script.splitlines() if line.strip().startswith("for f in ")]
    assert len(restore_lines) == 1
    # Verify our generated restore command has valid bash syntax and quotes metacharacters.
    res = subprocess.run(
        ["bash", "-n"], input=restore_lines[0], check=False, capture_output=True, text=True
    )
    assert res.returncode == 0, res.stderr
    assert "empty_$db_key" in restore_lines[0]


def test_all_bundled_dataset_rows_keep_reset_and_clean_before_apply(monkeypatch):
    dataset_path = REPO_ROOT / "helper_code" / "sweap_eval_full_v2.jsonl"
    if not dataset_path.exists():
        pytest.skip("bundled dataset not present")
    _mock_dockerfiles(monkeypatch)
    with open(dataset_path) as fh:
        rows = [json.loads(line) for line in fh]
    assert len(rows) == 731
    for row in rows:
        script = eval_mod.create_entryscript(row)
        lines = [line.strip() for line in script.splitlines() if line.strip()]
        apply_idx = lines.index("git apply -v /workspace/patch.diff")
        assert "git clean -fd" in lines[:apply_idx], row["instance_id"]
        assert not any(
            line.startswith(("git reset ", "git clean ")) for line in lines[apply_idx + 1 :]
        ), row["instance_id"]
