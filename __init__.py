"""skill-size-guard: no skill lesson is lost to the per-file skill size limit.

Hermes refuses a ``skill_manage`` call when any file it writes (SKILL.md or a supporting
file) would pass the skill content limit (100,000 characters). The whole batch rolls back.
The agent then usually retries with a shortened lesson or moves on, and the background
review runs without a session record, so its refused text is kept nowhere.

This plugin registers one ``transform_tool_result`` hook for ``skill_manage``. The hook
fires for foreground turns and for the background review fork alike.

* Refused for size: append the call's full arguments to
  ``$HERMES_HOME/skill_size_guard/refused.jsonl`` and add a ``skill_size_guard`` field to
  the result telling the agent to save the lesson word for word in a topic file of the
  same skill that has room (listing those files).
* Saved: when a written file is now at or over the warning size, add a one-line note to
  send new lessons on that topic to a ``references/`` topic file.

It never changes the ``error`` text, never blocks a call, makes no network calls, and
fails open: any internal error leaves the result unchanged.
"""
from __future__ import annotations

import datetime
import json
import logging
import os
import re
import uuid
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_LIMIT = 100_000
WARN_AT = int(os.environ.get("SKILL_SIZE_GUARD_WARN_AT", "60000"))
MAX_ROOM_LISTED = 12
REFUSAL = re.compile(
    r"(?P<label>\S+) content is (?P<size>[\d,]+) characters \(limit: (?P<limit>[\d,]+)\)")
WRITES = {"create", "edit", "patch", "write_file"}


def _home() -> Path:
    try:
        from hermes_constants import get_hermes_home
        return Path(get_hermes_home())
    except Exception:
        return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")


def journal_path() -> Path:
    return _home() / "skill_size_guard" / "refused.jsonl"


def _ops(args: dict) -> list[dict]:
    ops = args.get("operations")
    if isinstance(ops, list):
        return [dict(o, name=o.get("name") or args.get("name")) for o in ops if isinstance(o, dict)]
    return [args]


def _skill_dir(name: str) -> Path | None:
    """The skill's directory, through the public skill catalog helpers."""
    if not name:
        return None
    try:
        from tools.skills_tool import locate_skill, skill_lookup_path_error, skill_search_dirs
        if skill_lookup_path_error(name):
            return None
        roots, _active = skill_search_dirs()
        error, skill_dir, _skill_md = locate_skill(name, None, roots)
        return Path(skill_dir) if not error and skill_dir else None
    except Exception:
        logger.debug("skill-size-guard: skill lookup failed for %s", name, exc_info=True)
        return None


def _chars(path: Path) -> int:
    return len(path.read_bytes().decode("utf-8", "replace").replace("\r\n", "\n"))


def _room(skill_dir: Path) -> list[str]:
    """This skill's references/*.md files still under the warning size."""
    out = []
    refs = skill_dir / "references"
    if refs.is_dir():
        for p in sorted(refs.glob("*.md")):
            try:
                n = _chars(p)
            except OSError:
                continue
            if n < WARN_AT:
                out.append(f"references/{p.name} ({n:,})")
    return out


def _on_refusal(args: dict, data: dict, match: re.Match, ids: dict) -> str:
    entry_id = uuid.uuid4().hex[:12]
    skills = sorted({o.get("name") for o in _ops(args) if o.get("name")})
    record = {
        "id": entry_id,
        "at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "session_id": ids.get("session_id") or "",
        "task_id": ids.get("task_id") or "",
        "skills": skills,
        "file": match.group("label"),
        "size": match.group("size"),
        "error": data.get("error"),
        "args": args,
    }
    path = journal_path()
    kept = False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        kept = True
    except Exception:
        logger.warning("skill-size-guard: could not write %s", path, exc_info=True)

    room = []
    for name in skills:
        d = _skill_dir(name)
        if d:
            room += [f"{name}: {r}" for r in _room(d)]
    parts = [
        f"Refused for size: {match.group('label')} would be {match.group('size')} characters "
        f"(limit {match.group('limit')} per file). None of this call's operations were saved "
        "(the batch is atomic).",
        (f"The full text of every operation is kept in {path.as_posix()} (entry {entry_id})." if kept
         else "The refused text could not be kept on disk, so retry in this turn."),
        "Do not shorten or drop the lesson. Retry now: put the refused lesson word for word into a "
        "topic file of the same skill that has room (skill_manage patch with file_path, anchored on "
        "a line of that file) or a new references/<topic>.md (skill_manage write_file), and re-send "
        "the other operations unchanged. Add a one-line pointer to SKILL.md only if it fits.",
    ]
    if room:
        parts.append(f"Topic files under {WARN_AT:,} characters: "
                     + "; ".join(room[:MAX_ROOM_LISTED]) + ".")
    data["skill_size_guard"] = " ".join(parts)
    return json.dumps(data, ensure_ascii=False)


def _on_saved(args: dict, data: dict) -> str | None:
    notes = []
    for op in _ops(args):
        if op.get("action") not in WRITES:
            continue
        d = _skill_dir(op.get("name") or "")
        if not d:
            continue
        rel = op.get("file_path") or "SKILL.md"
        try:
            n = _chars(d / rel)
        except OSError:
            continue
        if n >= WARN_AT:
            notes.append(f"{op.get('name')}/{rel} is now {n:,} characters "
                         f"(limit {DEFAULT_LIMIT:,} per file)")
    if not notes:
        return None
    data["skill_size_guard"] = ("; ".join(notes) + ". Send new lessons on this topic to a "
                                "references/ topic file with room, or split this file by topic.")
    return json.dumps(data, ensure_ascii=False)


def transform_tool_result(tool_name=None, args=None, result=None, **kwargs):
    if tool_name != "skill_manage" or not isinstance(result, str) or not isinstance(args, dict):
        return None
    try:
        data = json.loads(result)
    except ValueError:
        return None
    try:
        if not isinstance(data, dict):
            return None
        error = data.get("error")
        if isinstance(error, str):
            m = REFUSAL.search(error)
            return _on_refusal(args, data, m, kwargs) if m else None
        if data.get("success") is False:
            return None
        return _on_saved(args, data)
    except Exception:
        logger.warning("skill-size-guard: hook failed; result left unchanged", exc_info=True)
        return None


def register(ctx):
    ctx.register_hook("transform_tool_result", transform_tool_result)
