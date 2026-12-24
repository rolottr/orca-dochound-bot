#!/usr/bin/env python3
"""Unit tests for DocHound's cross-platform doc-drift scanner, ledger reconciler, renderer, and secret redaction."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

TOOLS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, TOOLS_DIR)

import _secrets
import audit_docs
import render_report


def _init_git_repo(path: Path, files: dict, message="Initial commit"):
    path.mkdir(parents=True, exist_ok=True)
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME="Test",
        GIT_AUTHOR_EMAIL="test@example.org",
        GIT_COMMITTER_NAME="Test",
        GIT_COMMITTER_EMAIL="test@example.org",
    )
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=path, check=True, env=env)
    for rel, content in files.items():
        fp = path / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=path, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", message], cwd=path, check=True, env=env)
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=path, text=True).strip()
    return sha, env


class TestDocHoundAuditAndRender(unittest.TestCase):
    def test_mechanical_checks_dot_dirs_malformed_links_monorepo_badges_and_comments(self):
        """Blockers 1 & 2, SF6, SF7, SF9, Nits: .github/*.md, malformed links, deleted pages, monorepo paths, badges, comments, merge commits."""
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "cli-kit"
            long_name = "x" * 280 + ".md"
            sha, env = _init_git_repo(
                repo,
                {
                    ".github/PULL_REQUEST_TEMPLATE.md": "# PR Template\n\nSee [README](../README.md).\n",
                    "src/cli/serve.ts": "export const DEFAULT_PORT = 8080;\n",
                    "packages/alpha/src/index.ts": "export const ok = true;\n",
                    "packages/alpha/README.md": (
                        "# Alpha\n\n"
                        "Valid pkg file: `src/index.ts`.\n"
                        "Missing pkg file: `src/removed.ts`.\n"
                    ),
                    "CHANGELOG.md": "[broken-ignored](does-not-exist.md)\n",
                    "README.md": (
                        "# CLI Kit\n\n"
                        "See [Setup](docs/setup.md#install-guide) and [Parens](docs/a(b).md).\n"
                        "Broken link: [Missing](docs/nope.md)\n"
                        "Broken anchor: [Bad Anchor](docs/setup.md#no-such-section)\n"
                        "Malformed IPv6: [bad](http://[::1)\n"
                        "Null byte link: [null](a%00b.md)\n"
                        f"Overlong filename: [long]({long_name})\n"
                        "Nested badge: [![badge](docs/setup.md)](docs/missing-badge-target.md)\n"
                        "    - Indented list link: [MissingList](docs/missing-list.md)\n"
                        "Use `<!--` to open a comment.\n"
                        "<!--\n```\nunclosed fence inside comment\n-->\n"
                        "After comment link: [AfterComment](docs/after-comment-missing.md)\n"
                        "[^1]: See this footnote.\n"
                        "<!-- [commented-out](docs/not-real.md) -->\n"
                        "Valid code ref: `src/cli/serve.ts:1`.\n"
                        "Stale code ref: `src/cli/deleted-runner.ts`.\n"
                        "Registration is still open.\n"
                        "PR #42 is open, not merged yet.\n"
                        "  ```\n"
                        "  [ignored-in-indented-fence](missing-in-fence.md)\n"
                        "  `src/ignored-in-fence.ts`\n"
                        "  ```\n"
                    ),
                    "docs/README.md": "# Docs\n\n- [Setup](setup.md)\n- [Parens](a(b).md)\n",
                    "docs/setup.md": "# Install Guide\n\nRun it.\n",
                    "docs/a(b).md": "# Balanced Parens\n\nWorks.\n",
                    "docs/orphan.md": "# Orphan Page\n\nNot listed in docs/README.md.\n",
                    "docs/deleted-from-disk.md": "# Will be deleted locally\n",
                },
                message="Merge pull request #42 from example-org/serve-refactor",
            )
            # Delete a tracked page from working tree (Blocker 2)
            (repo / "docs" / "deleted-from-disk.md").unlink()

            mem = Path(td) / "memory"
            mem.mkdir()
            fake_home = "/" + "Users" + "/alice/secret-dir"
            (mem / "open-findings.md").write_text(
                "# Open Findings Ledger\n\n"
                "| ID | Repo | Location | Quote | Evidence SHA | First Seen | Last Checked | Tier | Status | Note |\n"
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
                f"| 2026-12-24-R1 | cli-kit | README.md:12 | Uses deleted-runner.ts in {fake_home} | {sha[:8]} | 2026-12-24 | 2026-12-24 | Wrong runtime / command | open | Deleted in {sha[:8]}; replaced by src/cli/serve.ts |\n"
                f"| 2026-12-20-R0 | cli-kit | docs/setup.md:1 | Old node 16 req | {sha[:8]} | 2026-12-20 | 2026-12-24 | Minor wording | resolved | Updated to Node >=20 in {sha[:8]} |\n"
                f"| 2026-12-10-OLD | retired-repo | README.md:1 | Old repo row | {sha[:8]} | 2026-12-10 | 2026-12-10 | Minor wording | open | Out of scope repo must not break audit |\n",
                encoding="utf-8",
            )
            (mem / "audit-coverage.md").write_text(
                "# Audit Coverage Ledger\n\n"
                'Baseline: {"open":["2026-12-20-R0","2026-12-10-OLD"],"resolved":[],"clarification":[],"heads":{}}\n\n'
                "| Repo | Path | Audited SHA | Last Audited |\n"
                "| --- | --- | --- | --- |\n",
                encoding="utf-8",
            )

            # Audit both cli-kit AND a nonexistent repo path (Blocker 2 + Blocker 3 + Blocker 5)
            missing_repo = Path(td) / "missing-repo"
            res = audit_docs.run_audit(
                [
                    {"alias": "cli-kit", "path": str(repo), "default_branch": "main", "remote_repo": ""},
                    {"alias": "missing-one", "path": str(missing_repo), "default_branch": "main", "remote_repo": ""},
                ],
                mem,
                excluded=["CHANGELOG.md"],
            )
            self.assertFalse(res["quiet"])
            self.assertEqual(len(res["incomplete"]), 1)
            self.assertEqual(res["incomplete"][0]["reason"], "repository path not found")
            self.assertNotIn(td, json.dumps(res["incomplete"]))

            # Active delta excludes retired-repo cleanly (Blocker 5)
            self.assertEqual(res["ledger"]["counts"]["NEW"], 1)
            self.assertEqual(res["ledger"]["counts"]["RESOLVED"], 1)
            self.assertEqual(res["ledger"]["counts"]["STILL OPEN"], 0)

            repo_res = res["repos"]["cli-kit"]
            # .github/PULL_REQUEST_TEMPLATE.md preserved (Blocker 1)
            self.assertIn(".github/PULL_REQUEST_TEMPLATE.md", repo_res["rotation"]["pages"])
            # First run puts unseen pages in batch (capped), NOT unbounded changed (SF5)
            self.assertEqual(repo_res["rotation"]["changed"], [])
            self.assertGreater(repo_res["rotation"]["due"], 0)
            self.assertLessEqual(len(repo_res["rotation"]["batch"]), 10)

            mech = repo_res["audit"]["findings"]
            kinds = {(f["kind"], f["file"], f.get("target") or f.get("page") or "") for f in mech}

            self.assertIn(("missing", "README.md", "docs/nope.md"), kinds)
            self.assertIn(("anchor", "README.md", "docs/setup.md#no-such-section"), kinds)
            self.assertIn(("malformed_link", "README.md", "http://[::1"), kinds)
            self.assertIn(("malformed_link", "README.md", "a%00b.md"), kinds)
            self.assertIn(("missing", "README.md", "docs/missing-badge-target.md"), kinds)
            self.assertIn(("missing", "README.md", "docs/missing-list.md"), kinds)
            self.assertIn(("missing", "README.md", "docs/after-comment-missing.md"), kinds)
            # Footnote [^1]: See this. must NOT be treated as a link to "See" (Nit 5)
            self.assertFalse(any(f.get("target") == "See" for f in mech))
            self.assertIn(("missing_page", "docs/deleted-from-disk.md", ""), kinds)
            self.assertIn(("missing_path_ref", "README.md", "src/cli/deleted-runner.ts"), kinds)
            self.assertIn(("missing_path_ref", "packages/alpha/README.md", "src/removed.ts"), kinds)
            self.assertIn(("orphan_review", "docs/README.md", "docs/orphan.md"), kinds)
            # Merge commit #42 recognized (SF9), while "Registration is still open." NOT flagged (Nit)
            pr_hits = [f for f in mech if f["kind"] == "pr_claim"]
            self.assertEqual(len(pr_hits), 1)
            self.assertEqual(pr_hits[0]["states"].get("42"), "MERGED")
            # Valid monorepo ref, balanced parens, HTML comments, indented fences, and CHANGELOG NOT flagged
            self.assertFalse(any("index.ts" in str(f) for f in mech))
            self.assertFalse(any("a(b).md" in str(f) for f in mech))
            self.assertFalse(any("not-real.md" in str(f) for f in mech))
            self.assertFalse(any("missing-in-fence.md" in str(f) for f in mech))
            self.assertFalse(any(f["file"] == "CHANGELOG.md" for f in mech))

            # Blocker 4: update audit-coverage.md AFTER audit_docs.py, then run render_report.py --memory
            audit_json = Path(td) / "audit.json"
            out_html = Path(td) / "report.html"
            audit_json.write_text(json.dumps(res), encoding="utf-8")
            (mem / "audit-coverage.md").write_text(
                "# Audit Coverage Ledger\n\n"
                'Baseline: {"open":["2026-12-20-R0","2026-12-10-OLD"],"resolved":[],"clarification":[],"heads":{}}\n\n'
                "| Repo | Path | Audited SHA | Last Audited |\n"
                "| --- | --- | --- | --- |\n"
                f"| cli-kit | README.md | {sha} | 2026-12-24 |\n"
                f"| cli-kit | docs/setup.md | {sha} | 2026-12-24 |\n",
                encoding="utf-8",
            )
            rc = render_report.main(["--audit", str(audit_json), "--memory", str(mem), "--out", str(out_html), "--timezone", "UTC"])
            self.assertEqual(rc, 0)
            html_out = out_html.read_text(encoding="utf-8")
            # Recomputed checked_md = 2 (NOT 0!)
            self.assertIn(">2/", html_out)
            self.assertIn("2026-12-24-R1", html_out)
            self.assertIn("2026-12-20-R0", html_out)
            self.assertIn("Delivery: Local commit", html_out)
            self.assertIn("[hidden]{display:none!important}", html_out)
            self.assertNotIn(fake_home, html_out)
            self.assertNotIn(str(repo), html_out)

    def test_precheck_unreachable_sha_advance_baseline_and_repo_alias_named_repo(self):
        """SF3, SF4, Nit 3: unreachable audited SHA never yields false quiet; --advance-baseline updates Baseline; alias literally 'repo' works."""
        with tempfile.TemporaryDirectory() as td:
            r1 = Path(td) / "repo"
            sha1, _ = _init_git_repo(r1, {"README.md": "# Repo\n"})
            specs = [{"alias": "repo", "path": str(r1), "default_branch": "main", "remote_repo": ""}]
            today = time.strftime("%Y-%m-%d")
            mem = Path(td) / "memory"
            mem.mkdir()
            (mem / "open-findings.md").write_text(
                "# Open Findings Ledger\n\n"
                "| ID | Repo | Location | Quote | Evidence SHA | First Seen | Last Checked | Tier | Status | Note |\n"
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n",
                encoding="utf-8",
            )
            baseline = json.dumps({"open": [], "resolved": [], "clarification": [], "heads": {"repo": sha1}}, separators=(",", ":"))
            # Unreachable/unknown SHA in audit-coverage.md must NOT return quiet=True (SF3)
            (mem / "audit-coverage.md").write_text(
                "# Audit Coverage Ledger\n\n"
                f"Baseline: {baseline}\n\n"
                "| Repo | Path | Audited SHA | Last Audited |\n"
                "| --- | --- | --- | --- |\n"
                f"| repo | README.md | {'deadbeef' * 5} | {today} |\n",
                encoding="utf-8",
            )
            res_unreach = audit_docs.run_audit(specs, mem, precheck=True)
            self.assertFalse(res_unreach["quiet"])
            self.assertIn("README.md", res_unreach["repos"]["repo"]["rotation"]["changed"])

            # Valid SHA + repo alias literally 'repo' (Nit 3) -> quiet=True
            (mem / "audit-coverage.md").write_text(
                "# Audit Coverage Ledger\n\n"
                f"Baseline: {baseline}\n\n"
                "| Repo | Path | Audited SHA | Last Audited |\n"
                "| --- | --- | --- | --- |\n"
                f"| repo | README.md | {sha1} | {today} |\n",
                encoding="utf-8",
            )
            res_quiet = audit_docs.run_audit(specs, mem, precheck=True)
            self.assertTrue(res_quiet["quiet"])

            # --advance-baseline updates Baseline cleanly after new finding added (SF4)
            full_res = audit_docs.run_audit(specs, mem, precheck=False)
            aj = Path(td) / "audit.json"
            aj.write_text(json.dumps(full_res), encoding="utf-8")
            (mem / "open-findings.md").write_text(
                "# Open Findings Ledger\n\n"
                "| ID | Repo | Location | Quote | Evidence SHA | First Seen | Last Checked | Tier | Status | Note |\n"
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
                f"| 2026-12-24-F1 | repo | README.md:1 | Stale heading | {sha1[:8]} | 2026-12-24 | 2026-12-24 | Minor wording | open | Updated |\n",
                encoding="utf-8",
            )
            bl = audit_docs.advance_baseline(aj, mem)
            self.assertEqual(bl["open"], ["2026-12-24-F1"])
            self.assertEqual(bl["heads"]["repo"], sha1)

    def test_pr_states_per_repo_and_secret_redaction(self):
        """SF8 + Blocker 3 + Nit 5: per-repo PR states, home path redaction, and safe code refs preserved."""
        self.assertEqual(audit_docs._repo_pr_states({"a": {"42": "OPEN"}, "b": {"42": "MERGED"}}, "a"), {"42": "OPEN"})
        self.assertEqual(audit_docs._repo_pr_states({"a": {"42": "OPEN"}, "b": {"42": "MERGED"}}, "b"), {"42": "MERGED"})

        # Home paths redacted (macOS, Linux, /root, Windows single & doubled backslashes, Unicode, spaces) (R1)
        samples = [
            ("/" + "Users" + "/alice/Client Acme/repo", "Client Acme"),
            ("/" + "home" + "/müller/acme", "müller"),
            ("/" + "root" + "/secret/repo", "/root/"),
            ("C:\\" + "Users" + "\\Jane Doe\\acme", "Jane Doe"),
            ("C:\\\\" + "Users" + "\\\\carol\\\\acme", "carol"),
        ]
        for raw_p, leak in samples:
            red = _secrets.redact_text(f"Err at {raw_p}")
            self.assertIn("[redacted-path]", red, f"failed to redact {raw_p}")
            self.assertNotIn(leak, red, f"leaked {leak} in {red}")

        # Fixed probe error reason never leaks paths or confuses missing git with missing repo (R1 + Nit 2)
        git_missing = FileNotFoundError(2, "No such file or directory", "git")
        self.assertEqual(audit_docs._safe_probe_reason(git_missing), "git executable not found")
        timeout_err = subprocess.TimeoutExpired(["git", "-C", "/" + "Users" + "/alice/Client Acme/repo"], 25)
        self.assertEqual(audit_docs._safe_probe_reason(timeout_err), "git command timed out")

        # Safe repo-relative paths containing nested home/ or root/ segments and safe code refs must NOT be redacted (N1 + Nit 4)
        nested_home = "docs/" + "home" + "/setup.md:12"
        self.assertEqual(_secrets.redact_text(nested_home), nested_home)
        self.assertEqual(_secrets.redact_text("src/root/server.ts:4"), "src/root/server.ts:4")
        self.assertEqual(_secrets.redact_text("token: src/auth/x.ts"), "token: src/auth/x.ts")
        self.assertEqual(_secrets.redact_text("API_KEY=process.env.KEY"), "API_KEY=process.env.KEY")
        self.assertEqual(_secrets.redact_text("`API_KEY=process.env.KEY`"), "`API_KEY=process.env.KEY`")
        self.assertEqual(_secrets.redact_text("API_KEY=process.env.KEY;"), "API_KEY=process.env.KEY;")
        self.assertEqual(_secrets.redact_text("Design tokens: update colours"), "Design tokens: update colours")
        self.assertEqual(_secrets.redact_text("Raise max_tokens=4096"), "Raise max_tokens=4096")

    def test_failed_repo_keeps_open_findings_and_only_matches_hashed_alias(self):
        """R2 + Nit 3: render_report --memory keeps open findings for failed repos, and --only matches disambiguated aliases."""
        with tempfile.TemporaryDirectory() as td:
            r1 = Path(td) / "a" / "app"
            r2 = Path(td) / "b" / "app"
            sha1, _ = _init_git_repo(r1, {"README.md": "# App A\n"})
            sha2, _ = _init_git_repo(r2, {"README.md": "# App B\n"})
            specs = [
                {"alias": "app", "path": str(r1), "default_branch": "main", "remote_repo": ""},
                {"alias": "app", "path": str(r2), "default_branch": "main", "remote_repo": ""},
            ]
            hashed = audit_docs._unique_aliases(specs)
            mem = Path(td) / "memory"
            mem.mkdir()
            # --only with disambiguated hash alias selects only that repo (Nit 3)
            res_only = audit_docs.run_audit(specs, mem, only=[hashed[0]["alias"]])
            self.assertEqual(list(res_only["repos"].keys()), [hashed[0]["alias"]])

            # R2: repo `ok-repo` succeeds, `fail-repo` fails to probe, and `retired-repo` is out of scope
            (mem / "open-findings.md").write_text(
                "# Open Findings Ledger\n\n"
                "| ID | Repo | Location | Quote | Evidence SHA | First Seen | Last Checked | Tier | Status | Note |\n"
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
                f"| 2026-12-24-F2 | fail-repo | README.md:1 | Stale CLI | {sha1[:8]} | 2026-12-20 | 2026-12-24 | Wrong runtime / command | open | Still broken |\n"
                f"| 2026-12-01-OLD | retired-repo | README.md:1 | Retired | {sha1[:8]} | 2026-12-01 | 2026-12-01 | Minor wording | open | Out of scope |\n",
                encoding="utf-8",
            )
            (mem / "audit-coverage.md").write_text(
                "# Audit Coverage Ledger\n\n"
                'Baseline: {"open":["2026-12-24-F2","2026-12-01-OLD"],"resolved":[],"clarification":[],"heads":{}}\n\n'
                "| Repo | Path | Audited SHA | Last Audited |\n"
                "| --- | --- | --- | --- |\n",
                encoding="utf-8",
            )
            res_partial = audit_docs.run_audit(
                [
                    {"alias": "ok-repo", "path": str(r1), "default_branch": "main", "remote_repo": ""},
                    {"alias": "fail-repo", "path": str(Path(td) / "gone"), "default_branch": "main", "remote_repo": ""},
                ],
                mem,
            )
            aj = Path(td) / "partial.json"
            out_h = Path(td) / "partial.html"
            aj.write_text(json.dumps(res_partial), encoding="utf-8")
            rc = render_report.main(["--audit", str(aj), "--memory", str(mem), "--out", str(out_h), "--timezone", "UTC"])
            self.assertEqual(rc, 0)
            html_p = out_h.read_text(encoding="utf-8")
            self.assertIn("2026-12-24-F2", html_p)
            self.assertNotIn("2026-12-01-OLD", html_p)
            self.assertNotIn("All checked documentation matches", html_p)
        # Real secrets still redacted
        out = _secrets.redact_text("DB_" + "PASS" + 'WORD="' + "hunter2_unclosed")
        self.assertIn("[redacted-secret]", out)
        self.assertNotIn("hunter2", out)
        t0 = time.monotonic()
        _secrets.redact_text("a" * 20000)
        self.assertLess(time.monotonic() - t0, 0.25)


if __name__ == "__main__":
    unittest.main()
