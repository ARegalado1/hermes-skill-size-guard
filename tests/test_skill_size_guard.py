"""Unit tests for skill-size-guard. Run: python -m pytest tests -q (from the plugin root)."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def guard(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    spec = importlib.util.spec_from_file_location("skill_size_guard_under_test", ROOT / "__init__.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "_home", lambda: tmp_path / "home")
    skill = tmp_path / "demo"
    (skill / "references").mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: demo\n---\n" + "x" * 99_900, encoding="utf-8")
    (skill / "references" / "small.md").write_text("y" * 1200, encoding="utf-8")
    (skill / "references" / "big.md").write_text("z" * 70_000, encoding="utf-8")
    monkeypatch.setattr(mod, "_skill_dir", lambda name: skill if name == "demo" else None)
    return mod


REFUSED = json.dumps({
    "error": "operations[0] (patch on 'demo') failed: SKILL.md content is 100,123 characters "
             "(limit: 100,000). Consider splitting. — batch aborted, all touched skills rolled back.",
    "success": False,
})
ARGS = {"operations": [{"action": "patch", "name": "demo", "old_string": "a",
                        "new_string": "LESSON TEXT " * 30}]}


def test_refusal_is_journaled_and_redirected(guard):
    out = json.loads(guard.transform_tool_result("skill_manage", ARGS, REFUSED, session_id="s1", task_id="t1"))
    assert out["error"] == json.loads(REFUSED)["error"]
    note = out["skill_size_guard"]
    assert "100,123" in note and "word for word" in note
    assert "references/small.md" in note and "big.md" not in note
    rec = json.loads(guard.journal_path().read_text(encoding="utf-8").splitlines()[-1])
    assert rec["args"] == ARGS and rec["session_id"] == "s1" and rec["file"] == "SKILL.md"
    assert rec["id"] in note


def test_flat_call_refusal(guard):
    args = {"action": "write_file", "name": "demo", "file_path": "references/big.md", "file_content": "q" * 100_001}
    res = json.dumps({"error": "references/big.md content is 100,001 characters (limit: 100,000).", "success": False})
    out = json.loads(guard.transform_tool_result("skill_manage", args, res))
    assert "references/big.md would be 100,001" in out["skill_size_guard"]


def test_warning_after_save_into_large_file(guard):
    ok = json.dumps({"success": True})
    out = guard.transform_tool_result("skill_manage", {"action": "patch", "name": "demo",
                                                       "file_path": "references/big.md"}, ok)
    assert "references/big.md is now 70,000" in json.loads(out)["skill_size_guard"]


@pytest.mark.parametrize("tool,args,result", [
    ("skill_manage", {"action": "patch", "name": "demo", "file_path": "references/small.md"}, json.dumps({"success": True})),
    ("skill_manage", {"action": "delete", "name": "demo"}, json.dumps({"success": True})),
    ("read_file", ARGS, REFUSED),
    ("skill_manage", ARGS, json.dumps({"error": "old_string not found", "success": False})),
    ("skill_manage", ARGS, "not json"),
    ("skill_manage", None, REFUSED),
    ("skill_manage", ARGS, None),
])
def test_left_unchanged(guard, tool, args, result):
    assert guard.transform_tool_result(tool, args, result) is None


def test_unwritable_journal_still_redirects(guard, monkeypatch, tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("file, not a dir", encoding="utf-8")
    monkeypatch.setattr(guard, "journal_path", lambda: blocker / "refused.jsonl")
    out = json.loads(guard.transform_tool_result("skill_manage", ARGS, REFUSED))
    assert "could not be kept on disk" in out["skill_size_guard"]


def test_register_hooks_one_callback(guard):
    seen = []

    class Ctx:
        def register_hook(self, name, fn):
            seen.append((name, fn))

    guard.register(Ctx())
    assert seen == [("transform_tool_result", guard.transform_tool_result)]
