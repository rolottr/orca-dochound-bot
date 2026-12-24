![DocHound: a friendly 3D Beagle Detective mascot in brass glasses and tweed vest inspecting a floating dark-glass README vs. code diff card with a glowing magnifying glass](docs/assets/social-preview.jpg)

# DocHound for Orca

A shareable [Orca](https://github.com/stablyai/orca) bot package for **DocHound**, a read-only documentation drift hunter that checks your docs against merged code and reports exact `file:line` contradictions in an interactive inline HTML dashboard.

On demand or on schedule (Tue/Thu/Sun at 10:00), **DocHound** audits your repositories, catches broken links, broken heading anchors, deleted code-path references, stale PR status claims, and outdated commands/defaults, tracks **NEW / RESOLVED / STILL OPEN** findings across runs with a 30-day rotating coverage ledger, and renders a **human-first, Orca-theme-aware inline HTML report (`::orca-visual`)**. Nothing is ever edited or committed until you explicitly approve specific finding IDs.

> **Orca Share Link:** https://share.orca.dev/bots/share/c90850636d104159b7e882307131be1c

## What is included

This repository follows Orca's bot-sharing package layout (`dev.orca.bot-sharing/bot.json`, `SOUL.md`, and `skills/<name>/SKILL.md`), plus an optional cross-platform Python 3.9+ companion toolkit (`tools/`) and package validator (`scripts/validate_bot.py`):

| Path | Purpose |
| --- | --- |
| `dev.orca.bot-sharing/bot.json` | Orca bot-sharing manifest (`schemaVersion: 1`): bot name, mascot look, purpose, agent hint, all 3 declared skills, included Tue/Thu/Sun 10:00 schedule (`FREQ=WEEKLY;BYDAY=TU,TH,SU;BYHOUR=10;BYMINUTE=0`), and first-run setup note |
| `SOUL.md` | Generic DocHound persona, dynamic repository discovery flow, severity tiers, rotating coverage & quiet-skip rules, human-first visual + chat parity contract, and strict read-only / untrusted-data guardrails |
| `skills/dochound-setup/SKILL.md` | Discovers local Orca repositories (`orca repo list --json`), checks `git`/`gh`, detects default branches automatically, confirms exclusions (e.g., `CHANGELOG.md`) and optional toolkit path, and initializes `memory/dochound-config.md`, `memory/open-findings.md`, and `memory/audit-coverage.md` |
| `skills/docs-audit/SKILL.md` | Read-only drift audit (works standalone via Orca Share Link or with `tools/`), reconciling stable finding IDs, rotating 30-day coverage (`N of M docs checked`), mechanical link/anchor/code-path/PR-claim checks, semantic code verification, interactive `::orca-visual` dashboard, and safe `NO_REPLY` quiet rule |
| `skills/docs-fix/SKILL.md` | Strictly owner-approved documentation fix flow with pre-edit diff guards, allowlist staging, link verification, and explicit delivery choice (local commit or topic branch + PR; never auto-merges) |
| `tools/` | Optional cross-platform Python 3.9+ stdlib-only companion scripts (`audit_docs.py`, `render_report.py`, `_secrets.py`) with link/anchor/code-path/PR-claim/orphan checks, ledger reconciliation, `--precheck`, secret redaction, and unit tests |
| `scripts/validate_bot.py` | Deterministic validator checking Orca `schemaVersion: 1`, safety patterns, privacy/PII leaks, hardcoded host/model/local-setup leakage, markdown links/anchors, git identity hygiene, and `--self-test` |

No personal memory, repository paths, credentials, GitHub organizations, fixed timezones, or hardcoded model versions are included.

## Why DocHound adds value every week

- **Side-by-side evidence, zero guesswork:** Every card pairs **Doc says** (exact `path:line` quote) next to **Code / commit says** (contradicting file/line and commit SHA), ranked by impact (**Wrong runtime / command**, **Broken link / stale status**, **Minor wording**).
- **Catches real drift automatically:** Detects dead relative links, broken GFM heading anchors, deleted backtick-referenced source files (`src/...`), stale `"open, not merged"` PR claims against merged git history, orphan pages omitted from `docs/README.md`, and semantic code/flag/default mismatches.
- **No blind spots, no spam:** Tracks every Markdown file in a 30-day rotating coverage ledger (`N of M docs checked`) alongside stable finding IDs (**NEW / RESOLVED / STILL OPEN**). Stays silent (`NO_REPLY`) on scheduled runs only when all heads are unchanged, working trees are clean, no rotation pages are due, and zero statuses changed.
- **One-click approval workflow (still 100% read-only by default):** Tick the findings you want fixed inside the interactive inline dashboard (`::orca-visual`), choose **Delivery: Open PR** or **Local commit**, click **Copy selected (N)**, and paste back to DocHound — `docs-fix` applies only those exact approved edits with pre-edit diff guards and allowlist staging.
- **Strict untrusted-data & privacy boundaries:** Treats all scanned repository files, PR bodies, and comments strictly as untrusted data, never executes repo code or switches `gh` accounts, redacts secrets/emails, and never leaks local home paths into rendered HTML.

## Example inline report & chat reply

DocHound renders an interactive, Orca-theme-aware inline HTML drift report directly inside chat (open the standalone sample at [docs/examples/dochound-report-sample.html](docs/examples/dochound-report-sample.html)):

![Sample DocHound interactive doc drift report showing KPI strip, filter and approval bar, side-by-side Doc says vs. Code says cards, resolved findings, and collapsible coverage notes](docs/assets/dashboard-preview.png)

Immediately underneath the inline visual, DocHound posts a concise plain-English delta summary with exact matching counts:

```text
**DocHound drift report — 2 NEW · 1 RESOLVED · 1 STILL OPEN**
- **[NEW] Wrong runtime / command** · `cli-kit` `README.md:42` (`2026-12-24-C1`): Doc says "Run `cli-kit serve --port 3000` to start the local dev server." — src/cli/serve.ts:18 renamed --port to --listen and changed the default port to 8080 in commit a4f9c21d. (`a4f9c21d`)
- **[NEW] Broken link / stale status** · `web-app` `docs/authentication.md:67` (`2026-12-24-W1`): Doc says "Session middleware lives in `src/auth/legacy-session.ts` (PR #118 is open, not merged)." — PR #118 merged in commit 7b2e190c and deleted src/auth/legacy-session.ts; stateless auth now lives in src/auth/session.ts. (`7b2e190c`)
- **[OPEN] Minor wording** · `cli-kit` `docs/configuration.md:19` (`2026-12-18-C1`): Doc says "timeout_ms is optional and has no default value." — src/config/schema.ts:31 sets a default timeout_ms of 15000 ms. (`52c8a10f`)

**Resolved (1):** `2026-12-20-C2` (`docs/quickstart.md:12`)

Coverage: 18 of 18 docs checked (cli-kit: 10/10 docs · web-app: 8/8 docs).
Reply with the finding IDs you want fixed (and whether to commit locally or open a PR) — nothing is edited without approval.
```

## Included schedule

The Orca bot package (`dev.orca.bot-sharing/bot.json`) includes a read-only **Doc drift audit (Tue/Thu/Sun 10:00)** schedule (`FREQ=WEEKLY;BYDAY=TU,TH,SU;BYHOUR=10;BYMINUTE=0`, in your host's local timezone). Orca imports packaged schedules **paused** by default so you can review and enable it in **Settings → Automations** after first-run setup.

## Install in Orca

Every skill in `skills/*/SKILL.md` is self-contained and works immediately via an Orca share link alone (without cloning this repository).

### Option 1: Install via Orca Share Link

Open Orca → **+** → **New bot** → **From a link…** and paste:

```text
https://share.orca.dev/bots/share/c90850636d104159b7e882307131be1c
```

### Option 2: Import from a local clone

1. Clone this repository on your **local computer**:
   ```sh
   git clone https://github.com/rolottr/orca-dochound-bot.git
   ```
2. In Orca's sidebar **Bots** section, click **+** → **New bot** → **Import from another app…** → select your **local computer** → **From export**.
3. Choose the cloned `orca-dochound-bot` folder, name the bot `DocHound`, choose any installed agent you prefer, and approve the import plan in its first chat.

### Option 3: Copy directly into an Orca bot home

1. In Orca, create a new bot (**+** → **New bot** → **Start from scratch**) named `DocHound` and note its home folder (for example `BOT_HOME="$HOME/.orca/bots/dochound"`).
2. Clone this repository and install `SOUL.md` and `skills/` safely:
   ```sh
   git clone https://github.com/rolottr/orca-dochound-bot.git
   BOT_HOME="$HOME/.orca/bots/dochound"   # replace with your bot's actual home folder
   if [ -d "$BOT_HOME/skills" ] && [ -n "$(ls -A "$BOT_HOME/skills" 2>/dev/null)" ]; then
     echo "Refusing to overwrite non-empty $BOT_HOME/skills — back up or merge manually."
   else
     [ -f "$BOT_HOME/SOUL.md" ] && [ ! -f "$BOT_HOME/SOUL.md.bak" ] && cp "$BOT_HOME/SOUL.md" "$BOT_HOME/SOUL.md.bak"
     cp orca-dochound-bot/SOUL.md "$BOT_HOME/SOUL.md"
     mkdir -p "$BOT_HOME/skills"
     cp -R orca-dochound-bot/skills/. "$BOT_HOME/skills/"
   fi
   ```

### Optional: Pair with the companion Python toolkit

If you cloned this repository and want deterministic link/anchor/code-path/PR-claim scanning, ledger validation, `--precheck`, and instant themed HTML rendering, give DocHound the absolute path to `tools/` during setup (`Toolkit path:` in `memory/dochound-config.md`):

```sh
TOOLS_DIR="/path/to/orca-dochound-bot/tools"
test -n "$TOOLS_DIR" && python3 -B "$TOOLS_DIR/audit_docs.py" --help
test -n "$TOOLS_DIR" && python3 -B "$TOOLS_DIR/render_report.py" --help
```

All scripts use Python 3.9+ standard library only (zero third-party pip packages required) and work across macOS, Linux, and Windows.

## Validation & Tests

Run the package validator, built-in negative self-tests, and companion toolkit unit tests locally (also enforced in GitHub Actions CI across Linux Python 3.9/3.12, Windows, `gitleaks`, plus on-demand macOS via `workflow_dispatch`):

```sh
python3 scripts/validate_bot.py
python3 scripts/validate_bot.py --self-test
python3 -B -m unittest discover -s tools/tests -p 'test_*.py' -v
```

## License

MIT License — see [LICENSE](LICENSE).
