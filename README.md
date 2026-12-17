> **ARCHIVED — MOVED TO [`Aitherium/awsh`](https://github.com/Aitherium/awsh)**
>
> `Aitherium/awsh-tui` has been unified into the single 100% MIT repository **[`github.com/Aitherium/awsh`](https://github.com/Aitherium/awsh)** starting with **v4.5.0**.
> All future development, issues, PRs, PyPI (`awsh-tui`), npm (`@aitherium/awsh`), and GitHub Releases happen in [`Aitherium/awsh`](https://github.com/Aitherium/awsh).
> This repository remains archived read-only so historical `v4.2`–`v4.4` release wheel URLs continue working uninterrupted.

# awsh — Unified AitherOS AI Agent Shell & 3-Pane OpenTUI

**`awsh`** (`aither`) is the unified, 100% MIT-licensed AitherOS interactive agent shell, 3-pane OpenTUI cockpit, local LLM auto-discovery engine, and multi-channel gateway — shipped from a single canonical repository (`Aitherium/awsh`) across PyPI, npm, and one-line installers.

<p align="center">
  <a href="https://pypi.org/project/awsh-tui/"><img src="https://img.shields.io/pypi/v/awsh-tui?style=for-the-badge&color=00E5FF&label=PyPI" alt="PyPI"></a>
  <a href="https://www.npmjs.com/package/@aitherium/awsh"><img src="https://img.shields.io/npm/v/@aitherium/awsh?style=for-the-badge&color=00B8D4&label=npm" alt="npm"></a>
  <a href="https://github.com/Aitherium/awsh/releases"><img src="https://img.shields.io/github/v/release/Aitherium/awsh?style=for-the-badge&color=00B8D4" alt="Release"></a>
  <a href="https://github.com/Aitherium/awsh/blob/main/LICENSE"><img src="https://img.shields.io/badge/License-MIT-green?style=for-the-badge" alt="License: MIT"></a>
  <a href="https://aitherium.io/docs/awsh"><img src="https://img.shields.io/badge/Docs-aitherium.io%2Fdocs%2Fawsh-111827?style=for-the-badge" alt="Documentation"></a>
</p>

## One Unified MIT Repo, Every Install Surface

| Channel | Package / URL | License | What It Ships |
|---|---|---|---|
| **One-line installer** | `curl -fsSL https://a30.sh/awsh \| sh` / `irm https://a30.run/awsh \| iex` | MIT | Installs `uv` + `awsh-tui` with bundled OpenTUI & PATH setup |
| **PyPI (`uv` / `pip`)** | [`awsh-tui`](https://pypi.org/project/awsh-tui/) | MIT | Full Python runtime, bundled OpenTUI, `aither` / `awsh` / `aither-tui` / `aither-acp` |
| **npm** | [`@aitherium/awsh`](https://www.npmjs.com/package/@aitherium/awsh) (`packages/awsh-npm/`) | MIT | Zero-dependency Node launcher that auto-installs and runs `awsh-tui` |

*(Legacy v3 BUSL-1.1 TypeScript AitherShell history is preserved on branch [`archive/v3-aithershell`](https://github.com/Aitherium/awsh/tree/archive/v3-aithershell); historical `awsh-tui` v4.2–v4.4 releases remain archived read-only at [`Aitherium/awsh-tui`](https://github.com/Aitherium/awsh-tui).)*

---

## Quick Install

### Recommended — One-Line Installer (`aither` / `awsh`)

**macOS / Linux / WSL2 / Pixel Terminal:**

```bash
curl -fsSL https://a30.sh/awsh | sh && aither
```

**Windows (native PowerShell):**

```powershell
irm https://a30.run/awsh | iex
```

### Direct Python / `uv` Install (TUI Engine Only)

```bash
uv tool install awsh-tui
aither
```

### npm Front-Door Launcher

```bash
npm i -g @aitherium/awsh
awsh         # launches awsh-tui (auto-bootstraps via uv if missing)
awsh --lite  # standalone Node/Bun cockpit with live terminal avatar
```

---

## Key Capabilities

- **3-Pane Single-Tab Cockpit**: Manage sessions, live traces, and conversations inside one terminal tab without juggling windows (`Ctrl+P` command palette, multi-session `/resume`, live `awdesk` sync).
- **Aitherium-First & Local-First Providers**: Connects directly to your local Aither Router (`127.0.0.1:8150`), `aitherzeal-35b` (`127.0.0.1:8126`), Aitherium Cloud, llama.cpp, vLLM, Ollama, or any OpenAI/Anthropic/Google endpoint — switch anytime with `/model`.
- **AitherOS Native Toolsets**: Ships first-party `aitheros` gateway/fusion/awsh tools, `mobile_device` bridge, `skills` (`agentskills.io` compatible), code execution, delegation, terminal, web, and memory tools.
- **Persistent Learning Loop & Memory**: FTS5 cross-session search, agent-curated memory, procedural skill creation, and multi-channel messaging gateway (Discord, Telegram, Slack, Matrix, Email).
- **Cross-Platform Native**: Runs natively on Linux, macOS, Windows (no WSL required), WSL2, and Android / Pixel Terminal.

---

## Connect Your Providers & AI Subscriptions (2-Minute Setup)

> **Full step-by-step walkthrough:** **[`docs/QUICKSTART.md`](docs/QUICKSTART.md)** · **[docs.aitherium.com/docs/awsh](https://docs.aitherium.com/docs/awsh)**

On a fresh machine, `/model` only lists providers that are already authenticated locally. Connect any combination of local GPUs and frontier subscriptions once per machine:

```bash
# Local GPU / Aither Router ($0 sovereign — auto-probes :8150, :8126, DGX Spark)
awsh model

# Google AI Ultra subscription (Gemini 4 Neon / Hydrogen / Carbon via Google OAuth)
awsh auth add google-ai-ultra

# OpenAI Codex (ChatGPT Plus / Pro OAuth)
awsh auth add openai-codex

# Anthropic (Claude OAuth or API key)
awsh auth add anthropic

# Aither Copilot Fusion ($0 local multi-tier: RTX 5090 + DGX Spark + Ignis verifier)
awsh model   # -> Aither Copilot Fusion (aither-fusion-sovereign / balanced / max)

# Discover & install additional plugins, Tool Packs, Agent Packs & Skill Packs
awsh plugins browse && awsh plugins install <name> --enable
adk pack search <query> && adk pack install <pack> && adk pack enable <pack>
adk skills search <query> && adk skills install <skill>

# Aitherium Account & Fleet Mesh (RFC 8628 device flow)
aither setup connect
```

Inside `awsh`, you can also type **`/login google`**, **`/login codex`**, **`/login claude`**, **`/login aitherium`**, **`/tutorial`**, or pick **`+ Connect / Sign in to a provider…`** directly from `/model`.

- **Developer Portal & Offline Man Page:** [`developer.aitherium.com/developers/awsh-tui-setup`](https://developer.aitherium.com/developers/awsh-tui-setup) · `awkno awsh`

---

## Everyday Commands

```bash
aither                          # Launch interactive 3-pane Aither TUI
aither setup connect            # Sign in to Aitherium / link local node & mesh
aither model                    # Choose or connect active provider & model
aither auth add google-ai-ultra # Sign in with Google AI Ultra subscription
aither auth status              # Check connected provider credentials
aither plugins list             # Inspect installed plugins (`google`, `aitheros`, …)
aither sessions list            # List resumable local & gateway sessions
aither gateway status           # Inspect local messaging & harness gateway
aither status --deep            # Run deep diagnostics across providers & tools
aither update                   # Upgrade awsh-tui to the latest release
```

Inside the TUI:

| Command | Action |
|---|---|
| `/tutorial` | Print the 5-step quickstart & provider setup cheatsheet |
| `/login [google\|codex\|claude\|aitherium]` | Sign in to a subscription or Aitherium account |
| `/model` | Switch connected provider/model (or select `+ Connect / Sign in…`) |
| `/cockpit` | Open the 3-pane multi-node Workstation Cockpit |
| `/resume` | List or resume one or multiple recent sessions (`/resume 2,3,4`) |
| `/tools`, `/mcp`, `/plugins` | Inspect and toggle active tools, MCP servers, and plugins |
| `/skills` | Search, inspect, and invoke installed skills |
| `/compress`, `/ctx` | Inspect context budget or compact conversation history |
| `/diff`, `/rollback` | Review workspace diffs or restore checkpoints |
| `/help` | Browse all slash commands (`Ctrl+P` opens fuzzy palette) |

---

## Documentation & Community

- **Quickstart & Provider Setup:** [docs/QUICKSTART.md](docs/QUICKSTART.md)
- **Web Docs:** [docs.aitherium.com/docs/awsh](https://docs.aitherium.com/docs/awsh)
- **Unified Releases & Binaries:** [github.com/Aitherium/awsh/releases](https://github.com/Aitherium/awsh/releases)
- **Forum:** [app.aitherium.com/forum](https://app.aitherium.com/forum)
- **Issues:** [github.com/Aitherium/awsh-tui/issues](https://github.com/Aitherium/awsh-tui/issues)

---

## License & Upstream Attribution

Licensed under the **MIT License** — see [LICENSE](LICENSE).

`awsh-tui` builds upon the MIT-licensed upstream [Hermes Agent](https://github.com/NousResearch/hermes-agent) codebase (`Copyright (c) 2025 Nous Research`), extended and maintained by **Aitherium** for AitherOS, `awsh`, and local-first sovereign agent workflows.
