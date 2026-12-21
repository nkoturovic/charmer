"""Session records and Claude Code hook responses."""

import json
import shutil
import uuid
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

from charmer import util
from charmer.util import CharmerError


def new(cwd, profile=None, lineup=None, no_subagents=False):
    session_id = str(uuid.uuid4())
    now = util.now()
    return {
        "version": 5, "id": session_id, "runtime_id": session_id, "epoch": 0, "generation": 1,
        "cwd": str(Path(cwd).absolute()), "title": None, "profile": profile, "lineup": lineup,
        "lead": None, "no_subagents": no_subagents, "forked_from": None, "created": now, "last_used": now,
    }


def _check_id(session_id):
    try:
        if str(uuid.UUID(session_id)) == session_id:
            return
    except (ValueError, TypeError, AttributeError):
        pass
    raise CharmerError("invalid session id", "choose an id from charmer sessions list")


def _path(session_id):
    _check_id(session_id)
    return util.state_dir() / "records" / f"{session_id}.json"


def lock(session_id, wait=10.0):
    return util.lock(_path(session_id).with_suffix(".lock"), wait)


def load(session_id):
    rec = util.read_json(_path(session_id))
    if not isinstance(rec, dict) or rec.get("id") != session_id or rec.get("version") != 5:
        raise CharmerError(f"cannot find session {session_id}", "choose an id from charmer sessions list")
    return rec


def save(rec):
    # The caller holds the lock across the whole change, including any session files.
    if (rec["profile"] is None) == (rec["lineup"] is None):
        raise CharmerError("a session needs one profile or its own lineup", "choose a profile with --profile NAME")
    util.write_json(_path(rec["id"]), rec)


def every():
    records = (load(path.stem) for path in (util.state_dir() / "records").glob("*.json"))
    return sorted(records, key=lambda rec: str(rec.get("last_used") or ""), reverse=True)


def find(text):
    records = every()
    for field in ("id", "prefix", "title", "runtime_id"):
        if field == "prefix":
            # The exit hint shows Claude Code's ID, which people shorten the same way.
            matches = [r for r in records
                       if len(text) >= 6 and (r["id"].startswith(text) or r["runtime_id"].startswith(text))]
        else:
            matches = [r for r in records if r[field] == text]
        if len(matches) == 1:
            return matches[0]
        if matches:
            ids = ", ".join(r["id"] for r in matches)
            raise CharmerError(f"several sessions match: {ids}", "use the full session id")
    raise CharmerError(f"no session matches {util.clean(text)}",
                       "use an id from charmer sessions list, or its first six characters or more")


def latest_for(cwd):
    folder = str(Path(cwd).absolute())
    return next((r for r in every() if r["cwd"] == folder), None)


def fork_of(parent):
    rec = new(parent["cwd"], parent["profile"], deepcopy(parent["lineup"]), parent["no_subagents"])
    name = parent["title"] or parent["profile"]
    if not name:
        doc = parent["lineup"]
        direct = not doc.get("agents") and isinstance(doc["lead"], str)
        name = "direct:" + doc["lead"].partition(":")[0] if direct else "custom"
    rec.update(forked_from=parent["id"], title=f"{name} (fork)", lead=parent["lead"])
    return rec


def running(rec):
    from charmer import scope

    return util.session_pid(scope.dir_for(rec["id"])) is not None


def _older(rec, cutoff):
    try:
        return datetime.fromisoformat(rec.get("last_used")) < cutoff
    except (TypeError, ValueError):
        return False  # Nobody knows its age, so it must not be forgotten as an old one.


def ended(older_than=None):
    cutoff = None
    if older_than is not None:
        cutoff = datetime.fromisoformat(util.now()) - timedelta(days=older_than)
    return [r for r in every() if (cutoff is None or _older(r, cutoff)) and not running(r)]


def forget(rec):
    from charmer import scope

    session_id = rec["id"]
    with lock(session_id):
        if running(load(session_id)):
            raise CharmerError(f"session {session_id} is running", "exit the session before forgetting it")
        folder = scope.dir_for(session_id)
        if folder.parent.is_symlink():
            raise CharmerError("the session folder is a link", f"check {util.clean(folder.parent)} before continuing")
        if folder.exists():
            shutil.rmtree(folder)
        path = _path(session_id)
        path.unlink()
        path.with_suffix(".lock").unlink()


def rename(rec, title):
    title = util.clean(title).strip()
    if not title:
        raise CharmerError("a session title cannot be empty", "enter a title")
    with lock(rec["id"]):
        current = load(rec["id"])
        current["title"] = title
        save(current)


def _start(session_id, epoch, payload, folder):
    source = payload["source"]
    if source not in ("startup", "resume", "clear", "compact", "fork") or "agent_id" in payload:
        return ""
    with lock(session_id, wait=3):
        rec = load(session_id)
        if epoch < rec["epoch"]:
            return ""
        if source != "fork":
            _check_id(payload["session_id"])
            rec.update(runtime_id=payload["session_id"], last_used=util.now())
            save(rec)
        lineup = (folder / "lineup.md").read_text(encoding="utf-8")
    notice = (f"[charmer lineup notice · lineup_generation {rec['generation']}]\n"
              f"Session start: {source}\n{lineup}")
    return util.dump_json({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                  "additionalContext": notice}}, compact=True)


def _decision(decision, reason):
    output = {"hookEventName": "PreModelSwitch", "permissionDecision": decision,
              "permissionDecisionReason": reason}
    return util.dump_json({"hookSpecificOutput": output}, compact=True)


def _postmodel(session_id, epoch, payload):
    if payload["source"] not in ("command", "picker", "sdk"):
        return ""
    target = payload["to_model"]
    with lock(session_id, wait=3):
        rec = load(session_id)
        if epoch != rec["epoch"]:
            return ""
        rec["lead"] = target
        save(rec)
    settings = util.read_json(util.home() / ".claude/settings.json", {})
    if settings.get("model") != target:
        return ""
    previous = util.clean(payload.get("from_model") or "")
    if previous and not previous.lower().startswith("charmer-"):
        revert = f"run /model {previous} in plain claude"
    else:
        revert = f'remove "model": {json.dumps(target)} from ~/.claude/settings.json'
    message = (f"charmer: plain claude now starts on {util.clean(target)}. To undo this, {revert}. "
               "Next time, press s in /model for this session only.")
    return util.dump_json({"systemMessage": message}, compact=True)


def hook(event, session_id, epoch, payload_text) -> str:
    from charmer import scope

    _check_id(session_id)
    payload = json.loads(payload_text)
    folder = scope.dir_for(session_id)
    if event == "start":
        return _start(session_id, epoch, payload, folder)
    target = payload["to_model"].lower().removesuffix("[1m]")
    models = scope.picker_models(folder)
    if not models or not target:
        raise ValueError("missing model or picker")
    allowed = target in models
    if event == "premodel":
        if allowed:
            return _decision("allow", "offered in this session")
        reason = f"not offered in this session; another model needs charmer -r {session_id} with another profile"
        return _decision("deny", reason)
    if event == "postmodel" and allowed:
        return _postmodel(session_id, epoch, payload)
    return ""
