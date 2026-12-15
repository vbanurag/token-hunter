import json, os, subprocess, sys, tempfile, uuid
MC = os.path.join(os.path.dirname(__file__), "..", "plugins", "model-check", "scripts", "model_check.py")


def mrun(mode, event, **env):
    return subprocess.run([sys.executable, MC, mode], input=json.dumps(event), text=True,
                          capture_output=True, env={**os.environ, **env})


def test_model_note_once_per_session():
    ev = {"session_id": str(uuid.uuid4()), "prompt": "build x"}
    assert "AskUserQuestion" in mrun("prompt", ev).stdout
    assert mrun("prompt", ev).stdout == ""


def _transcript(model):
    f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    f.write(json.dumps({"type": "user", "message": {"content": "hi"}}) + "\n")
    f.write(json.dumps({"type": "assistant", "message": {"model": model, "content": []}}) + "\n")
    f.close()
    return f.name


def _ev(sid, prompt, transcript=None):
    return {"session_id": sid, "prompt": prompt, "transcript_path": transcript}


def test_opus_light_prompt_suggests_haiku_then_cools_down():
    sid, t = str(uuid.uuid4()), _transcript("claude-opus-5-5")
    out = mrun("prompt", _ev(sid, "rename foo to bar in utils.py", t)).stdout
    assert "Haiku (Recommended)" in out and "claude-opus-5-5" in out and "/model haiku" in out
    assert mrun("prompt", _ev(sid, "fix the typo in README", t)).stdout == ""  # cooldown
    assert "Haiku" in mrun("prompt", _ev(sid, "list the files", t), TOKEN_HUNTER_MODEL_COOLDOWN="1").stdout


def test_opus_short_prompt_suggests_sonnet():
    out = mrun("prompt", _ev(str(uuid.uuid4()), "add a retry to the client", _transcript("claude-opus-5-5"))).stdout
    assert "Sonnet (Recommended)" in out


def test_heavy_prompt_or_light_model_says_nothing():
    assert mrun("prompt", _ev(str(uuid.uuid4()), "debug why the list endpoint deadlocks", _transcript("claude-opus-5-5"))).stdout == ""
    assert mrun("prompt", _ev(str(uuid.uuid4()), "rename foo", _transcript("claude-haiku-5-5"))).stdout == ""
    assert mrun("prompt", _ev(str(uuid.uuid4()), "add a retry to the client", _transcript("claude-sonnet-5-5"))).stdout == ""
    assert mrun("prompt", _ev(str(uuid.uuid4()), "/model haiku", _transcript("claude-opus-5-5"))).stdout == ""


def test_session_start_model_used_before_first_reply():
    sid = str(uuid.uuid4())
    mrun("session", {"session_id": sid, "model": "claude-sonnet-5-5"})
    out = mrun("prompt", _ev(sid, "summarise this diff")).stdout
    assert "Haiku (Recommended)" in out and "claude-sonnet-5-5" in out
