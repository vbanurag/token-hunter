# Token Hunter: commands

Run these from your clone of this repo, so the script is always the one you checked out. The installed plugin's copy is at `~/.claude/plugins/cache/token-hunter/token-hunter/<version>/scripts/hunt.py` (`claude plugin list` shows the version); use that exact path, not a wildcard. Commands below assume `cd ~/Desktop/project/token-hunter`.

`S=~/.claude/projects/<project-dir>`, where the project dir is your path with `/` replaced by `-`, e.g. `-Users-anuragsharma-Desktop-project-kapture-triage`.

## In Claude Code

| Ask | What happens |
|---|---|
| `/token-hunter audit .` | Top 3-5 token-waste findings for this repo |
| `/token-hunter lean <task>` | Do the task with minimal context and output |
| `/token-hunter compress CLAUDE.md` | Shorter version as a proposal, checked for lost rules |
| `/token-hunter usage <file.jsonl>` | Token totals for one session |
| `/token-hunter budget 200000 <task>` | Soft budget with warnings |
| `/token-hunter profile this session` | Where tokens went, by prompt, tool, agent and model |
| "use token-observer on this session" | Cheap Haiku subagent runs the profile and reports |
| `/model haiku` / `sonnet` / `opus` | Switch model (after the model check suggests it) |

## Scripts

```sh
# Repo scan: instruction files + largest files (estimates)
python3 scripts/hunt.py scan . --top 10

# Newest session log for a project
ls -t $S/*.jsonl | head -1

# Usage totals; add cost with your own USD-per-million rates
python3 scripts/hunt.py usage "$(ls -t $S/*.jsonl | head -1)"
python3 scripts/hunt.py usage FILE.jsonl --rates INPUT,CACHE_WRITE,CACHE_READ,OUTPUT

# Profile + observer findings (includes subagents)
python3 scripts/hunt.py profile FILE.jsonl --top 8 [--rates ...]

# Dashboard of the last 5 sessions
python3 scripts/hunt.py projects --open [--days 30] [--focus DIR] [--rates ...]   # project-wise, all projects
python3 scripts/hunt.py dashboard FILE.jsonl... --out ~/token-hunter.html --open [--rates ...]   # chosen sessions

# Check a compressed prompt kept its invariants
python3 scripts/hunt.py compress-check CLAUDE.md CLAUDE.proposed.md

# Benchmark variants (runs.csv: task,variant,jsonl,success)
claude -p "<task>" --model sonnet --output-format json   # gives session_id; log is $S/<session_id>.jsonl
python3 scripts/hunt.py bench runs.csv --baseline <variant> [--rates ...]

# Tests
python3 -m pytest -q ~/Desktop/project/token-hunter/tests
```

## Install / enable

```sh
/plugin install token-hunter --marketplace vbanurag/token-hunter   # skill + agent + hooks
/plugin install model-check --marketplace vbanurag/token-hunter    # only the model check (not with token-hunter)
/reload-plugins                                                   # load without restarting
claude plugin disable token-hunter@token-hunter                   # turn off (enable to turn on)
claude plugin update token-hunter@token-hunter                    # pull the latest
```

## Hooks

```sh
TOKEN_HUNTER_READ_KB=128 claude      # raise the large-read threshold for one session (default 64)
TOKEN_HUNTER_MODEL_COOLDOWN=5 claude # suggest a lighter model at most every 5 prompts (default 10)
rm -rf "${TMPDIR:-/tmp}"/token-hunter # reset per-session hook state
```
