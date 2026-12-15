<p align="center"><img src=".claude-plugin/icon.png" alt="model-check icon" width="96"></p>

<h1 align="center">model-check</h1>

A Claude Code plugin that nudges you to the lightest model that can do the job. When you're on Opus or Sonnet and a prompt looks light (rename, typo, list, explain, summarise, commit, or a short request with no heavy words like design, debug or refactor), Claude asks before starting whether to switch with `/model`. Other prompts get nothing added, so they cost 0 extra tokens.

```
/plugin install model-check --marketplace vbanurag/token-hunter
```

Part of [token-hunter](../../README.md#model-check), which already includes it: install one or the other, not both. The README there explains how it decides, step by step.

Settings: `TOKEN_HUNTER_MODEL_COOLDOWN` (default 10) is the number of prompts between suggestions. Local only, Python standard library, MIT.
