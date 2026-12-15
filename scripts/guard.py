#!/usr/bin/env python3
"""token-hunter read guard (local only, stdlib).

  guard.py read   PreToolUse, matcher "Read": the first whole-file Read of a large
                  file in a session is blocked with advice; retrying the same Read passes.

The model check lives in plugins/model-check/scripts/model_check.py.
Env: TOKEN_HUNTER_READ_KB (default 64, ~16k est tokens).
"""
import json
import os
import re
import sys
import tempfile

SKIP_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf", ".ipynb"}


def state_path(session):
    safe = re.sub(r"[^\w-]", "_", session or "nosession")
    d = os.path.join(tempfile.gettempdir(), "token-hunter")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, safe + ".json")


def load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save(path, st):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(st, fh)


def on_read(event, limit_kb):
    inp = event.get("tool_input") or {}
    f = inp.get("file_path") or ""
    if inp.get("offset") or inp.get("limit") or os.path.splitext(f)[1].lower() in SKIP_EXT:
        return 0
    try:
        size = os.path.getsize(f)
    except OSError:
        return 0
    if size < limit_kb * 1024:
        return 0
    sp = state_path(event.get("session_id"))
    st = load(sp)
    warned = st.setdefault("warned_reads", [])
    if f in warned:
        return 0
    warned.append(f)
    save(sp, st)
    print(f"token-hunter: {f} is ~{size // 4:,} est tokens. Search for the symbol first and Read a "
          "bounded range (offset/limit). If you need the whole file, repeat the same Read and it will pass.",
          file=sys.stderr)
    return 2

def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0  # never break the session over a malformed event
    if mode == "read":
        return on_read(event, int(os.environ.get("TOKEN_HUNTER_READ_KB", "64")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
