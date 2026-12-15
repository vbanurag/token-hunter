import json, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import hunt

def test_usage_dedupes_and_costs():
    recs = [
        {"type": "assistant", "message": {"id": "m1", "model": "x", "usage": {"input_tokens": 10, "output_tokens": 1}}},
        {"type": "assistant", "message": {"id": "m1", "model": "x", "usage": {"input_tokens": 10, "output_tokens": 5}}},
        {"type": "assistant", "message": {"id": "m2", "model": "x", "usage": {"input_tokens": 3, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 20, "output_tokens": 2}}},
        {"type": "user", "message": {"content": "hi"}},
    ]
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
        f.write("\n".join(json.dumps(r) for r in recs) + "\nnot json\n")
    out = hunt.usage(f.name, [1, 1, 1, 1])
    assert out["assistant_messages"] == 2
    assert out["tokens"] == {"input_tokens": 13, "cache_creation_input_tokens": 20, "cache_read_input_tokens": 100, "output_tokens": 7}
    assert out["unparseable_lines"] == 1
    assert out["est_cost"] == round(140 / 1e6, 4)

def test_scan_flags_instruction_files():
    d = tempfile.mkdtemp()
    open(os.path.join(d, "CLAUDE.md"), "w").write("x" * 400)
    os.makedirs(os.path.join(d, "node_modules"))
    open(os.path.join(d, "node_modules", "big.js"), "w").write("y" * 9999)
    out = hunt.scan(d, 5)
    assert out["instruction_est_tokens"] == 100
    assert [r["path"] for r in out["largest_files"]] == ["CLAUDE.md"]


def _write(d, name, recs):
    p = os.path.join(d, name)
    with open(p, "w") as f:
        f.write("\n".join(json.dumps(r) for r in recs))
    return p


def _session(d):
    u = lambda n: {"input_tokens": n, "output_tokens": 1}
    big = "x" * 40000  # ~10k est tokens
    recs = [
        {"type": "user", "message": {"content": "fix the bug"}, "timestamp": "2026-12-15T10:00:00Z"},
        {"type": "assistant", "message": {"id": "a1", "usage": u(5), "content": [
            {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "/f.py"}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": big}]}},
        {"type": "assistant", "message": {"id": "a2", "usage": u(5), "content": [
            {"type": "tool_use", "id": "t2", "name": "Read", "input": {"file_path": "/f.py"}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t2", "content": big}]}},
        {"type": "assistant", "message": {"id": "a3", "usage": u(5), "content": [
            {"type": "tool_use", "id": "t3", "name": "Agent", "input": {}}]}, "timestamp": "2026-12-15T10:00:30Z"},
        {"type": "user", "message": {"content": "next task"}},
        {"type": "assistant", "message": {"id": "a4", "usage": u(7), "content": []}},
    ]
    p = _write(d, "s.jsonl", recs)
    os.makedirs(os.path.join(d, "s", "subagents"))
    _write(os.path.join(d, "s", "subagents"), "agent-1.jsonl",
           [{"type": "assistant", "message": {"id": "b1", "usage": u(100)}}])
    json.dump({"agentType": "Explore", "toolUseId": "t3"}, open(os.path.join(d, "s", "subagents", "agent-1.meta.json"), "w"))
    return p


def test_profile_attributes_tasks_tools_agents_and_findings():
    p = hunt.profile(_session(tempfile.mkdtemp()), [1, 1, 1, 1])
    assert [t["prompt"] for t in p["tasks"]] == ["fix the bug", "next task"]
    assert p["tasks"][0]["tokens"]["input_tokens"] == 115  # 3 own calls + subagent
    assert p["tasks"][0]["duration_s"] == 30
    assert p["agents"][0]["agent"] == "Explore"
    kinds = p["finding_counts"]
    assert kinds["repeated_read"] == 1 and kinds["full_read_large_file"] == 2 and kinds["subagent_heavy"] == 1
    assert p["by_tool"][0]["tool"] == "Read" and p["by_tool"][0]["carry_est_tokens"] == 10000 * 3 + 10000 * 2


def test_dashboard_escapes_html():
    d = tempfile.mkdtemp()
    p = _write(d, "x.jsonl", [{"type": "user", "message": {"content": "<script>x</script>"}},
                              {"type": "assistant", "message": {"id": "a", "usage": {"output_tokens": 1}}}])
    page = hunt.dashboard([p])
    assert "<script>x" not in page and "&lt;script&gt;" in page


def test_compress_check_flags_lost_invariants():
    d = tempfile.mkdtemp()
    a = _write(d, "a.md", [])
    open(a, "w").write("You MUST run `make test` in src/app with --fast, max 3 retries. NEVER push.")
    b = os.path.join(d, "b.md")
    open(b, "w").write("Run `make test` in src/app. NEVER push.")
    out = hunt.compress_check(a, b)
    assert not out["ok"]
    assert out["missing_invariants"] == {"flag": ["--fast"], "number": ["3"]}
    assert out["rule_words_dropped"] == {"MUST": [1, 0]}


def test_bench_compares_common_tasks():
    d = tempfile.mkdtemp()
    mk = lambda name, n: _write(d, name, [{"type": "assistant", "message": {"id": "a", "usage": {"input_tokens": n}}}])
    mk("b1.jsonl", 100); mk("v1.jsonl", 60); mk("v2.jsonl", 999)
    with open(os.path.join(d, "runs.csv"), "w") as f:
        f.write("task,variant,jsonl,success\nt1,base,b1.jsonl,1\nt1,lean,v1.jsonl,0\nt2,lean,v2.jsonl,1\n")
    out = hunt.bench(os.path.join(d, "runs.csv"), "base")
    assert out["common_tasks"] == ["t1"]
    assert out["variants"]["lean"]["savings_pct_vs_baseline"] == 40.0
    assert out["variants"]["lean"]["success_delta_vs_baseline"] == -1.0
