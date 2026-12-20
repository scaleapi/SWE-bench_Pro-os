import json

import pytest

from patch_replay import PatchReplayAgent


def trial(job, name, start, *, task="suite/instance_a", error=False, reward=None):
    directory = job / name
    (directory / "agent").mkdir(parents=True)
    result = {
        "task_name": task,
        "started_at": start,
        "exception_info": {"exception_type": "TimeoutError"} if error else None,
        "verifier_result": {"rewards": {"reward": reward}} if reward is not None else None,
    }
    (directory / "result.json").write_text(json.dumps(result))
    return directory / "agent" / "model.patch"


def replay(job, **kwargs):
    return PatchReplayAgent(logs_dir=job / "logs", source_job=str(job), **kwargs)


def test_select_attempt_after_retries(tmp_path):
    trial(tmp_path, "instance_a__failed", "01", error=True).write_text("aborted")
    trial(tmp_path, "instance_b__0", "01", task="instance_b").write_text("other task")
    last = trial(tmp_path, "instance_a__a", "03", reward=1)
    first = trial(tmp_path, "instance_a__b", "02", error=True, reward=0)
    last.write_text("second")
    first.write_text("first")
    assert replay(tmp_path)._find_patch("instance_a") == first
    assert replay(tmp_path, attempt_index="1")._find_patch("instance_a") == last


def test_missing_patch_keeps_its_slot_on_tied_start_times(tmp_path):
    patch = trial(tmp_path, "instance_a__b", "01")
    patch.write_text("second")
    trial(tmp_path, "instance_a__a", "01")
    assert replay(tmp_path)._find_patch("instance_a") is None
    assert replay(tmp_path, attempt_index=1)._find_patch("instance_a") == patch
    assert replay(tmp_path, attempt_index=2)._find_patch("instance_a") is None


def test_negative_index_is_invalid(tmp_path):
    with pytest.raises(ValueError, match="attempt_index"):
        replay(tmp_path, attempt_index=-1)
