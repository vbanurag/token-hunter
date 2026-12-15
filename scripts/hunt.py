#!/usr/bin/env python3
"""Token Hunter: local token-waste analysis for repos and Claude Code sessions.

  scan PATH              instruction files + largest text files (estimates)
  usage JSONL            provider-recorded usage totals for one session
  profile JSONL          usage by task, tool, subagent, model + observer findings
  compress-check A B     did compressed text B keep A's invariants? token delta
  bench RUNS.csv         variants compared: tokens/cost vs task success
  dashboard JSONL...     static HTML: tokens, cache, latency, cost per task

Local only: no network, never prints file contents. Estimates = UTF-8 bytes / 4.
"""
import argparse
import csv
import glob
import html
import json
import os
import re
import statistics
import sys
from collections import defaultdict
from datetime import datetime

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache",
             ".pytest_cache", ".tox", "dist", "build", ".next", ".idea", "target"}
# Files agents commonly load into every session.
INSTRUCTION_NAMES = {"CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", "GEMINI.md",
                     ".cursorrules", ".windsurfrules", "copilot-instructions.md"}
BINARY_EXT = {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".zip", ".gz", ".ico", ".woff",
              ".woff2", ".ttf", ".mp4", ".so", ".dylib", ".pyc", ".jar", ".db", ".sqlite"}
USAGE_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
SHORT = dict(zip(USAGE_KEYS, ("input", "cache_write", "cache_read", "output")))
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
LARGE_READ, LARGE_OUTPUT = 8000, 5000  # est tokens


def est_tokens(nbytes):
    return nbytes // 4


def est_text(s):
    return est_tokens(len(s.encode("utf-8")))


# ---------------------------------------------------------------- scan

def is_instruction(rel):
    name = os.path.basename(rel)
    return (name in INSTRUCTION_NAMES or name == "SKILL.md"
            or rel.startswith((".cursor/rules", ".claude/agents", ".claude/commands")))


def scan(root, top):
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        sys.exit(f"not a directory: {root}")
    files, instr, total, count = [], [], 0, 0
    for d, dirs, names in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        for n in names:
            p = os.path.join(d, n)
            if os.path.islink(p) or os.path.splitext(n)[1].lower() in BINARY_EXT:
                continue
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            rel = os.path.relpath(p, root)
            count += 1
            total += size
            files.append((size, rel))
            if is_instruction(rel):
                instr.append((size, rel))
    files.sort(reverse=True)
    instr.sort(reverse=True)
    row = lambda s, r: {"path": r, "bytes": s, "est_tokens": est_tokens(s)}
    return {
        "root": root,
        "method": "estimate: utf8_bytes/4; on-disk potential context, not consumed tokens",
        "text_files": count,
        "total_est_tokens": est_tokens(total),
        "instruction_files": [row(s, r) for s, r in instr],
        "instruction_est_tokens": est_tokens(sum(s for s, _ in instr)),
        "largest_files": [row(s, r) for s, r in files[:top]],
    }


# ---------------------------------------------------------------- session parsing

def read_jsonl(path):
    recs, bad = [], 0
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except ValueError:
                bad += 1
                continue
            if isinstance(rec, dict):
                recs.append(rec)
    return recs, bad


def blocks(msg):
    c = msg.get("content")
    if isinstance(c, str):
        return [{"type": "text", "text": c}]
    return [b for b in c or [] if isinstance(b, dict)]


def result_tokens(block):
    c = block.get("content")
    if isinstance(c, str):
        return est_text(c)
    # shortcut: image blocks in tool results count as 0; upgrade if screenshots dominate.
    return sum(est_text(b.get("text", "")) for b in c or [] if isinstance(b, dict))


def ts(rec):
    t = rec.get("timestamp")
    try:
        return datetime.fromisoformat(t.replace("Z", "+00:00")) if t else None
    except (ValueError, AttributeError):
        return None


def prompt_text(rec, bl):
    if rec.get("isMeta") or rec.get("isCompactSummary"):
        return None
    if any(b.get("type") == "tool_result" for b in bl):
        return None
    t = " ".join(b.get("text", "") for b in bl if b.get("type") == "text")
    return " ".join(t.split())[:80] or None


def new_task(prompt, t):
    return {"prompt": prompt, "start": t, "end": t, "tool_calls": 0}


def analyse(recs):
    """Walk one transcript: assistant usage (deduped by message id), tool calls, tasks.

    A task is everything from one real user prompt to the next."""
    msgs, tools, no_id = {}, {}, 0
    tasks = [new_task("(before first prompt)", None)]
    for n, rec in enumerate(recs):
        msg = rec.get("message")
        if not isinstance(msg, dict):
            continue
        bl, t, ti = blocks(msg), ts(rec), len(tasks) - 1
        if rec.get("type") == "user":
            p = prompt_text(rec, bl)
            if p:
                tasks.append(new_task(p, t))
            for b in bl:
                tu = tools.get(b.get("tool_use_id")) if b.get("type") == "tool_result" else None
                if tu:
                    tu.update(result_tokens=result_tokens(b), error=bool(b.get("is_error")), at=len(msgs))
        elif rec.get("type") == "assistant":
            if isinstance(msg.get("usage"), dict):
                mid = msg.get("id")
                if mid is None:
                    no_id += 1
                    mid = f"__rec{n}"
                # Streaming writes one record per content block with the same id; keep the last.
                msgs[mid] = (msg.get("model", "unknown"), msg["usage"], msgs.get(mid, (0, 0, ti))[2])
            for b in bl:
                if b.get("type") == "tool_use":
                    tools[b.get("id")] = {"name": b.get("name", "?"), "input": b.get("input") or {},
                                          "task": ti, "result_tokens": 0, "error": False, "at": len(msgs)}
                    tasks[ti]["tool_calls"] += 1
        if t:
            tasks[-1]["end"] = t
    return {"msgs": msgs, "tools": tools, "tasks": tasks, "no_id": no_id}


def sum_usage(usages):
    tot = dict.fromkeys(USAGE_KEYS, 0)
    for u in usages:
        for k in USAGE_KEYS:
            tot[k] += int(u.get(k) or 0)
    return tot


def add(a, b):
    return {k: a[k] + b[k] for k in USAGE_KEYS}


def cost(tot, rates):
    return round(sum(tot[k] * r / 1e6 for k, r in zip(USAGE_KEYS, rates)), 4) if rates else None


def cache_hit(tot):
    denom = tot["input_tokens"] + tot["cache_creation_input_tokens"] + tot["cache_read_input_tokens"]
    return round(tot["cache_read_input_tokens"] / denom, 3) if denom else None


# ---------------------------------------------------------------- usage

def usage(path, rates=None):
    recs, bad = read_jsonl(path)
    a = analyse(recs)
    models = defaultdict(int)
    for model, _, _ in a["msgs"].values():
        models[model] += 1
    totals = sum_usage(u for _, u, _ in a["msgs"].values())
    out = {
        "file": os.path.abspath(path),
        "lines": len(recs) + bad,
        "unparseable_lines": bad,
        "assistant_messages": len(a["msgs"]),
        "messages_without_id": a["no_id"],
        "models": dict(models),
        "tokens": totals,
        "note": "observed records, not an invoice",
    }
    if not a["msgs"]:
        out["limitation"] = "no assistant usage records found; schema may be unsupported"
    if rates:
        out["est_cost"] = cost(totals, rates)
        out["rates_per_million"] = dict(zip(USAGE_KEYS, rates))
    return out


# ---------------------------------------------------------------- profile + observer

def subagents(path):
    out = []
    for f in sorted(glob.glob(os.path.join(os.path.splitext(path)[0], "subagents", "*.jsonl"))):
        try:
            with open(f[:-len(".jsonl")] + ".meta.json", encoding="utf-8") as fh:
                meta = json.load(fh)
        except (OSError, ValueError):
            meta = {}
        out.append((meta, analyse(read_jsonl(f)[0])))
    return out


def finding(kind, evidence, fix, tokens, carry):
    return {"kind": kind, "evidence": evidence, "fix": fix, "est_tokens": tokens, "carry_est_tokens": carry}


def observe(a):
    """Flag tool calls that pulled in context the agent likely did not need.

    carry = result tokens x later API calls that re-sent them (until compaction)."""
    # shortcut: compaction is ignored, so carry over-counts in compacted sessions.
    n, found = len(a["msgs"]), []
    reads, cmds, edits = defaultdict(set), {}, 0
    for tu in a["tools"].values():
        name, inp, rt = tu["name"], tu["input"], tu["result_tokens"]
        carry = rt * max(n - tu["at"], 1)
        if name in EDIT_TOOLS:
            reads.pop(inp.get("file_path") or inp.get("notebook_path"), None)
            edits += 1
            continue
        if name == "Read":
            path, rng = inp.get("file_path"), (inp.get("offset"), inp.get("limit"))
            if rng in reads[path] and rt:
                found.append(finding("repeated_read", f"{path} read again, unchanged",
                                     "reuse the earlier read; re-read only after edits", rt, carry))
            reads[path].add(rng)
            if not inp.get("limit") and rt > LARGE_READ:
                found.append(finding("full_read_large_file", f"{path}: ~{rt} tokens read whole",
                                     "grep for the symbol, then Read with offset/limit", rt, carry))
        elif rt > LARGE_OUTPUT:
            what = (inp.get("command") or json.dumps(inp))[:70]
            found.append(finding("large_tool_output", f"{name}: ~{rt} tokens from {what}",
                                 "filter output (grep, tail, jq, --quiet); keep errors and exit status", rt, carry))
        if name == "Bash":
            cmd = inp.get("command")
            # shortcut: edits made through Bash (sed -i, scripts) are not seen, so a rerun after one is flagged.
            if cmds.get(cmd) == edits:
                found.append(finding("repeated_command", f"same command, no edits between: {cmd[:70]}",
                                     "reuse the earlier output", rt, carry))
            cmds[cmd] = edits
    return found


def profile(path, rates=None, top=8):
    recs, bad = read_jsonl(path)
    a, subs = analyse(recs), subagents(path)
    n = len(a["msgs"])
    per_task = defaultdict(list)
    by_model = {}
    for model, u, ti in a["msgs"].values():
        per_task[ti].append(u)
        m = by_model.setdefault(model, {"api_calls": 0, "tokens": dict.fromkeys(USAGE_KEYS, 0)})
        m["api_calls"] += 1
        m["tokens"] = add(m["tokens"], sum_usage([u]))
    main = sum_usage(u for _, u, _ in a["msgs"].values())

    agents, sub_by_task, sub_total = [], defaultdict(lambda: dict.fromkeys(USAGE_KEYS, 0)), dict.fromkeys(USAGE_KEYS, 0)
    for meta, sa in subs:
        tot = sum_usage(u for _, u, _ in sa["msgs"].values())
        ti = a["tools"].get(meta.get("toolUseId"), {}).get("task", 0)
        sub_by_task[ti] = add(sub_by_task[ti], tot)
        sub_total = add(sub_total, tot)
        agents.append({"agent": meta.get("agentType", "?"), "description": (meta.get("description") or "")[:60],
                       "model": meta.get("model"), "api_calls": len(sa["msgs"]),
                       "tool_calls": len(sa["tools"]), "tokens": tot, "cost": cost(tot, rates)})

    tasks = []
    for i, t in enumerate(a["tasks"]):
        if not per_task[i] and i not in sub_by_task:
            continue
        sub = sub_by_task.get(i, dict.fromkeys(USAGE_KEYS, 0))
        both = add(sum_usage(per_task[i]), sub)
        dur = (t["end"] - t["start"]).total_seconds() if t["start"] and t["end"] else None
        tasks.append({"prompt": t["prompt"], "api_calls": len(per_task[i]), "tool_calls": t["tool_calls"],
                      "tokens": both, "subagent_tokens": sum(sub.values()), "duration_s": dur,
                      "cost": cost(both, rates)})

    by_tool = {}
    for tu in a["tools"].values():
        r = by_tool.setdefault(tu["name"], {"tool": tu["name"], "calls": 0, "errors": 0,
                                            "result_est_tokens": 0, "carry_est_tokens": 0})
        r["calls"] += 1
        r["errors"] += tu["error"]
        r["result_est_tokens"] += tu["result_tokens"]
        r["carry_est_tokens"] += tu["result_tokens"] * max(n - tu["at"], 1)

    findings = observe(a)
    hit = cache_hit(main)
    if hit is not None and hit < 0.6 and n > 5:
        findings.append(finding("low_cache_reuse", f"cache_read share {hit}",
                                "keep instructions and tool set stable mid-session; avoid long idle gaps",
                                main["cache_creation_input_tokens"], main["cache_creation_input_tokens"]))
    if sum(sub_total.values()) > 0.5 * sum(main.values()) > 0:
        findings.append(finding("subagent_heavy", f"subagents used {sum(sub_total.values())} vs main {sum(main.values())}",
                                "brief agents narrowly; do small lookups inline", 0, sum(sub_total.values())))
    findings.sort(key=lambda f: f["carry_est_tokens"], reverse=True)
    counts = defaultdict(int)
    for f in findings:
        counts[f["kind"]] += 1
    durations = [t["duration_s"] for t in tasks if t["duration_s"] is not None]
    all_tokens = add(main, sub_total)
    return {
        "file": os.path.abspath(path),
        "unparseable_lines": bad,
        "api_calls": n,
        "tokens": main,
        "subagent_tokens": sub_total,
        "all_tokens": all_tokens,
        "cache_hit_ratio": hit,
        "cost": cost(all_tokens, rates),
        "tasks_count": len(tasks),
        "cost_per_task": round(cost(all_tokens, rates) / len(tasks), 4) if rates and tasks else None,
        "median_task_s": statistics.median(durations) if durations else None,
        "by_model": by_model,
        "by_tool": sorted(by_tool.values(), key=lambda r: r["carry_est_tokens"], reverse=True),
        "agents": agents,
        "tasks": tasks,
        "finding_counts": dict(counts),
        "findings": findings[:top],
        "method": "usage = provider records; *_est_tokens = bytes/4; carry = result x later API calls",
    }


# ---------------------------------------------------------------- compress-check

INVARIANTS = {
    "code": re.compile(r"`[^`\n]+`"),
    "url": re.compile(r"https?://\S+"),
    "path": re.compile(r"(?<![\w.:/])(?:~|\.{1,2})?/?(?:[\w.-]+/)+[\w.-]+"),
    "flag": re.compile(r"(?<![\w-])--?[a-zA-Z][\w-]*"),
    "number": re.compile(r"(?<![\w.])\d+(?:\.\d+)?%?"),
}
RULE_WORDS = re.compile(r"\b(MUST|NEVER|ALWAYS|DO NOT|DON'T|REQUIRED|IMPORTANT|ONLY)\b")
LIST_MARK = re.compile(r"^\s*\d+[.)]\s", re.M)


def invariants(text):
    text = LIST_MARK.sub("", text)
    # Sentence punctuation is not part of a path or URL.
    return {k: {m.rstrip(".,;:)") if k in ("path", "url") else m for m in rx.findall(text)}
            for k, rx in INVARIANTS.items()}


def compress_check(orig_path, new_path):
    with open(orig_path, encoding="utf-8") as a, open(new_path, encoding="utf-8") as b:
        orig, new = a.read(), b.read()
    oi, ni = invariants(orig), invariants(new)
    missing = {k: sorted(oi[k] - ni[k]) for k in oi if oi[k] - ni[k]}
    ow, nw = RULE_WORDS.findall(orig), RULE_WORDS.findall(new)
    weaker = {w: [ow.count(w), nw.count(w)] for w in set(ow) if nw.count(w) < ow.count(w)}
    o, n = est_text(orig), est_text(new)
    return {
        "orig_est_tokens": o, "new_est_tokens": n,
        "savings_pct": round(100 * (o - n) / o, 1) if o else None,
        "missing_invariants": missing,
        "rule_words_dropped": weaker,
        "ok": not missing and not weaker,
        "note": "mechanical check only; still review meaning by hand",
    }


# ---------------------------------------------------------------- bench

def session_tokens(path):
    a = analyse(read_jsonl(path)[0])
    tot = sum_usage(u for _, u, _ in a["msgs"].values())
    for _, sa in subagents(path):
        tot = add(tot, sum_usage(u for _, u, _ in sa["msgs"].values()))
    return tot


def bench(csv_path, baseline, rates=None):
    """runs.csv columns: task,variant,jsonl,success (1/0). Compares only tasks every variant ran."""
    base_dir = os.path.dirname(os.path.abspath(csv_path))
    runs = defaultdict(lambda: defaultdict(list))  # variant -> task -> [(tokens, success)]
    with open(csv_path, encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            tot = session_tokens(os.path.join(base_dir, os.path.expanduser(r["jsonl"])))
            runs[r["variant"]][r["task"]].append((tot, r["success"].strip() in ("1", "true", "yes")))
    if baseline not in runs:
        sys.exit(f"baseline variant {baseline!r} not in {sorted(runs)}")
    common = set.intersection(*(set(t) for t in runs.values()))
    metric = (lambda t: cost(t, rates)) if rates else (lambda t: sum(t.values()))
    out = {}
    for variant, tasks in runs.items():
        vals = [metric(tok) for task in common for tok, _ in tasks[task]]
        oks = [ok for task in common for _, ok in tasks[task]]
        out[variant] = {"runs": len(vals), "success_rate": round(sum(oks) / len(oks), 3) if oks else None,
                        "mean_per_run": round(sum(vals) / len(vals), 4) if vals else None,
                        "per_success": round(sum(vals) / sum(oks), 4) if sum(oks) else None}
    b = out[baseline]
    for v in out.values():
        v["savings_pct_vs_baseline"] = (round(100 * (b["mean_per_run"] - v["mean_per_run"]) / b["mean_per_run"], 1)
                                        if b["mean_per_run"] else None)
        v["success_delta_vs_baseline"] = (round(v["success_rate"] - b["success_rate"], 3)
                                          if None not in (v["success_rate"], b["success_rate"]) else None)
    return {"metric": "cost (user rates)" if rates else "tokens, all 4 categories summed",
            "common_tasks": sorted(common), "baseline": baseline, "variants": out}


# ---------------------------------------------------------------- dashboard

def fmt(v):
    if isinstance(v, float):
        return f"{v:,.4g}" if v < 100 else f"{v:,.0f}"
    if isinstance(v, int):
        return f"{v:,}"
    return "" if v is None else str(v)


def flat(row):
    r = {k: v for k, v in row.items() if k != "tokens"}
    r.update({SHORT[k]: v for k, v in (row.get("tokens") or {}).items()})
    return r


def table(rows, cols):
    head = "".join(f"<th>{html.escape(c)}</th>" for c in cols)
    body = "".join("<tr>" + "".join(f"<td>{html.escape(fmt(r.get(c)))}</td>" for c in cols) + "</tr>"
                   for r in rows)
    return f"<table><tr>{head}</tr>{body}</table>" if rows else "<p class=muted>none</p>"


def dashboard(paths, rates=None, top=10):
    tok_cols = list(SHORT.values())
    profs = [profile(p, rates, top) for p in paths]
    summary = [dict(flat({"tokens": p["all_tokens"]}), session=os.path.splitext(os.path.basename(p["file"]))[0][:13],
                    api_calls=p["api_calls"], tasks=p["tasks_count"], cache_hit=p["cache_hit_ratio"],
                    cost=p["cost"], cost_per_task=p["cost_per_task"], median_task_s=p["median_task_s"])
               for p in profs]
    parts = ["<h1>Token Hunter</h1><p class=muted>Usage = provider records (not an invoice). "
             "est = bytes/4. carry = result tokens x later API calls. Cost only with user-supplied rates.</p>",
             "<h2>Sessions</h2>", table(summary, ["session", "api_calls", "tasks", *tok_cols, "cache_hit",
                                                  "cost", "cost_per_task", "median_task_s"])]
    for p in profs:
        parts += [f"<h2>{html.escape(os.path.basename(p['file']))}</h2>",
                  "<h3>Findings</h3>", table(p["findings"], ["kind", "evidence", "fix", "est_tokens", "carry_est_tokens"]),
                  "<h3>Tasks</h3>", table([flat(t) for t in p["tasks"]],
                                          ["prompt", "api_calls", "tool_calls", *tok_cols, "subagent_tokens", "duration_s", "cost"]),
                  "<h3>Tools</h3>", table(p["by_tool"][:top], ["tool", "calls", "errors", "result_est_tokens", "carry_est_tokens"]),
                  "<h3>Subagents</h3>", table([flat(a) for a in p["agents"]],
                                              ["agent", "description", "model", "api_calls", "tool_calls", *tok_cols, "cost"]),
                  "<h3>Models</h3>", table([flat(dict(v, model=k)) for k, v in p["by_model"].items()],
                                           ["model", "api_calls", *tok_cols])]
    css = ("body{font:14px system-ui,sans-serif;margin:2rem;color:#1f2328;background:#fff}"
           "table{border-collapse:collapse;margin:.5rem 0 1.5rem;width:100%}"
           "th,td{border-bottom:1px solid #d0d7de;padding:4px 8px;text-align:left;vertical-align:top}"
           "td{font-variant-numeric:tabular-nums}th{background:#f6f8fa}.muted{color:#59636e}"
           "@media(prefers-color-scheme:dark){body{background:#0d1117;color:#e6edf3}"
           "th{background:#161b22}th,td{border-color:#30363d}.muted{color:#9198a1}}")
    return f"<!DOCTYPE html><html><head><meta charset=utf-8><title>Token Hunter</title><style>{css}</style></head><body>{''.join(parts)}</body></html>"


# ---------------------------------------------------------------- cli

def parse_rates(s):
    vals = [float(x) for x in s.split(",")]
    if len(vals) != 4:
        raise argparse.ArgumentTypeError("need 4 rates: INPUT,CACHE_WRITE,CACHE_READ,OUTPUT")
    return vals


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    rates_help = "USD per million: INPUT,CACHE_WRITE,CACHE_READ,OUTPUT"
    s = sub.add_parser("scan")
    s.add_argument("path")
    s.add_argument("--top", type=int, default=10)
    for name in ("usage", "profile"):
        p = sub.add_parser(name)
        p.add_argument("jsonl")
        p.add_argument("--rates", type=parse_rates, help=rates_help)
        p.add_argument("--top", type=int, default=8)
    c = sub.add_parser("compress-check")
    c.add_argument("original")
    c.add_argument("compressed")
    b = sub.add_parser("bench")
    b.add_argument("runs_csv")
    b.add_argument("--baseline", required=True)
    b.add_argument("--rates", type=parse_rates, help=rates_help)
    d = sub.add_parser("dashboard")
    d.add_argument("jsonl", nargs="+")
    d.add_argument("--out", required=True)
    d.add_argument("--rates", type=parse_rates, help=rates_help)
    a = ap.parse_args(argv)

    if a.cmd == "dashboard":
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(dashboard(a.jsonl, a.rates))
        print(json.dumps({"written": os.path.abspath(a.out)}))
        return
    res = {"scan": lambda: scan(a.path, a.top),
           "usage": lambda: usage(a.jsonl, a.rates),
           "profile": lambda: profile(a.jsonl, a.rates, a.top),
           "compress-check": lambda: compress_check(a.original, a.compressed),
           "bench": lambda: bench(a.runs_csv, a.baseline, a.rates)}[a.cmd]()
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
