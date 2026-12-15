#!/usr/bin/env python3
"""Build a synthetic demo session + dashboard + profile for the README (no real data)."""
import json, os, subprocess, sys

D = os.path.dirname(os.path.abspath(__file__))
S = os.path.join(D, "demo-session.jsonl")
SUB = os.path.join(D, "demo-session", "subagents")


def u(i, cw, cr, o):
    return {"input_tokens": i, "cache_creation_input_tokens": cw, "cache_read_input_tokens": cr, "output_tokens": o}


def ts(sec):
    return f"2026-12-15T10:{sec // 60:02d}:{sec % 60:02d}Z"


recs, n, t = [], 0, 0


def prompt(text):
    global t
    recs.append({"type": "user", "timestamp": ts(t), "message": {"content": text}})


def call(name, inp, result, usage, dt=8):
    global n, t
    n += 1; t += dt
    tid = f"toolu_{n}"
    recs.append({"type": "assistant", "timestamp": ts(t), "message": {"id": f"msg_{n}", "model": "claude-sonnet-5-5",
                 "usage": usage, "content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]}})
    recs.append({"type": "user", "timestamp": ts(t + 1), "message": {"content": [
        {"type": "tool_result", "tool_use_id": tid, "content": result}]}})
    return tid


def reply(usage, dt=5):
    global n, t
    n += 1; t += dt
    recs.append({"type": "assistant", "timestamp": ts(t), "message": {"id": f"msg_{n}", "model": "claude-sonnet-5-5",
                 "usage": usage, "content": [{"type": "text", "text": "done"}]}})


prompt("Fix the failing checkout total test")
call("Bash", {"command": "pytest"}, "F" * 30000, u(3, 18000, 0, 120))
call("Read", {"file_path": "src/checkout/cart.py"}, "x" * 48000, u(2, 9000, 18000, 90))
call("Grep", {"pattern": "def total"}, "src/checkout/cart.py:210", u(2, 300, 27000, 60))
call("Read", {"file_path": "src/checkout/cart.py"}, "x" * 48000, u(2, 12000, 27300, 80))
call("Edit", {"file_path": "src/checkout/cart.py"}, "ok", u(2, 400, 39300, 400))
call("Bash", {"command": "pytest tests/test_cart.py -q"}, "1 passed", u(2, 200, 39700, 50))
reply(u(2, 100, 39900, 300))
prompt("Where is the discount rule configured?")
agent = call("Agent", {"description": "find discount config", "subagent_type": "Explore"}, "config/discounts.yaml", u(2, 500, 40000, 200), dt=40)
call("Bash", {"command": "git log --oneline -5"}, "abc fix", u(2, 100, 40500, 40))
call("Bash", {"command": "git log --oneline -5"}, "abc fix", u(2, 100, 40600, 40))
reply(u(2, 100, 40700, 150))
prompt("Summarise today's changes for the PR")
call("Bash", {"command": "git diff"}, "d" * 26000, u(2, 7000, 40800, 60))
reply(u(2, 300, 47800, 700), dt=20)

with open(S, "w") as f:
    f.write("\n".join(json.dumps(r) for r in recs) + "\n")
os.makedirs(SUB, exist_ok=True)
with open(os.path.join(SUB, "agent-demo.jsonl"), "w") as f:
    for i in range(4):
        f.write(json.dumps({"type": "assistant", "isSidechain": True, "message": {"id": f"sub_{i}", "model": "claude-haiku-5-5",
                            "usage": u(2, 3000 if i == 0 else 200, 3000 * i, 120)}}) + "\n")
json.dump({"agentType": "Explore", "description": "find discount config", "toolUseId": agent, "model": "claude-haiku-5-5"},
          open(os.path.join(SUB, "agent-demo.meta.json"), "w"))

hunt = os.path.join(D, "..", "scripts", "hunt.py")
rates = "3,3.75,0.3,15"  # illustrative demo rates only, not real pricing
subprocess.run([sys.executable, hunt, "dashboard", S, "--out", os.path.join(D, "dashboard.html"), "--rates", rates], check=True)
with open(os.path.join(D, "demo-profile.json"), "w") as f:
    subprocess.run([sys.executable, hunt, "profile", S, "--rates", rates], stdout=f, check=True)

# Project-wise demo: copies of the demo session, scaled, under three made-up projects.
import tempfile  # noqa: E402

root = tempfile.mkdtemp(prefix="token-hunter-demo-")
PROMPTS = ["Fix the failing checkout total test", "Add retry to the payment client", "Summarise today's changes for the PR",
           "Where is the discount rule configured?", "Rename OrderRef to OrderKey", "Write tests for the refund flow"]
for p_i, (proj, scale, n) in enumerate((("checkout-api", 1.0, 4), ("mobile-app", 0.5, 3), ("data-pipeline", 0.25, 2))):
    d = os.path.join(root, f"-demo-{proj}")
    os.makedirs(d)
    for s_i in range(n):
        out = []
        for r in recs:
            r = json.loads(json.dumps(r))
            if "timestamp" in r:  # spread demo sessions over a week so the cost-per-day chart has shape
                r["timestamp"] = r["timestamp"].replace("2026-12-15", f"2026-12-{9 + (p_i * 4 + s_i) % 7:02d}")
            if r["type"] == "user" and isinstance(r["message"]["content"], str):
                r["cwd"] = f"/demo/{proj}"
                r["message"]["content"] = PROMPTS[(p_i + s_i + len(out)) % len(PROMPTS)]
            if r["type"] == "assistant":
                r["message"]["id"] = f"{proj}-{s_i}-{r['message']['id']}"
                r["message"]["usage"] = {k: int(v * scale * (1 + s_i / 3)) for k, v in r["message"]["usage"].items()}
            out.append(r)
        out.append({"type": "cost-state", "totalCostUSD": round(0.37 * scale * (1 + s_i / 3), 4)})
        path = os.path.join(d, f"{proj}-{s_i}.jsonl")
        with open(path, "w") as f:
            f.write("\n".join(json.dumps(r) for r in out) + "\n")
        stamp = 1797000000 - (p_i * 4 + s_i) * 3600  # fixed, ordered timestamps
        os.utime(path, (stamp, stamp))
subprocess.run([sys.executable, hunt, "projects", "--root", root, "--days", "0", "--focus", "/demo/checkout-api",
                "--out", os.path.join(D, "projects.html")], check=True)
