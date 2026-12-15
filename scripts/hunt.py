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
import time
import webbrowser
from datetime import date, datetime, timedelta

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


def day_of(rec):
    t = ts(rec)
    return t.astimezone().strftime("%Y-%m-%d") if t else None


def cost_by_day(recs, rates=None, extra=()):
    """Cost per local day.

    With rates: every API call's usage priced at the user's rates, on the day it ran (exact).
    Without: Claude Code's running /cost total (cost-state records, no timestamp of their own);
    each increase is spread evenly over the API calls made since the previous total (approximate).
    Calls after a session's last total have no cost yet and add nothing."""
    days = defaultdict(float)
    if rates:
        calls = {}
        for k, rs in enumerate((recs, *extra)):
            for n, rec in enumerate(rs):
                msg = rec.get("message")
                if rec.get("type") == "assistant" and isinstance(msg, dict) and isinstance(msg.get("usage"), dict):
                    key = msg.get("id") or f"{k}:{n}"
                    calls[key] = (calls.get(key, (None,))[0] or day_of(rec), msg["usage"])
        for d, u in calls.values():
            if d:
                tot = sum_usage([u])
                days[d] += sum(tot[c] * r / 1e6 for c, r in zip(USAGE_KEYS, rates))
    else:
        seen, pending, prev, last_day = set(), [], 0.0, None
        for n, rec in enumerate(recs):
            last_day = day_of(rec) or last_day
            msg = rec.get("message")
            if rec.get("type") == "assistant" and isinstance(msg, dict) and msg.get("usage"):
                key = msg.get("id") or n
                if key not in seen:
                    seen.add(key)
                    pending.append(last_day)
            elif rec.get("type") == "cost-state" and isinstance(rec.get("totalCostUSD"), (int, float)):
                cur = rec["totalCostUSD"]
                delta, prev = (cur - prev if cur >= prev else cur), cur  # a drop means the total restarted
                targets = [d for d in pending if d] or ([last_day] if last_day else [])
                for d in targets:
                    days[d] += delta / len(targets)
                pending = []
    return {d: round(v, 4) for d, v in sorted(days.items()) if v > 0}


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
    # Claude Code logs its own running /cost total; used when the user gives no rates.
    engine = [r["totalCostUSD"] for r in recs if r.get("type") == "cost-state" and isinstance(r.get("totalCostUSD"), (int, float))]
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
    counts, carry = defaultdict(int), defaultdict(int)
    for f in findings:
        counts[f["kind"]] += 1
        carry[f["kind"]] += f["carry_est_tokens"]
    durations = [t["duration_s"] for t in tasks if t["duration_s"] is not None]
    all_tokens = add(main, sub_total)
    if rates:
        session_cost, source = cost(all_tokens, rates), "your rates"
    elif engine:
        session_cost, source = round(max(engine), 4), "Claude Code estimate"
    else:
        session_cost, source = None, None
    return {
        "file": os.path.abspath(path),
        "unparseable_lines": bad,
        "api_calls": n,
        "tokens": main,
        "subagent_tokens": sub_total,
        "all_tokens": all_tokens,
        "cache_hit_ratio": hit,
        "cost": session_cost,
        "cost_source": source,
        "cost_by_day": cost_by_day(recs, rates, [read_jsonl(f)[0] for f in glob.glob(
            os.path.join(os.path.splitext(path)[0], "subagents", "*.jsonl"))] if rates else ()),
        "tasks_count": len(tasks),
        "cost_per_task": round(session_cost / len(tasks), 4) if session_cost is not None and tasks else None,
        "median_task_s": statistics.median(durations) if durations else None,
        "by_model": by_model,
        "by_tool": sorted(by_tool.values(), key=lambda r: r["carry_est_tokens"], reverse=True),
        "agents": agents,
        "tasks": tasks,
        "finding_counts": dict(counts),
        "finding_carry": dict(carry),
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

SERIES = ("var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)")  # validated categorical slots 1-4


def fmt(v):
    if isinstance(v, float):
        return f"{v:,.4g}" if v < 100 else f"{v:,.0f}"
    if isinstance(v, int):
        return f"{v:,}"
    return "" if v is None else str(v)


def esc(v):
    return html.escape(fmt(v), quote=True)


def compact(n):
    if n is None:
        return "—"
    for div, s in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if abs(n) >= div:
            return f"{n / div:.1f}{s}"
    return f"{n:,.0f}" if isinstance(n, int) else f"{n:.2f}"


def flat(row):
    r = {k: v for k, v in row.items() if k != "tokens"}
    r.update({SHORT[k]: v for k, v in (row.get("tokens") or {}).items()})
    return r


def table(rows, cols):
    head = "".join(f"<th>{html.escape(c)}</th>" for c in cols)
    body = "".join("<tr>" + "".join(f"<td>{esc(r.get(c))}</td>" for c in cols) + "</tr>" for r in rows)
    return f"<div class=scroll><table><tr>{head}</tr>{body}</table></div>" if rows else "<p class=muted>none</p>"


def stacked(tokens, scale, who=""):
    total = sum(tokens.values()) or 1
    segs = "".join(
        f'<span class=seg tabindex=0 style="width:{100 * tokens[k] / scale:.3f}%;background-color:{c}" '
        f'data-tip="{html.escape(who, quote=True)}{SHORT[k]}: {tokens[k]:,} ({100 * tokens[k] / total:.1f}%)"></span>'
        for k, c in zip(USAGE_KEYS, SERIES) if tokens[k])
    return f"<div class=stack>{segs}</div>"


def legend(tokens):
    total = sum(tokens.values()) or 1
    return "<div class=legend>" + "".join(
        f"<span><i style='background:{c}'></i>{SHORT[k]} <b>{compact(tokens[k])}</b>"
        f" <em>{100 * tokens[k] / total:.1f}%</em></span>" for k, c in zip(USAGE_KEYS, SERIES)) + "</div>"


def bar(value, scale, tip):
    w = 100 * value / scale if scale else 0
    return f'<div class=track><span class=bar tabindex=0 style="width:{w:.3f}%" data-tip="{html.escape(tip, quote=True)}"></span></div>'


def tile(label, value, sub=""):
    return f"<div class=tile><div class=tl>{label}</div><div class=tv>{value}</div><div class=ts>{sub}</div></div>"


# How to fix each kind of finding: why it costs, steps, an example, and a CLAUDE.md rule.
FIXES = {
    "full_read_large_file": {
        "title": "Whole reads of large files",
        "why": "The whole file lands in context and is sent again with every later call in the session.",
        "steps": [
            "Ask for the symbol first: grep or search, then read only the lines around it.",
            "Read a range: <code>Read file offset=… limit=…</code> instead of the whole file.",
            "Keep token-hunter's read guard on: it blocks the first whole read of a file over 64 KB "
            "(lower it with <code>TOKEN_HUNTER_READ_KB</code>).",
            "Split files that keep coming up whole into smaller modules.",
        ],
        "example": "Read src/checkout/cart.py                       # ~12k tokens, re-sent every call\n"
                   "→ Grep \"def total\" src/checkout/cart.py          # line 210\n"
                   "→ Read src/checkout/cart.py offset=190 limit=60  # ~800 tokens",
        "rule": "Search for the symbol before reading a file over ~500 lines, then read only the range you need.",
    },
    "repeated_read": {
        "title": "Re-reading unchanged files",
        "why": "The same content is already in context; a second read adds it again and both copies are re-sent.",
        "steps": [
            "Point Claude at what it already read: \"use the cart.py you read earlier\".",
            "Re-read only after an edit, or a range that was not read before.",
            "If the session is long and the earlier read is far back, <code>/compact</code> with a focus beats re-reading.",
        ],
        "example": "Read cart.py → (no edits) → Read cart.py again\n→ reuse the first read; re-read only after Edit cart.py",
        "rule": "Don't re-read a file you already read unless it was edited since.",
    },
    "large_tool_output": {
        "title": "Unfiltered tool output",
        "why": "Long command or tool output (test runs, diffs, logs, JSON) stays in context for the rest of the session.",
        "steps": [
            "Quiet the tool: <code>pytest -q</code>, <code>npm test --silent</code>, <code>--quiet</code> flags.",
            "Keep the end or the errors: <code>| tail -50</code>, <code>| grep -E 'FAIL|Error'</code>.",
            "Look before you dump: <code>git diff --stat</code> before <code>git diff</code>, <code>jq</code> projections, <code>head</code>.",
            "Never hide a failure to save tokens: keep the exit status, e.g. <code>cmd | tail -50; echo exit=$?</code>.",
        ],
        "example": "pytest                        # ~7.5k tokens\n→ pytest -q 2>&1 | tail -30     # ~400 tokens, failures and summary kept",
        "rule": "Filter command output (quiet flags, tail, grep, --stat, jq) and keep errors and exit status.",
    },
    "repeated_command": {
        "title": "Re-running a command with nothing changed",
        "why": "The output is identical to the earlier run, so it only adds tokens.",
        "steps": [
            "Reuse the earlier output when no file changed in between.",
            "Re-run only to verify an edit (that is fine and not what this flags).",
            "If a command's result keeps being needed, ask Claude to note the key lines instead of re-running.",
        ],
        "example": "git log --oneline -5 → git log --oneline -5\n→ refer to the first output",
        "rule": "Don't re-run a command unless something changed since its last run.",
    },
    "low_cache_reuse": {
        "title": "Low prompt-cache reuse",
        "why": "Cache reads are the cheapest input. A low share means the prompt prefix keeps changing or the cache expires.",
        "steps": [
            "Don't edit CLAUDE.md, settings, MCP servers or the tool set in the middle of a session.",
            "Avoid switching <code>/model</code> back and forth: each switch rebuilds the cache.",
            "Long idle gaps expire the cache; for a new topic, start a fresh session instead.",
        ],
        "example": "edit CLAUDE.md mid-session → next call re-caches everything\n→ batch instruction changes between sessions",
        "rule": "Change CLAUDE.md, settings and tools between sessions, not in the middle of one.",
    },
    "subagent_heavy": {
        "title": "Heavy subagent use",
        "why": "Each subagent builds its own context and returns a summary, so wide fan-out multiplies tokens.",
        "steps": [
            "Brief each agent narrowly: the files or folders to look at and the exact question.",
            "Run search and read-only exploration on Haiku (<code>model: haiku</code>).",
            "Do small lookups inline; don't launch several agents over overlapping searches.",
        ],
        "example": "3 agents: \"look around the repo for X\"\n→ 1 Haiku agent: \"find where X is defined in src/billing/, report file:line\"",
        "rule": "Use subagents only for wide or parallel work, brief them narrowly, and prefer Haiku for search.",
    },
}


def fix_guide(p):
    """The How to fix card: one block per finding kind present, largest carry first, plus CLAUDE.md rules."""
    counts, carry = p.get("finding_counts") or {}, p.get("finding_carry") or {}
    kinds = sorted((k for k in counts if k in FIXES), key=lambda k: carry.get(k, 0), reverse=True)
    if not kinds:
        return ""
    blocks = []
    for i, k in enumerate(kinds):
        f = FIXES[k]
        steps = "".join(f"<li>{s}</li>" for s in f["steps"])
        blocks.append(
            f"<details class=fix{' open' if i == 0 else ''}><summary><span class=chip>{html.escape(k.replace('_', ' '))}</span> "
            f"<b>{html.escape(f['title'])}</b> <span class=muted>{counts[k]} found · ~{compact(carry.get(k, 0))} carry</span></summary>"
            f"<p>{html.escape(f['why'])}</p><ol>{steps}</ol><pre>{html.escape(f['example'])}</pre></details>")
    rules = "\n".join(f"- {FIXES[k]['rule']}" for k in kinds)
    return (f"<section class=card><h3>How to fix</h3><p class=muted>Largest saving first. Carry = tokens re-sent because of it (estimate).</p>"
            f"{''.join(blocks)}<h4>Add to CLAUDE.md</h4><p class=muted>So Claude avoids these in later sessions.</p>"
            f"<div class=snip><pre>{html.escape(rules)}</pre><button class=copy type=button>Copy</button></div></section>")


def day_chart(by_day, start=None, end=None, note=""):
    """Column chart of cost per day; every day in the range gets a column, empty days included."""
    if not by_day:
        return "<p class=muted>No cost recorded in this range.</p>"
    d0 = date.fromisoformat(start or min(by_day))
    d1 = date.fromisoformat(end or max(by_day))
    span = [d0 + timedelta(days=i) for i in range((d1 - d0).days + 1)]
    vals = [by_day.get(d.isoformat(), 0.0) for d in span]
    peak = max(vals) or 1
    step = max(1, -(-len(span) // 8))  # at most ~8 date labels
    cols = "".join(
        f"<div class=col tabindex=0 data-tip='{d.strftime('%a %d %b')}: ${v:,.2f}'>"
        + (f"<span style='height:{100 * v / peak:.2f}%'></span>" if v else "") + "</div>"
        for d, v in zip(span, vals))
    last = len(span) - 1
    show = lambda i: i == last or (i % step == 0 and last - i >= step)  # keep the end label clear of its neighbour
    xlab = "".join(f"<span>{d.strftime('%d %b') if show(i) else ''}</span>" for i, d in enumerate(span))
    total, active = sum(vals), sum(1 for v in vals if v)
    outside = sum(by_day.values()) - total
    best = span[vals.index(max(vals))]
    summary = (f"Total <b>${total:,.2f}</b> · average <b>${total / len(span):,.2f}</b>/day over {len(span)} days "
               f"({active} with spend) · peak <b>${max(vals):,.2f}</b> on {best.strftime('%d %b')}"
               + (f" · ${outside:,.2f} more before or after this range" if outside > 0.005 else ""))
    return (f"<p class=muted>{summary}{(' · ' + note) if note else ''}</p>"
            f"<div class=chart><div class=yax><span style='bottom:100%'>${peak:,.2f}</span>"
            f"<span style='bottom:50%'>${peak / 2:,.2f}</span><span style='bottom:0'>$0</span></div>"
            f"<div class=plot><i style='bottom:100%'></i><i style='bottom:50%'></i>{cols}</div></div>"
            f"<div class=xax>{xlab}</div>")


def cost_note(source):
    if not source:
        return ""
    if source.startswith("your rates"):
        return "your rates, per API call"
    return "Claude Code's /cost total spread over each session's API calls (approximate; pass --rates for exact)"


def session_html(p, top):
    t = p["all_tokens"]
    total = sum(t.values())
    pct = lambda x: "—" if x is None else f"{100 * x:.1f}%"
    money = lambda x: "—" if x is None else f"${x:,.4f}" if x < 1 else f"${x:,.2f}"
    counts = p["finding_counts"]
    tiles = "".join([
        tile("Total tokens", compact(total), f"{compact(sum(p['subagent_tokens'].values()))} in subagents"),
        tile("Cache hit", pct(p["cache_hit_ratio"]), "cache reads ÷ all input"),
        tile("Cost", money(p["cost"]), p.get("cost_source") or "pass --rates"),
        tile("Cost / task", money(p["cost_per_task"]), f"{p['tasks_count']} tasks"),
        tile("Median task", "—" if p["median_task_s"] is None else f"{p['median_task_s']:.0f}s", "prompt to last reply"),
        tile("Findings", str(sum(counts.values())), max(counts, key=counts.get).replace("_", " ") if counts else "clean"),
    ])
    tasks = sorted(p["tasks"], key=lambda r: sum(r["tokens"].values()), reverse=True)[:top]
    tscale = max((sum(r["tokens"].values()) for r in tasks), default=1) or 1
    task_rows = "".join(
        f"<div class=row><div class=lbl title='{html.escape(r['prompt'], quote=True)}'>{html.escape(r['prompt'])}</div>"
        f"{stacked(r['tokens'], tscale, r['prompt'][:40] + ' · ')}<div class=val>{compact(sum(r['tokens'].values()))}</div></div>"
        for r in tasks)
    tools = p["by_tool"][:top]
    cscale = max((r["carry_est_tokens"] for r in tools), default=1) or 1
    def tool_row(r):
        tip = f"{r['tool']}: {r['calls']} calls, ~{r['result_est_tokens']:,} result tokens, carry ~{r['carry_est_tokens']:,}"
        return (f"<div class=row><div class=lbl>{html.escape(r['tool'])}</div>"
                f"{bar(r['carry_est_tokens'], cscale, tip)}<div class=val>{compact(r['carry_est_tokens'])}</div></div>")
    tool_rows = "".join(tool_row(r) for r in tools)
    fscale = max((f["carry_est_tokens"] for f in p["findings"]), default=1) or 1
    def find_row(f):
        c = f["carry_est_tokens"]
        return (f"<li><span class=chip>{html.escape(f['kind'].replace('_', ' '))}</span>"
                f"<div class=fx><div>{html.escape(f['evidence'])}</div><div class=muted>→ {html.escape(f['fix'])}</div></div>"
                f"<div class=fbar>{bar(c, fscale, f'carry ~{c:,} est tokens')}<div class=val>{compact(c)}</div></div></li>")
    finds = "".join(find_row(f) for f in p["findings"])
    sessions = p.get("sessions") or []
    sscale = max((sum(r["tokens"].values()) for r in sessions), default=1) or 1
    session_rows = "".join(
        f"<div class=row><div class=lbl title='{html.escape(r['prompt'], quote=True)}'>{html.escape(r['date'])} · {html.escape(r['prompt'])}</div>"
        f"{stacked(r['tokens'], sscale, r['date'] + ' · ')}<div class=val>{compact(sum(r['tokens'].values()))}</div></div>"
        for r in sessions[:top])
    rng = p.get("day_range") or (None, None)
    day_card = (f"<section class=card><h3>Cost per day</h3>{day_chart(p['cost_by_day'], *rng, cost_note(p.get('cost_source')))}</section>"
                if p.get("cost_by_day") else "")
    session_card = (f"<section class=card><h3>Sessions</h3><p class=muted>Most recent first, split by token category.</p>"
                    f"{session_rows}</section>") if sessions else ""
    tok_cols = list(SHORT.values())
    details = "".join([
        "<h4>Tasks</h4>", table([flat(x) for x in p["tasks"]], ["prompt", "api_calls", "tool_calls", *tok_cols, "subagent_tokens", "duration_s", "cost"]),
        "<h4>Tools</h4>", table(p["by_tool"], ["tool", "calls", "errors", "result_est_tokens", "carry_est_tokens"]),
        "<h4>Subagents</h4>", table([flat(a) for a in p["agents"]], ["agent", "description", "model", "api_calls", "tool_calls", *tok_cols, "cost"]),
        "<h4>Models</h4>", table([flat(dict(v, model=k)) for k, v in p["by_model"].items()], ["model", "api_calls", *tok_cols]),
        "<h4>Cost per day</h4>", table([{"day": d, "cost": v} for d, v in (p.get("cost_by_day") or {}).items()], ["day", "cost"]),
    ])
    return f"""<div class=tiles>{tiles}</div>
{day_card}<section class=card><h3>Token mix</h3><p class=muted>All calls, subagents included. Cache reads are the cheapest category.</p>
{stacked(t, total or 1)}{legend(t)}</section>
{session_card}
<div class=grid>
<section class=card><h3>Heaviest prompts</h3><p class=muted>Split by token category.</p>{task_rows or "<p class=muted>none</p>"}</section>
<section class=card><h3>Tools by carry</h3><p class=muted>Result size × later calls that re-sent it (estimate).</p>{tool_rows or "<p class=muted>none</p>"}</section>
</div>
<section class=card><h3>Findings</h3><p class=muted>Likely unnecessary context, ranked by carry. How to fix each kind is below.</p><ul class=finds>{finds or "<li class=muted>No findings.</li>"}</ul></section>
{fix_guide(p)}
<section class=card><details><summary>All data (tables)</summary>{details}</details></section>"""


CSS = """
:root{--page:#f9f9f9;--surface:#fff;--ink:#191919;--ink2:#666;--line:#e7e7e7;--axis:#c2c2c2;
--s1:#257de0;--s2:#f47230;--s3:#00b894;--s4:#f2a600;--seq:#257de0;--chip:#eef4fd;--chipink:#1757ac;color-scheme:light dark}
@media(prefers-color-scheme:dark){:root{--page:#0b0b0b;--surface:#191919;--ink:#efefef;--ink2:#9c9c9c;--line:#303030;
--axis:#474747;--s1:#338ced;--s2:#e76624;--s3:#00a888;--s4:#d28e05;--seq:#338ced;--chip:#16263b;--chipink:#84b9f3}}
*{box-sizing:border-box}body{margin:0;background:var(--page);color:var(--ink);font:14px/1.5 ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;font-variant-numeric:tabular-nums}
header{padding:28px 32px 8px;max-width:1240px;margin:auto}header h1{margin:0;font-size:22px;letter-spacing:-.01em}
main{padding:8px 32px 40px;max-width:1240px;margin:auto}.muted{color:var(--ink2);margin:2px 0 12px;font-size:13px}
.tabs{display:flex;gap:6px;flex-wrap:wrap;margin:12px 0 4px}.tabs button{font:inherit;font-size:13px;border:1px solid var(--line);background:var(--surface);color:var(--ink2);padding:5px 12px;border-radius:999px;cursor:pointer}
.tabs button[aria-selected=true]{color:var(--ink);border-color:var(--axis);font-weight:600}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:16px 0}
.tile,.card{background:var(--surface);border:1px solid var(--line);border-radius:12px}.tile{padding:14px 16px}
.tl{font-size:12px;color:var(--ink2)}.tv{font-size:28px;font-weight:650;letter-spacing:-.02em;margin:2px 0}.ts{font-size:12px;color:var(--ink2)}
.card{padding:18px 20px;margin:12px 0}.card h3{margin:0;font-size:15px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(420px,1fr));gap:12px}.grid .card{margin:0}
.stack{display:flex;gap:2px;height:24px;align-items:stretch;min-width:0;flex:1}
.seg{padding:6px 0;background-clip:content-box;min-width:2px;outline:none}.seg:last-child{border-radius:0 4px 4px 0;clip-path:inset(6px 0 6px 0 round 0 4px 4px 0)}
.seg:hover,.seg:focus,.bar:hover,.bar:focus{filter:brightness(1.15)}
.legend{display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:10px;font-size:13px;color:var(--ink2)}.legend i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px}
.legend b{color:var(--ink);font-weight:600}.legend em{font-style:normal}
.row{display:grid;grid-template-columns:minmax(0,38%) 1fr 56px;gap:10px;align-items:center;min-height:28px}
.lbl{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:13px}.val{text-align:right;font-size:13px;color:var(--ink2)}
.track{height:24px;display:flex;align-items:center;flex:1;border-left:1px solid var(--axis)}
.bar{display:block;height:24px;padding:6px 0;background:var(--seq);background-clip:content-box;border-radius:0 4px 4px 0;min-width:2px;clip-path:inset(6px 0 6px 0 round 0 4px 4px 0)}
.finds{list-style:none;padding:0;margin:0}.finds li{display:grid;grid-template-columns:170px 1fr 220px;gap:14px;align-items:center;padding:10px 0;border-top:1px solid var(--line)}
.finds li:first-child{border-top:0}.fx .muted{margin:2px 0 0}.fbar{display:grid;grid-template-columns:1fr 56px;gap:8px;align-items:center}
.chip{justify-self:start;font-size:12px;font-weight:600;background:var(--chip);color:var(--chipink);padding:3px 10px;border-radius:999px}
details summary{cursor:pointer;font-weight:600}h4{margin:18px 0 6px;font-size:13px}.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:13px}th,td{padding:6px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top;white-space:nowrap}
th{color:var(--ink2);font-weight:600}
#tip{position:fixed;pointer-events:none;background:var(--ink);color:var(--surface);font-size:12px;padding:6px 9px;border-radius:6px;max-width:360px;z-index:9;box-shadow:0 4px 14px rgba(0,0,0,.18)}
.prow{cursor:pointer;border-radius:6px;padding:0 6px;margin:0 -6px}.prow:hover,.prow:focus{background:var(--page);outline:none}
.ptitle{margin:22px 0 0;font-size:18px}.ptitle+.muted{margin-bottom:0}
.chart{display:grid;grid-template-columns:64px 1fr;gap:8px;margin-top:4px}
.yax{position:relative;height:170px;font-size:11px;color:var(--ink2)}.yax span{position:absolute;right:0;transform:translateY(50%)}
.plot{position:relative;height:170px;display:flex;align-items:stretch;gap:2px;border-bottom:1px solid var(--axis)}
.plot i{position:absolute;left:0;right:0;border-top:1px solid var(--line);pointer-events:none}
.col{position:relative;z-index:1;flex:1;min-width:0;display:flex;align-items:flex-end;justify-content:center;outline:none}
.col span{display:block;width:100%;max-width:26px;min-height:2px;background:var(--seq);border-radius:4px 4px 0 0}
.col:hover span,.col:focus span{filter:brightness(1.15)}.col:hover,.col:focus{background:var(--page)}
.xax{display:flex;gap:2px;margin:6px 0 0 72px;font-size:11px;color:var(--ink2)}.xax span{flex:1;min-width:0;text-align:center;white-space:nowrap;overflow:visible}
.fix{border-top:1px solid var(--line);padding:10px 0}.fix:first-of-type{border-top:0}.fix summary{display:flex;gap:10px;align-items:center;flex-wrap:wrap;font-weight:400}
.fix summary .muted{margin:0}.fix ol{margin:6px 0;padding-left:22px}.fix li{margin:3px 0}.fix p{margin:8px 0 4px}
pre{background:var(--page);border:1px solid var(--line);border-radius:8px;padding:10px 12px;overflow:auto;font:12px/1.5 ui-monospace,Menlo,monospace;margin:8px 0}
code{font:12px ui-monospace,Menlo,monospace;background:var(--page);padding:1px 5px;border-radius:4px}
.snip{position:relative}.copy{position:absolute;top:8px;right:8px;font:inherit;font-size:12px;border:1px solid var(--line);background:var(--surface);color:var(--ink);border-radius:6px;padding:3px 10px;cursor:pointer}
@media(max-width:760px){.finds li{grid-template-columns:1fr}.row{grid-template-columns:minmax(0,40%) 1fr 48px}}
"""

JS = """
const tip=document.getElementById('tip');
const show=(el,x,y)=>{tip.textContent=el.dataset.tip;tip.hidden=false;
 tip.style.left=Math.min(x+14,innerWidth-tip.offsetWidth-8)+'px';tip.style.top=Math.min(y+14,innerHeight-tip.offsetHeight-8)+'px'};
document.addEventListener('mousemove',e=>{const el=e.target.closest('[data-tip]');el?show(el,e.clientX,e.clientY):tip.hidden=true});
document.addEventListener('focusin',e=>{const el=e.target.closest('[data-tip]');if(el){const r=el.getBoundingClientRect();show(el,r.left,r.bottom)}});
document.addEventListener('focusout',()=>tip.hidden=true);
const pick=id=>{document.querySelectorAll('.tabs button').forEach(x=>x.setAttribute('aria-selected',x.dataset.for===id));
 document.querySelectorAll('.session').forEach(s=>s.hidden=s.id!==id)};
document.querySelectorAll('.copy').forEach(b=>b.onclick=()=>{navigator.clipboard.writeText(b.previousElementSibling.textContent).then(()=>{b.textContent='Copied';setTimeout(()=>b.textContent='Copy',1500)})});
document.querySelectorAll('[data-for]').forEach(b=>{b.onclick=()=>{pick(b.dataset.for);if(!b.closest('.tabs'))document.getElementById(b.dataset.for).scrollIntoView({behavior:'smooth'})};
 b.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();b.onclick()}}});
"""


def dashboard(paths, rates=None, top=10):
    profs = [profile(p, rates, top) for p in paths]
    names = [os.path.splitext(os.path.basename(p["file"]))[0][:13] for p in profs]
    tabs = "".join(f"<button role=tab data-for=s{i} aria-selected={'true' if i == 0 else 'false'}>{html.escape(n)}</button>"
                   for i, n in enumerate(names)) if len(profs) > 1 else ""
    body = "".join(f"<div class=session id=s{i}{' hidden' if i else ''}>{session_html(p, top)}</div>"
                   for i, p in enumerate(profs))
    sub = f"{len(profs)} session{'s' if len(profs) != 1 else ''} · usage from provider records (not an invoice) · est = bytes/4"
    return (f"<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>Token Hunter</title><style>{CSS}</style></head><body><header><h1>Token Hunter</h1><p class=muted>{sub}</p>"
            f"<div class=tabs role=tablist>{tabs}</div></header><main>{body}</main><div id=tip hidden></div><script>{JS}</script></body></html>")



# ---------------------------------------------------------------- projects

PROJECTS_ROOT = os.path.expanduser("~/.claude/projects")
DEFAULT_OUT = os.path.expanduser("~/.claude/token-hunter/dashboard.html")


def project_cwd(path, max_lines=200):
    """The working directory a session ran in, from its first records that carry one."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        for i, line in enumerate(fh):
            if i >= max_lines:
                break
            if '"cwd"' not in line:
                continue
            try:
                cwd = json.loads(line).get("cwd")
            except (ValueError, AttributeError):
                continue
            if cwd:
                return cwd
    return None


def merge_rows(rows, key, fields):
    out = {}
    for r in rows:
        m = out.setdefault(r[key], {key: r[key], **dict.fromkeys(fields, 0)})
        for f in fields:
            m[f] += r[f]
    return list(out.values())


def merge_days(maps):
    out = defaultdict(float)
    for m in maps:
        for d, v in m.items():
            out[d] += v
    return {d: round(v, 4) for d, v in sorted(out.items())}


def project_profile(path, files, rates=None, top=10):
    """One project's sessions, profiled and summed into the shape session_html draws."""
    profs = []
    for f in files:
        try:
            p = profile(f, rates, top)
        except (OSError, UnicodeDecodeError):
            continue  # a log being written or unreadable: skip it, the rest still count
        if p["api_calls"]:
            p["mtime"] = os.path.getmtime(f)
            profs.append(p)
    if not profs:
        return None
    zero = dict.fromkeys(USAGE_KEYS, 0)
    main, sub, all_t = zero, zero, zero
    counts, carry, by_model = defaultdict(int), defaultdict(int), {}
    for p in profs:
        main, sub, all_t = add(main, p["tokens"]), add(sub, p["subagent_tokens"]), add(all_t, p["all_tokens"])
        for k, v in p["finding_counts"].items():
            counts[k] += v
        for k, v in p.get("finding_carry", {}).items():
            carry[k] += v
        for model, m in p["by_model"].items():
            agg = by_model.setdefault(model, {"api_calls": 0, "tokens": zero})
            agg["api_calls"] += m["api_calls"]
            agg["tokens"] = add(agg["tokens"], m["tokens"])
    tasks = [t for p in profs for t in p["tasks"]]
    durations = [t["duration_s"] for t in tasks if t["duration_s"] is not None]
    known = [p for p in profs if p["cost"] is not None]
    cost_all = round(sum(p["cost"] for p in known), 4) if known else None
    sources = {p["cost_source"] for p in known}
    source = (sources.pop() if len(sources) == 1 else "mixed sources") if known else None
    if known and len(known) < len(profs):
        source += f", {len(profs) - len(known)} sessions without cost"
    profs.sort(key=lambda p: p["mtime"], reverse=True)
    first_prompt = lambda p: next((t["prompt"] for t in p["tasks"] if not t["prompt"].startswith("(")), "(no prompt)")
    return {
        "name": os.path.basename(path.rstrip("/")) or path, "path": path, "last": profs[0]["mtime"],
        "api_calls": sum(p["api_calls"] for p in profs), "tokens": main, "subagent_tokens": sub, "all_tokens": all_t,
        "cache_hit_ratio": cache_hit(main), "cost": cost_all, "tasks_count": len(tasks),
        "cost_per_task": round(cost_all / len(tasks), 4) if cost_all is not None and tasks else None,
        "cost_source": source,
        "median_task_s": statistics.median(durations) if durations else None,
        "finding_counts": dict(counts),
        "finding_carry": dict(carry),
        "findings": sorted((f for p in profs for f in p["findings"]), key=lambda f: f["carry_est_tokens"], reverse=True)[:top],
        "tasks": tasks,
        "by_tool": sorted(merge_rows([r for p in profs for r in p["by_tool"]], "tool",
                                     ("calls", "errors", "result_est_tokens", "carry_est_tokens")),
                          key=lambda r: r["carry_est_tokens"], reverse=True),
        "agents": [a for p in profs for a in p["agents"]],
        "by_model": by_model,
        "cost_by_day": merge_days(p["cost_by_day"] for p in profs),
        "sessions": [{"date": datetime.fromtimestamp(p["mtime"]).strftime("%d %b %H:%M"), "prompt": first_prompt(p),
                      "tokens": p["all_tokens"], "cost": p["cost"], "file": p["file"]} for p in profs],
    }


def projects(root=PROJECTS_ROOT, days=30, rates=None, top=10):
    """Every project under root with a session log changed in the last `days` days (0 = all)."""
    cutoff = time.time() - days * 86400 if days else 0
    out = []
    for d in sorted(glob.glob(os.path.join(root, "*"))):
        files = [f for f in glob.glob(os.path.join(d, "*.jsonl")) if os.path.getmtime(f) >= cutoff]
        if not files:
            continue
        cwd = next(filter(None, (project_cwd(f) for f in files)), None) or os.path.basename(d)
        agg = project_profile(cwd, files, rates, top)
        if agg:
            out.append(agg)
    out.sort(key=lambda p: p["last"], reverse=True)
    return out


def projects_html(projs, focus=None, days=30, top=10):
    pick = next((i for i, p in enumerate(projs) if focus and os.path.abspath(focus) == os.path.abspath(p["path"])), 0)
    all_t = dict.fromkeys(USAGE_KEYS, 0)
    for p in projs:
        all_t = add(all_t, p["all_tokens"])
    costs = [p["cost"] for p in projs if p["cost"] is not None]
    src = {p["cost_source"].split(",")[0] for p in projs if p["cost"] is not None}
    n_sessions = sum(len(p["sessions"]) for p in projs)
    tiles = "".join([
        tile("Projects", str(len(projs)), f"active in the last {days} days" if days else "all time"),
        tile("Sessions", str(n_sessions), f"{sum(p['tasks_count'] for p in projs)} prompts"),
        tile("Total tokens", compact(sum(all_t.values())), "subagents included"),
        tile("Cache hit", "—" if cache_hit(all_t) is None else f"{100 * cache_hit(all_t):.1f}%", "cache reads ÷ all input"),
        tile("Cost", f"${sum(costs):,.2f}" if costs else "—",
             (src.pop() if len(src) == 1 else "mixed sources") if costs else "pass --rates"),
    ])
    overall = merge_days(p["cost_by_day"] for p in projs)
    if days:
        rng = ((date.today() - timedelta(days=days - 1)).isoformat(), date.today().isoformat())
    else:
        rng = (min(overall), max(overall)) if overall else (None, None)
    for p in projs:
        p["day_range"] = rng
    notes = {cost_note(p.get("cost_source")) for p in projs if p["cost"] is not None}
    day_card = (f"<section class=card><h3>Cost per day</h3>"
                f"{day_chart(overall, *rng, notes.pop() if len(notes) == 1 else 'mixed sources')}</section>")
    scale = max((sum(p["all_tokens"].values()) for p in projs), default=1) or 1
    rows = "".join(
        f"<div class='row prow' role=button tabindex=0 data-for=s{i} title='{html.escape(p['path'], quote=True)}'>"
        f"<div class=lbl><b>{html.escape(p['name'])}</b> <span class=muted>{len(p['sessions'])} session{'' if len(p['sessions']) == 1 else 's'}{'' if p['cost'] is None else f" · ${p['cost']:,.2f}"}</span></div>"
        f"{stacked(p['all_tokens'], scale, p['name'] + ' · ')}<div class=val>{compact(sum(p['all_tokens'].values()))}</div></div>"
        for i, p in enumerate(projs))
    counts, carry = defaultdict(int), defaultdict(int)
    for p in projs:
        for k, v in p["finding_counts"].items():
            counts[k] += v
        for k, v in (p.get("finding_carry") or {}).items():
            carry[k] += v
    overview = (f"<div class=tiles>{tiles}</div>{day_card}<section class=card><h3>Projects</h3>"
                f"<p class=muted>Click a project for its sessions, heaviest prompts, tools and findings.</p>"
                f"{rows or '<p class=muted>No sessions in range.</p>'}{legend(all_t)}</section>"
                f"{fix_guide({'finding_counts': counts, 'finding_carry': carry})}")
    tabs = "".join(f"<button role=tab data-for=s{i} aria-selected={'true' if i == pick else 'false'}>{html.escape(p['name'])}</button>"
                   for i, p in enumerate(projs))
    body = "".join(
        f"<div class=session id=s{i}{'' if i == pick else ' hidden'}><h2 class=ptitle>{html.escape(p['name'])}</h2>"
        f"<p class=muted>{html.escape(p['path'])}</p>{session_html(p, top)}</div>" for i, p in enumerate(projs))
    sub = (f"{len(projs)} projects · {n_sessions} sessions · usage from provider records (not an invoice) · est = bytes/4 · "
           f"built {datetime.now().strftime('%d %b %Y %H:%M')}")
    return (f"<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>Token Hunter: projects</title><style>{CSS}</style></head><body><header><h1>Token Hunter</h1><p class=muted>{sub}</p>"
            f"</header><main>{overview}<div class=tabs role=tablist>{tabs}</div>{body}</main>"
            f"<div id=tip hidden></div><script>{JS}</script></body></html>")


def write_html(page, out, open_it=False):
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(page)
    path = os.path.abspath(out)
    if open_it:
        webbrowser.open("file://" + path)
    return path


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
    d.add_argument("--open", action="store_true", help="open the page in the browser")
    pr = sub.add_parser("projects", help="project-wise dashboard of every session log under --root")
    pr.add_argument("--root", default=PROJECTS_ROOT)
    pr.add_argument("--days", type=int, default=30, help="only logs changed in the last N days (0 = all)")
    pr.add_argument("--out", default=DEFAULT_OUT)
    pr.add_argument("--focus", default=os.getcwd(), help="project to open first (default: current directory)")
    pr.add_argument("--rates", type=parse_rates, help=rates_help)
    pr.add_argument("--top", type=int, default=10)
    pr.add_argument("--open", action="store_true", help="open the page in the browser")
    a = ap.parse_args(argv)

    if a.cmd == "dashboard":
        print(json.dumps({"written": write_html(dashboard(a.jsonl, a.rates), a.out, a.open)}))
        return
    if a.cmd == "projects":
        projs = projects(a.root, a.days, a.rates, a.top)
        path = write_html(projects_html(projs, a.focus, a.days, a.top), a.out, a.open)
        print(json.dumps({"written": path, "projects": len(projs), "sessions": sum(len(p["sessions"]) for p in projs)}))
        return
    res = {"scan": lambda: scan(a.path, a.top),
           "usage": lambda: usage(a.jsonl, a.rates),
           "profile": lambda: profile(a.jsonl, a.rates, a.top),
           "compress-check": lambda: compress_check(a.original, a.compressed),
           "bench": lambda: bench(a.runs_csv, a.baseline, a.rates)}[a.cmd]()
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
