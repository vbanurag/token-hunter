import json, os, sys, tempfile, time
from pathlib import Path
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
    base = Path(d).resolve()
    p = (base / name).resolve()
    if p.parent != base:  # test fixtures only ever write directly into their temp folder
        raise ValueError(f"fixture name escapes its folder: {name!r}")
    with open(p, "w") as f:
        f.write("\n".join(json.dumps(r) for r in recs))
    return str(p)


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


def _proj_session(root, proj, name, cwd, n, cost=None, age_days=0):
    d = os.path.join(root, proj)
    os.makedirs(d, exist_ok=True)
    recs = [{"type": "user", "cwd": cwd, "message": {"content": f"task in {cwd}"}, "timestamp": "2026-12-15T10:00:00Z"},
            {"type": "assistant", "message": {"id": name, "model": "claude-sonnet-5-5",
             "usage": {"input_tokens": n, "cache_read_input_tokens": 3 * n, "output_tokens": 1}}}]
    if cost is not None:
        recs.append({"type": "cost-state", "totalCostUSD": cost / 2})
        recs.append({"type": "cost-state", "totalCostUSD": cost})
    p = _write(d, name + ".jsonl", recs)
    old = time.time() - age_days * 86400
    os.utime(p, (old, old))
    return p


def test_projects_group_by_cwd_filter_by_age_and_use_claude_code_cost():
    root = tempfile.mkdtemp()
    _proj_session(root, "-a", "s1", "/w/alpha", 100, cost=2.0)
    _proj_session(root, "-a", "s2", "/w/alpha", 50, cost=1.0)
    _proj_session(root, "-b", "s3", "/w/beta", 10)
    _proj_session(root, "-c", "s4", "/w/old", 999, age_days=60)
    projs = {p["name"]: p for p in hunt.projects(root, days=30)}
    assert set(projs) == {"alpha", "beta"}
    a = projs["alpha"]
    assert len(a["sessions"]) == 2 and a["all_tokens"]["input_tokens"] == 150
    assert a["cost"] == 3.0 and a["cost_source"] == "Claude Code estimate"
    assert projs["beta"]["cost"] is None
    assert a["cache_hit_ratio"] == 0.75
    assert {p["name"] for p in hunt.projects(root, days=0)} == {"alpha", "beta", "old"}


def test_rates_override_claude_code_cost_and_focus_picks_tab():
    root = tempfile.mkdtemp()
    _proj_session(root, "-a", "s1", "/w/alpha", 1_000_000, cost=99.0)
    _proj_session(root, "-b", "s2", "/w/beta", 10)
    projs = hunt.projects(root, days=0, rates=[1, 1, 1, 1])
    alpha = next(p for p in projs if p["name"] == "alpha")
    assert alpha["cost"] == 4.0 and alpha["cost_source"] == "your rates"
    page = hunt.projects_html(projs, focus="/w/beta")
    beta_i = [p["name"] for p in projs].index("beta")
    assert f"<div class=session id=s{beta_i}><h2" in page
    assert "<script>x" not in page


def test_cost_by_day_spreads_claude_code_total_over_calls():
    a = lambda i, day: {"type": "assistant", "timestamp": f"2026-12-{day}T12:00:00Z",
                        "message": {"id": i, "usage": {"input_tokens": 1}}}
    recs = [a("m1", 10), a("m1", 10), a("m2", 10), a("m3", 11), {"type": "cost-state", "totalCostUSD": 3.0},
            a("m4", 12), {"type": "cost-state", "totalCostUSD": 5.0}, a("m5", 13)]
    days = hunt.cost_by_day(recs)
    # 3.0 over m1,m2 (day 10) and m3 (day 11); 2.0 to m4 (day 12); m5 has no total yet
    assert days == {"2026-12-10": 2.0, "2026-12-11": 1.0, "2026-12-12": 2.0}


def test_cost_by_day_with_rates_prices_each_call_and_its_subagents():
    main = [{"type": "assistant", "timestamp": "2026-12-10T12:00:00Z",
             "message": {"id": "a", "usage": {"input_tokens": 1_000_000}}}]
    sub = [{"type": "assistant", "timestamp": "2026-12-11T12:00:00Z",
            "message": {"id": "b", "usage": {"output_tokens": 1_000_000}}}]
    assert hunt.cost_by_day(main, [2, 0, 0, 10], [sub]) == {"2026-12-10": 2.0, "2026-12-11": 10.0}


def test_day_chart_fills_empty_days_and_notes_spend_outside_range():
    page = hunt.day_chart({"2026-12-01": 1.0, "2026-12-03": 3.0, "2026-11-01": 9.0}, "2026-12-01", "2026-12-03")
    assert page.count("class=col ") == 3 and "Total <b>$4.00</b>" in page
    assert "$9.00 more before or after this range" in page


def test_fix_guide_ranks_kinds_by_carry_and_lists_rules():
    page = hunt.fix_guide({"finding_counts": {"repeated_read": 1, "large_tool_output": 3, "unknown_kind": 9},
                           "finding_carry": {"repeated_read": 50, "large_tool_output": 900_000}})
    assert page.index("Unfiltered tool output") < page.index("Re-reading unchanged files")
    assert "unknown" not in page and "<details class=fix open>" in page
    assert "- Filter command output" in page and "- Don&#x27;t re-read a file" in page
    assert hunt.fix_guide({"finding_counts": {}}) == ""


def test_fixture_writer_refuses_paths_outside_its_folder():
    import pytest
    d = tempfile.mkdtemp()
    for bad in ("../escape.jsonl", "/etc/x.jsonl", "sub/../../x.jsonl"):
        with pytest.raises(ValueError):
            _write(d, bad, [])
