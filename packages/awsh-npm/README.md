# `@aitherium/awsh`

Unified MIT npm launcher for **`awsh` / `aither`** — the AitherOS interactive AI agent shell and OpenTUI.

## Install

```bash
npm install -g @aitherium/awsh
aither
```

Or install directly via the one-line bootstrap:

- **macOS / Linux:** `curl -fsSL https://a30.sh/awsh | sh`
- **Windows PowerShell:** `irm https://a30.run/awsh | iex`
- **Python (`uv`):** `uv tool install awsh-tui`

## How it works

`@aitherium/awsh` provides the `awsh`, `aither`, and `aither-tui` commands and automatically installs or upgrades the MIT `awsh-tui` runtime (with bundled OpenTUI, local LLM auto-discovery, and AitherMesh support) via `uv`.

Source & documentation: https://github.com/Aitherium/awsh
