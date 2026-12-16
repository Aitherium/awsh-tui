# `awsh-tui` Setup & Quickstart Tutorial

Get from zero to an interactive AitherOS terminal agent connected to your local GPUs **and/or** your existing AI subscriptions (**Google AI Ultra**, **Claude**, **OpenAI Codex / ChatGPT**) in under 2 minutes.

---

## Mental Model (Read This First — 15 Seconds)

Three commands cover 95% of setup and switching:

| Command | Where to run it | What it does |
|---|---|---|
| `awsh model` or `/login <provider>` | Shell or inside TUI | **Connect a new provider** (browser OAuth sign-in, API key, or local GPU / Aither Router). |
| `/model` | Inside TUI | **Switch between already-connected providers & models** (plus a `+ Connect / Sign in…` row if you want to add another). |
| `/tutorial` | Inside TUI | Prints this quickstart cheatsheet inside your active session anytime. |

> **Why did `/model` only show `Custom endpoint` on a fresh machine?**
> `/model` only lists providers that already have credentials on *this* machine. Run `/login google` (or `awsh auth add google-ai-ultra`, `awsh model`, etc.) once per machine — after you sign in, that provider appears in `/model` immediately.

---

## Step 1 — Install `awsh` / `awsh-tui`

**Linux / macOS / WSL2 / awnix / Android (Pixel Terminal):**
```bash
curl -fsSL https://a30.sh/awsh | sh
```

**Windows (native PowerShell — no WSL required):**
```powershell
irm https://a30.run/awsh | iex
```

**Python / `uv` only (TUI engine):**
```bash
uv tool install awsh-tui
```

Launch the TUI:
```bash
aither   # or: awsh
```

---

## Step 2 — Connect Your Models & Subscriptions

You can mix and match **local $0 GPUs** and **cloud subscriptions** on the same machine, then hot-switch between them mid-conversation with `/model`.

### Option A — Google AI Ultra Subscription (Gemini 4 Neon / Hydrogen / Carbon)

Uses direct Google Account OAuth 2.0 + PKCE + ES256 DPoP (your personal Google AI Ultra subscription — no API billing required).

**From your shell:**
```bash
awsh auth add google-ai-ultra
```
**Or directly inside `awsh` TUI:**
```text
/login google
```

1. Your default browser opens Google Sign-In.
2. Approve access — `awsh` catches the callback on `http://127.0.0.1:<port>/oauth2callback` automatically.
3. Verify it worked:
   ```bash
   awsh auth status google-ai-ultra
   ```
4. Switch to Gemini inside `awsh`:
   ```text
   /model
   ```
   Select **Google AI Ultra plan** → `gemini-4-neon` (or run `/model gemini-4-neon --global` to make it your default).

> **Multi-device note (Windows + Linux/awnix laptop):**
> Google AI Ultra binds each refresh token to a per-device ES256 DPoP keypair in the local OS keystore. Signing in on Windows does *not* automatically copy the token to a Linux/awnix laptop — simply run `awsh auth add google-ai-ultra` once on each machine.
>
> **If `google-ai-ultra` says "unknown provider" on an older install:**
> ```bash
> awsh plugins install google --enable --yes-deps
> awsh auth add google-ai-ultra
> ```

---

### Option B — Local GPU / Aither Router / AitherMesh ($0 Sovereign Inference)

If you have a local RTX GPU (`:8126` / `:10000`), Aither Router (`:8150`), or a DGX Spark / fleet node over AitherMesh:

```bash
awsh model
```
Pick **1. Aither Router / Local GPU ($0 — auto-detected :8150 / :8126 / Spark)**.

`awsh` probes your local GPU, Aither Router, and AitherMesh peers automatically and wires up `aitherzeal-35b` / `aitherapex-284b` with zero cloud egress.

---

### Option C — OpenAI Codex (ChatGPT Plus / Pro) & Anthropic (Claude)

**OpenAI Codex (ChatGPT OAuth):**
```bash
awsh auth add openai-codex
# or inside TUI: /login codex
```

**Anthropic (Claude OAuth or API Key):**
```bash
awsh auth add anthropic
# or inside TUI: /login claude
```

**Google Gemini API Key (pay-as-you-go via AI Studio):**
```bash
awsh auth add gemini
```

**OpenRouter / DeepSeek / Any Custom OpenAI-Compatible Endpoint:**
```bash
awsh model
# Pick: OpenRouter / DeepSeek / Custom Endpoint
```

---

### Option D — Aitherium Account (Fleet Mesh & Cloud Credits)

Link this machine to your Aitherium account via RFC 8628 device flow (no copy-pasted tokens):
```bash
aither setup connect
# or inside TUI: /login aitherium
```

### Option E — Aither Copilot Fusion (Multi-Tier $0 Local + Escalation)

**Aither Copilot Fusion** orchestrates multi-tier coding, refactoring, and Ignis verification across your local GPUs (`aitherzeal-35b` on RTX 5090/5070 + DGX Spark Architect) at **$0.00 cloud spend**, with optional balanced/max escalation presets:

```bash
awsh model
# Pick: Aither Copilot Fusion (Sovereign $0)  or  Aither Router / Local GPU
# Models: aither-fusion-sovereign | aither-fusion-balanced | aither-fusion-max
```

- **Endpoint:** `https://fusion.a30.services/v1` (or your local Aither Router at `https://127.0.0.1:8150/v1`)
- **Inside `awsh` TUI:** the bundled `aitheros` plugin exposes `aither_fusion` automatically alongside `aither_ask` and `aither_awsh`.

---

## Step 3 — Everyday TUI Workflow

Once inside `aither` / `awsh`:

### Switching Models & Reasoning Effort
```text
/model                           # Interactive provider -> model -> reasoning picker
/model gemini-4-neon             # Switch for this session only
/model gemini-4-neon --global    # Switch and save as default in config.yaml
/model aitherzeal-35b --once     # Use local GPU for the next turn only
/model --refresh                 # Re-fetch live model lists from all providers
```

### Multi-Session 3-Pane Cockpit
```text
/cockpit                         # Open 3-pane Workstation Cockpit (local + mesh nodes)
/resume                          # Browse and resume previous sessions
/resume 1,2                      # Resume multiple sessions side-by-side
/branch                          # Fork the current conversation into a new branch
Ctrl+P                           # Open fuzzy command palette
```

### Code Safety, Context & Skills
```text
/diff                            # Review workspace file diffs
/rollback                        # Restore a prior checkpoint
/ctx                             # Inspect context token usage
/compress                        # Compact long conversation history
/tools                           # Enable/disable active toolsets
/skills                          # Browse and invoke installed skills
/mcp                             # Configure MCP servers
/posture                         # Live GPU VRAM, active models & lease status
```

---

## Step 4 — Discovering & Acquiring Plugins + Agent / Skill / Tool Packs

### A. `awsh-tui` Plugins (Model Providers, Connectors & Extensions)

Model providers like `google` (`google-ai-ultra` + `gemini`), messaging adapters, memory backends, and tool extensions live under `~/.aither/tui/plugins/` (or `%LOCALAPPDATA%\aither\tui\plugins\` on Windows) and hot-reload into the running gateway:

```bash
awsh plugins browse                          # Browse the entire curated plugin catalog
awsh plugins search google                   # Search by keyword (providers, memory, platforms)
awsh plugins show google                     # Inspect version, tier & declared capabilities
awsh plugins install google --enable         # Install & hot-reload from the curated catalog
awsh plugins install owner/repo --enable     # Install any compatible GitHub plugin repo
awsh plugins capabilities                    # Audit declared vs granted permissions
awsh plugins doctor                          # Validate installed plugins against runtime contracts
awsh plugins pack                            # Export/apply declarative hermes-pack.yaml bundles
awsh plugins update                          # Update installed plugins
```

### B. Agent Packs, Skill Packs & Tool Packs (`adk pack` & `adk skills`)

Extend `awsh`, Aither, and the routed MCP gateway with Ed25519-signed (`awseal`) **Tool Packs**, portable `agentskills.io` **Skill Packs**, and complete **Agent Packs** from `aitherium.com/marketplace`:

```bash
# Tool Packs & Agent Packs (e.g. opencopilot.dev Dev Env Pack, openaw, iris.dj-studio)
adk pack search <query>                      # Discover packs in the marketplace & local catalog
adk pack install <pack-name>                 # Download & verify awseal Ed25519 signature
adk pack enable <pack-name>                  # Register tools into awsh + MCP gateway
adk pack list                                # List installed packs & status
adk pack new my-pack                         # Author your own pack (new -> validate -> build -> publish)

# Skill Packs (agentskills.io SKILL.md — auto-loaded by /skills in awsh)
adk skills search <query>                    # Search 100+ public operational skills
adk skills install <skill-name>              # Install into ~/.aither/skills
adk skills list                              # List active skills visible inside awsh
```

---

## Step 5 — Troubleshooting Cheatsheet

| Symptom | Fix |
|---|---|
| `/model` only shows `Custom endpoint` | No other provider is authenticated on this machine yet. Run `/login google` (or `awsh auth add <provider>` / `awsh model`). |
| `awsh auth status google-ai-ultra` says unknown provider | Install the `google` plugin: `awsh plugins install google --enable --yes-deps` (or `awsh plugins install https://github.com/NousResearch/hermes-official-plugins#google --enable --yes-deps`). |
| Browser didn't open during OAuth (SSH / headless) | `awsh auth add google-ai-ultra --no-browser` prints the exact URL and SSH port-forward command (`ssh -N -L <port>:127.0.0.1:<port> ...`). |
| Token expired / auth error | `awsh auth refresh <provider>` or re-run `awsh auth add <provider> --force-consent`. |
| Disconnect & revoke a Google account | `awsh auth disconnect google-ai-ultra` |
| Full health check | `awsh status --deep` and `awsh doctor` |

---

## Full Documentation

- **Web Docs:** [docs.aitherium.com/docs/awsh](https://docs.aitherium.com/docs/awsh)
- **Unified Releases:** [github.com/Aitherium/awsh/releases](https://github.com/Aitherium/awsh/releases)
- **Issues:** [github.com/Aitherium/awsh-tui/issues](https://github.com/Aitherium/awsh-tui/issues)
