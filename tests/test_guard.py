import json, os, subprocess, sys, tempfile, uuid
GUARD = os.path.join(os.path.dirname(__file__), "..", "scripts", "guard.py")

def run(mode, event, **env):
    return subprocess.run([sys.executable, GUARD, mode], input=json.dumps(event), text=True,
                          capture_output=True, env={**os.environ, **env})

def test_read_blocks_once_then_passes():
    f = tempfile.NamedTemporaryFile("w", suffix=".py", delete=False); f.write("x" * 3000); f.close()
    ev = {"session_id": str(uuid.uuid4()), "tool_input": {"file_path": f.name}}
    first = run("read", ev, TOKEN_HUNTER_READ_KB="2")
    assert first.returncode == 2 and "offset/limit" in first.stderr
    assert run("read", ev, TOKEN_HUNTER_READ_KB="2").returncode == 0
    ev2 = {"session_id": str(uuid.uuid4()), "tool_input": {"file_path": f.name, "limit": 50}}
    assert run("read", ev2, TOKEN_HUNTER_READ_KB="2").returncode == 0

def test_model_note_once_per_session():
    ev = {"session_id": str(uuid.uuid4()), "prompt": "build x"}
    assert "AskUserQuestion" in run("model", ev).stdout
    assert run("model", ev).stdout == ""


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
    out = run("model", _ev(sid, "rename foo to bar in utils.py", t)).stdout
    assert "Haiku (Recommended)" in out and "claude-opus-5-5" in out and "/model haiku" in out
    assert run("model", _ev(sid, "fix the typo in README", t)).stdout == ""  # cooldown
    assert "Haiku" in run("model", _ev(sid, "list the files", t), TOKEN_HUNTER_MODEL_COOLDOWN="1").stdout


def test_opus_short_prompt_suggests_sonnet():
    out = run("model", _ev(str(uuid.uuid4()), "add a retry to the client", _transcript("claude-opus-5-5"))).stdout
    assert "Sonnet (Recommended)" in out


def test_heavy_prompt_or_light_model_says_nothing():
    assert run("model", _ev(str(uuid.uuid4()), "debug why the list endpoint deadlocks", _transcript("claude-opus-5-5"))).stdout == ""
    assert run("model", _ev(str(uuid.uuid4()), "rename foo", _transcript("claude-haiku-5-5"))).stdout == ""
    assert run("model", _ev(str(uuid.uuid4()), "add a retry to the client", _transcript("claude-sonnet-5-5"))).stdout == ""
    assert run("model", _ev(str(uuid.uuid4()), "/model haiku", _transcript("claude-opus-5-5"))).stdout == ""


def test_session_start_model_used_before_first_reply():
    sid = str(uuid.uuid4())
    run("session", {"session_id": sid, "model": "claude-sonnet-5-5"})
    out = run("model", _ev(sid, "summarise this diff")).stdout
    assert "Haiku (Recommended)" in out and "claude-sonnet-5-5" in out
