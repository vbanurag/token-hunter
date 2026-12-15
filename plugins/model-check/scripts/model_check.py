#!/usr/bin/env python3
"""model-check hooks (local only, stdlib): nudge toward the lightest model that can do the job.

  model_check.py session  SessionStart: remembers the session's model, if the event carries it.
  model_check.py prompt   UserPromptSubmit: on Opus/Sonnet, when a prompt looks light, asks Claude to
                          suggest a lighter model before starting. Other prompts get nothing.
                          Unknown model: one general check on the first prompt.

Env: TOKEN_HUNTER_MODEL_COOLDOWN (default 10: prompts between suggestions).
"""
import json
import os
import re
import sys
import tempfile

MODEL_NOTE = (
    "token-hunter model check (once per session): before starting, judge this task's complexity and prefer "
    "the lightest model that can do it well - Haiku: lookups, renames, small mechanical edits, summaries; "
    "Sonnet: routine features, bug fixes, tests, reviews; Opus: multi-file design, hard debugging, ambiguous "
    "or high-stakes work. If a lighter tier than yours would do, ask the user with AskUserQuestion: that tier "
    "first, marked (Recommended), or continue as is (they switch with /model <name>). "
    "If your model already fits, say nothing about it and proceed."
)

LIGHT_NOTE = (
    "token-hunter model check: you are on {model}, and this prompt looks light ({why}). Prefer the lightest "
    "model that can do it well. If {suggest} can, ask the user with AskUserQuestion before starting: "
    "'{suggest} (Recommended)' or 'Continue on {current}'; they switch with /model {cmd}. "
    "If the task really needs {current}, proceed without asking."
)

# Signals that a prompt is light or heavy; heavy always wins.
LIGHT_WORDS = re.compile(
    r"\b(rename|typo|format|lint|list|show|what is|where is|which|explain|summari[sz]e|find|grep|look ?up|count|"
    r"comment|docstring|bump|version|commit|push|status|translate|spell|log|print|readme)\b", re.I)
HEAVY_WORDS = re.compile(
    r"\b(design|architect\w*|refactor\w*|debug\w*|root cause|rca|migrat\w*|security|performance|optimi[sz]\w*|"
    r"implement\w*|build|plan|investigat\w*|why|race|deadlock|concurren\w*|audit)\b", re.I)
TIERS = (("haiku", 0), ("sonnet", 1), ("opus", 2), ("fable", 2))

def state_path(session):
    safe = re.sub(r"[^\w-]", "_", session or "nosession")
    d = os.path.join(tempfile.gettempdir(), "token-hunter-model")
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


def tier(model):
    m = (model or "").lower()
    return next((t for name, t in TIERS if name in m), None)


def last_model(transcript):
    """Model of the latest assistant reply, read from the tail of the session log."""
    try:
        with open(transcript, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(fh.tell() - 262144, 0))
            lines = fh.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError):
        return None
    for line in reversed(lines):
        if '"assistant"' not in line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        model = (rec.get("message") or {}).get("model") if rec.get("type") == "assistant" else None
        if model and not model.startswith("<"):
            return model
    return None


def lighter(prompt, current):
    """(suggested tier name, reason) if the prompt looks lighter than the current tier, else None."""
    if HEAVY_WORDS.search(prompt):
        return None
    hit = LIGHT_WORDS.search(prompt)
    short = len(prompt.split()) <= 12
    if hit and current >= 1:
        return "Haiku", f"keyword '{hit.group(0).lower()}'"
    if short and current == 2:
        return "Sonnet", "short request"
    return None


def on_session(event):
    if event.get("model"):
        sp = state_path(event.get("session_id"))
        st = load(sp)
        st["model"] = event["model"] if isinstance(event["model"], str) else str(event["model"])
        save(sp, st)
    return 0


def on_prompt(event, cooldown):
    prompt = (event.get("prompt") or "").strip()
    if not prompt or prompt.startswith("/"):
        return 0
    sp = state_path(event.get("session_id"))
    st = load(sp)
    st["prompts"] = st.get("prompts", 0) + 1
    model = last_model(event.get("transcript_path")) or st.get("model")
    current = tier(model)
    note = None
    if current is None:
        if not st.get("model_checked"):
            st["model_checked"] = True
            note = MODEL_NOTE
    elif st["prompts"] - st.get("last_suggested", -cooldown) >= cooldown:
        hit = lighter(prompt, current)
        if hit:
            suggest, why = hit
            st["last_suggested"] = st["prompts"]
            name = model.split("[")[0]
            note = LIGHT_NOTE.format(model=name, why=why, suggest=suggest, current=name, cmd=suggest.lower())
    save(sp, st)
    if note:
        print(note)
    return 0

def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0  # never break the session over a malformed event
    if mode == "prompt":
        return on_prompt(event, int(os.environ.get("TOKEN_HUNTER_MODEL_COOLDOWN", "10")))
    if mode == "session":
        return on_session(event)
    return 0


if __name__ == "__main__":
    sys.exit(main())
