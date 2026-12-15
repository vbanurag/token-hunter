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
