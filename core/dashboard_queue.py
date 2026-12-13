"""Dashboard -> bot commands: one small file per click.

The LCARS dashboard (a separate program) tells the bot what was clicked by
dropping a file in DASHBOARD_CMD_DIR (default data/cmd_queue). The bot picks
them up between messages.

This replaces a single data/cmd.json that the dashboard overwrote on every
click and the bot read-then-deleted, which lost clicks two ways:
- a second click while the bot was busy (thinking/speaking, often 5-30 s)
  overwrote the first one;
- a click that landed between the bot reading the file and deleting it was
  deleted unread.

Now:
- each click is its own file, written as "<name>.tmp" then renamed to
  "<name>.json" in one step, so a half-written file is never read;
- the bot first claims a file by renaming it to ".work" (only one reader can
  win that), then reads and deletes it - nothing can arrive in between;
- names start with a time that only goes up, so clicks run in order.

The old single cmd.json is still read (claimed the same safe way), so tools
that write it keep working. Standard library only.
"""
import json
import os
import threading
import time
import uuid

LEFTOVER_MAX_AGE_S = 600     # .tmp/.work files older than this are from a crash

_NAME_LOCK = threading.Lock()
_LAST_NS = [0]


def _new_name():
    with _NAME_LOCK:
        ns = max(time.time_ns(), _LAST_NS[0] + 1)
        _LAST_NS[0] = ns
    return f"{ns:020d}-{os.getpid()}-{uuid.uuid4().hex[:8]}"


def put_command(folder, cmd):
    """Queue one command (the dashboard calls this on every click)."""
    os.makedirs(folder, exist_ok=True)
    name = _new_name()
    tmp = os.path.join(folder, name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"cmd": cmd, "ts": time.time()}, f)
    os.replace(tmp, os.path.join(folder, name + ".json"))


def _claim_and_read(path):
    """(payload, claimed). Renames the file first so it can't change or be
    overwritten while it's being read; a damaged file gives payload None."""
    work = path + ".work"
    try:
        os.replace(path, work)
    except OSError:
        return None, False          # gone, or locked for a moment: next pass
    try:
        with open(work, encoding="utf-8") as f:
            payload = json.load(f)
    except (OSError, ValueError):
        payload = None
    try:
        os.remove(work)
    except OSError:
        pass
    return payload, True


def _commands_in(payload):
    """A {"cmd": ...} payload or a list of them -> list of command strings."""
    items = payload if isinstance(payload, list) else [payload]
    cmds = []
    for item in items:
        cmd = item.get("cmd", "") if isinstance(item, dict) else ""
        cmd = cmd.strip() if isinstance(cmd, str) else ""
        if cmd:
            cmds.append(cmd)
    return cmds


def _sweep_leftovers(folder, names):
    now = time.time()
    for name in names:
        if name.endswith((".tmp", ".work")):
            path = os.path.join(folder, name)
            try:
                if now - os.path.getmtime(path) > LEFTOVER_MAX_AGE_S:
                    os.remove(path)
            except OSError:
                pass


def take_commands(folder, legacy_file=None, limit=100):
    """Claim and return every waiting command, oldest first (the bot calls
    this between messages)."""
    cmds = []
    if legacy_file and os.path.exists(legacy_file):
        payload, claimed = _claim_and_read(legacy_file)
        if claimed:
            cmds.extend(_commands_in(payload))
    if folder:
        try:
            names = sorted(os.listdir(folder))
        except FileNotFoundError:
            names = []
        _sweep_leftovers(folder, names)
        for name in [n for n in names if n.endswith(".json")][:limit]:
            payload, claimed = _claim_and_read(os.path.join(folder, name))
            if claimed:
                cmds.extend(_commands_in(payload))
    return cmds
