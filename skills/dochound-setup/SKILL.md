---
name: dochound-setup
description: First-run dynamic discovery of local Orca repositories, default branches, git/gh availability, exclusions, and optional companion toolkit path for DocHound.
---

# DocHound Setup

Run this skill on the first session when `memory/dochound-config.md` does not exist yet, or whenever your owner asks to add/remove repositories or change audit preferences. Never hardcode private repository paths, GitHub organizations, branch names, timezones, or model versions.

## Step 1: Discover Repositories & Read-Only Tools

Resolve the Orca CLI binary cleanly across macOS, Linux (`orca-ide` or `orca`), and Windows (`orca.cmd`):

```sh
ORCA_BIN="${ORCA_CLI_COMMAND:-$(command -v orca-ide || command -v orca || echo orca)}"
"$ORCA_BIN" repo list --json
```

Also check read-only tool availability without modifying auth state or switching accounts:
- `git --version`
- `gh auth status` (optional — used read-only for PR status verification when a repository has a GitHub remote; if unavailable or signed out, DocHound still runs full local git & Markdown checks and discloses skipped GitHub PR probes)

For each discovered repository path (and any local repository path your owner provides), inspect read-only Git metadata:
```sh
GIT_OPTIONAL_LOCKS=0 GIT_NO_LAZY_FETCH=1 git -C "<repo_path>" rev-parse --show-toplevel
GIT_OPTIONAL_LOCKS=0 GIT_NO_LAZY_FETCH=1 git -C "<repo_path>" rev-parse --abbrev-ref HEAD
GIT_OPTIONAL_LOCKS=0 GIT_NO_LAZY_FETCH=1 git -C "<repo_path>" symbolic-ref --short refs/remotes/origin/HEAD 2>/dev/null || true
```

## Step 2: Confirm Scope & Preferences With Your Owner

Present the discovered repositories and ask your owner to confirm (using a `needs-you` item if running on a schedule, or a concise reply in interactive chat):

1. **Repositories to watch:** Confirm which discovered repositories (or additional local repo paths) DocHound should audit, plus the default/target branch for each (auto-detected from `origin/HEAD` or current branch when no remote exists).
2. **Excluded paths / append-only logs:** Any historical or generated docs to exclude from drift checks (for example `CHANGELOG.md`, `docs/history.md`, or vendor docs). Default: `CHANGELOG.md`.
3. **Coverage rotation:** Default is a `30`-day rotation window checking up to `10` least-recently-audited pages per repository per run alongside every doc changed since the last audited commit. Ask if they prefer different numbers.
4. **Companion Python toolkit (optional):** If the owner cloned `https://github.com/rolottr/orca-dochound-bot`, ask for the absolute path to its `tools/` directory (or leave as `none` to run standalone without cloning).

## Step 3: Save Configuration & Initialize Ledgers (`0600`)

Once confirmed, create `memory/` with owner-only permissions (`umask 077`) and save `memory/dochound-config.md`:

```markdown
# DocHound Config

Rotation window days: 30
Rotation batch size: 10
Toolkit path: none
Excluded paths: CHANGELOG.md

## Repositories
- <repo_alias> | <absolute_repo_path> | <default_branch_or_HEAD> | <remote_owner_repo_or_none>
```

If `memory/open-findings.md` does not exist yet, initialize it cleanly:

```markdown
# Open Findings Ledger

| ID | Repo | Location | Quote | Evidence SHA | First Seen | Last Checked | Tier | Status | Note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
```

If `memory/audit-coverage.md` does not exist yet, initialize it cleanly:

```markdown
# Audit Coverage Ledger

Baseline: {"open":[],"resolved":[],"clarification":[],"heads":{}}

| Repo | Path | Audited SHA | Last Audited |
| --- | --- | --- | --- |
```

Remind your owner that the packaged **Doc drift audit (Tue/Thu/Sun 10:00)** schedule arrives paused in Orca so they can review and enable it in **Settings → Automations** whenever ready. Then run the initial audit per `skills/docs-audit/SKILL.md`.
