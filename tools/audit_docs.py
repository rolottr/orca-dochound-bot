#!/usr/bin/env python3
"""Read-only, cross-platform documentation drift scanner and ledger reconciler for DocHound."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timezone
import hashlib
import html
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import unicodedata
from urllib.parse import unquote, urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _secrets import redact_text

TIERS = {
    "Wrong runtime / command",
    "Broken link / stale status",
    "Minor wording",
}
STATES = ("open", "resolved", "clarification")
IGNORE_DIRS = {
    ".git", ".local", ".venv", "venv", "node_modules", ".next", "dist", "build",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "target", "vendor",
}
DEFAULT_WINDOW = 30
DEFAULT_BATCH = 10
CODE_PATH_EXTS = (
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs", ".rb",
    ".java", ".kt", ".swift", ".c", ".cc", ".cpp", ".h", ".hpp", ".cs", ".php",
    ".sh", ".bash", ".zsh", ".ps1", ".yml", ".yaml", ".json", ".toml", ".ini",
    ".sql", ".css", ".scss", ".html", ".md", ".txt",
)
BACKTICK_RE = re.compile(r"`([^`\r\n]{3,160})`")
PR_CLAIM_RE = re.compile(
    r"\b(?:open,?\s+(?:and\s+)?not merged|PR\s*#?\d+\s+(?:is\s+)?still open|pull request\s*#?\d+\s+(?:is\s+)?still open|pending PR|no PR)\b",
    re.IGNORECASE,
)
PR_NUM_RE = re.compile(r"(?:#|/pull/)(\d+)")
PLACEHOLDER_RE = re.compile(r"[*?<>{}$\[\]()]|\.\.\.|^example[-_]|/example[-_]|/(?:foo|bar|baz|your[-_])", re.I)
LIST_ITEM_RE = re.compile(r"^\s+(?:[-*+]|\d+[.)])\s+")
HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")


def _strip_line_comments_outside_code(line, in_comment):
    """Strip HTML comments outside inline backtick code spans, returning (cleaned_line, new_in_comment)."""
    out = []
    i = 0
    n = len(line)
    in_code_ticks = 0
    while i < n:
        if in_comment:
            end = line.find("-->", i)
            if end == -1:
                return "".join(out), True
            i = end + 3
            in_comment = False
            continue
        if line[i] == "`":
            j = i
            while j < n and line[j] == "`":
                j += 1
            run_len = j - i
            if in_code_ticks == 0:
                in_code_ticks = run_len
            elif run_len == in_code_ticks:
                in_code_ticks = 0
            out.append(line[i:j])
            i = j
            continue
        if in_code_ticks == 0 and line.startswith("<!--", i):
            in_comment = True
            i += 4
            continue
        out.append(line[i])
        i += 1
    return "".join(out), in_comment


def visible(text):
    """Yield (line_no, line) outside fenced code blocks, HTML comments (even containing fences), and non-list indented code."""
    fence = ""
    in_comment = False
    for i, raw_line in enumerate(text.splitlines(), 1):
        if fence:
            m = re.match(r"^ {0,3}(`{3,}|~{3,})", raw_line)
            if m and m[1][0] == fence[0] and len(m[1]) >= len(fence) and raw_line.strip() == m[1]:
                fence = ""
            continue
        if in_comment:
            cleaned, in_comment = _strip_line_comments_outside_code(raw_line, True)
            if in_comment or not cleaned.strip():
                continue
            line = cleaned
        else:
            m = re.match(r"^ {0,3}(`{3,}|~{3,})", raw_line)
            if m:
                fence = m[1]
                continue
            line, in_comment = _strip_line_comments_outside_code(raw_line, False)
            # Check if stripping a leading comment uncovered a real fence on the same line
            m2 = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
            if m2:
                fence = m2[1]
                continue
        if line.startswith(("    ", "\t")) and not LIST_ITEM_RE.match(line):
            continue
        yield i, line


def targets(line):
    """Extract Markdown link targets (supporting nested badge links, balanced parens, reference defs, and <...> wrappers)."""
    line = re.sub(r"(`+).*?\1", "", line)
    if not re.match(r"^ {0,3}\[\^[^]]+\]:", line):
        ref = re.match(r"^ {0,3}\[[^]]+\]:\s*(<[^>]+>|\S+)", line)
        if ref:
            yield ref[1].strip("<>")
    # Match both simple [text](url) and nested badge [![img](img.png)](url) by scanning every '](' boundary
    for m in re.finditer(r"\]\(", line):
        # Ensure there is a matching '[' earlier on the line
        if "[" not in line[: m.start()]:
            continue
        depth = 1
        escaped = False
        for i in range(m.end(), len(line)):
            c = line[i]
            if escaped:
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if not depth:
                    raw = re.sub(r"""\s+(?:"[^"]*"|'[^']*'|\([^()]*\))$""", "", line[m.end() : i].strip())
                    yield re.sub(r"\\([()])", r"\1", raw.strip("<>"))
                    break


def gfm_slug(text):
    text = re.sub(r"!?\[([^]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>|`+|\*+|~~", "", text)
    text = re.sub(r"(?<!\w)_+(.+?)_+(?!\w)", r"\1", text)
    return "".join(
        "-" if c == " " else c
        for c in html.unescape(text).lower().strip()
        if c in " -_" or unicodedata.category(c)[0] in "LNM"
    )


def anchors(lines):
    found = set()
    last, prior = 0, ""
    for i, line in lines:
        found.update(re.findall(r"""<[^>]*\b(?:id|name)=["']([^"']+)["']""", line))
        heading = re.match(r"^ {0,3}#{1,6}\s+(.+)", line)
        title_s = re.sub(r"\s+#+\s*$", "", heading[1]) if heading else ""
        if i == last + 1 and re.fullmatch(r" {0,3}(?:=+|-+)\s*", line):
            title_s = prior
        if title_s:
            slug = base = gfm_slug(title_s)
            suffix = 0
            while slug in found:
                suffix += 1
                slug = f"{base}-{suffix}"
            found.add(slug)
        last, prior = i, line.strip()
    return found


def norm_rel(path_str):
    """Normalize separators to '/' and strip ONLY literal './' prefixes (preserving dot-dirs like .github/)."""
    s = str(path_str).replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s


def git(root, *args, timeout=25):
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        env=dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1"),
        timeout=timeout,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git {' '.join(args[:2])} failed (exit {proc.returncode}): {redact_text(err)[:160]}")
    return proc.stdout.decode("utf-8", errors="replace")


def git_optional(root, *args, timeout=15):
    try:
        return git(root, *args, timeout=timeout).strip()
    except Exception:
        return ""


def parse_config(path):
    """Parse memory/dochound-config.md cleanly; missing file returns safe defaults."""
    cfg = {
        "window": DEFAULT_WINDOW,
        "batch": DEFAULT_BATCH,
        "excluded": ["CHANGELOG.md"],
        "toolkit_path": "",
        "repos": [],
    }
    p = Path(path) if path else None
    if not p or not p.is_file():
        return cfg
    in_repos = False
    for raw in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("##"):
            in_repos = "repositories" in line.lower()
            continue
        if in_repos and line.startswith("- "):
            parts = [part.strip() for part in line[2:].split("|")]
            if len(parts) >= 2 and parts[1]:
                cfg["repos"].append(
                    {
                        "alias": parts[0] or Path(parts[1]).name,
                        "path": parts[1],
                        "default_branch": parts[2] if len(parts) >= 3 and parts[2] else "",
                        "remote_repo": parts[3] if len(parts) >= 4 and parts[3].lower() != "none" else "",
                    }
                )
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            kl = k.strip().lower()
            val = v.strip()
            if kl == "rotation window days" and val.isdigit() and int(val) > 0:
                cfg["window"] = int(val)
            elif kl == "rotation batch size" and val.isdigit() and int(val) > 0:
                cfg["batch"] = int(val)
            elif kl == "excluded paths":
                cfg["excluded"] = [norm_rel(x.strip()) for x in val.split(",") if x.strip() and x.strip().lower() != "none"]
            elif kl == "toolkit path" and val.lower() != "none":
                cfg["toolkit_path"] = val
    return cfg


def is_excluded(rel_path, excluded):
    rp = norm_rel(rel_path)
    for ex in excluded or []:
        exn = norm_rel(ex).rstrip("/")
        if not exn:
            continue
        if rp == exn or rp.startswith(exn + "/") or Path(rp).name == exn:
            return True
    return False


def tracked_files(root):
    raw = git(root, "ls-files", "-z")
    return {norm_rel(p) for p in raw.split("\0") if p}


def disk_md_files(root):
    root_p = Path(root)
    for base, dirs, names in os.walk(root_p):
        base_p = Path(base)
        dirs[:] = sorted(
            d for d in dirs if d not in IGNORE_DIRS and not (base_p / d / ".git").exists()
        )
        for name in sorted(names):
            if name.lower().endswith(".md"):
                yield norm_rel((base_p / name).relative_to(root_p))


def detect_default_ref(root, configured_branch=""):
    """Detect upstream default ref (e.g., origin/main) without hardcoding any private remote."""
    if configured_branch and configured_branch != "HEAD":
        for cand in (f"refs/remotes/origin/{configured_branch}", f"refs/heads/{configured_branch}"):
            sha = git_optional(root, "for-each-ref", "--format=%(objectname)", cand)
            if sha:
                short = cand.replace("refs/remotes/", "").replace("refs/heads/", "")
                return short, sha, configured_branch
    sym = git_optional(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if sym:
        sha = git_optional(root, "rev-parse", "--verify", f"refs/remotes/{sym}")
        if sha:
            branch = sym.split("/", 1)[-1]
            return sym, sha, branch
    for cand_branch in ("main", "master"):
        sha = git_optional(root, "for-each-ref", "--format=%(objectname)", f"refs/remotes/origin/{cand_branch}")
        if sha:
            return f"origin/{cand_branch}", sha, cand_branch
    cur = git_optional(root, "rev-parse", "--abbrev-ref", "HEAD") or "HEAD"
    head_sha = git_optional(root, "rev-parse", "--verify", "HEAD")
    return cur, head_sha, cur


def probe_repo(root, excluded, configured_branch=""):
    root_p = Path(root)
    if not root_p.exists():
        raise FileNotFoundError("repository path not found")
    if not root_p.is_dir():
        raise NotADirectoryError("repository path is not a directory")
    root = root_p.resolve(strict=True)
    top = Path(git(root, "rev-parse", "--show-toplevel").strip()).resolve()
    if top != root:
        raise ValueError("path is not a git repository root")
    head = git(root, "rev-parse", "--verify", "HEAD").strip()
    branch = git(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
    dirty = bool(git(root, "status", "--porcelain", "--untracked-files=normal").strip())
    default_ref, default_sha, default_branch = detect_default_ref(root, configured_branch)
    fetch_rel = git_optional(root, "rev-parse", "--git-path", "FETCH_HEAD")
    fetch_path = (root / fetch_rel) if fetch_rel else None
    stamp = fetch_path.stat().st_mtime if (fetch_path and fetch_path.exists()) else None

    tracked = tracked_files(root)
    all_pages = {p for p in tracked if p.lower().endswith(".md")}
    excluded_pages = sorted(p for p in all_pages if is_excluded(p, excluded))
    pages = all_pages - set(excluded_pages)
    disk = {p for p in disk_md_files(root) if not is_excluded(p, excluded)}

    info = {
        "head": head,
        "branch": branch,
        "default_ref": default_ref,
        "default_sha": default_sha or None,
        "default_branch": default_branch,
        "dirty": dirty,
        "fetch_utc": datetime.fromtimestamp(stamp, timezone.utc).isoformat() if stamp else None,
        "fetch_age_hours": round((time.time() - stamp) / 3600, 2) if stamp else None,
        "tracked_md": len(pages),
        "excluded_md": excluded_pages,
        "filesystem_md": len(disk),
        "missing": sorted(pages - disk),
        "extra": sorted(disk - pages),
    }
    if default_sha and default_sha != head:
        diff_out = git_optional(root, "diff", "--name-only", default_sha, head, "--", "*.md")
        info["divergent_docs"] = [norm_rel(x) for x in diff_out.splitlines() if x.strip()]
    else:
        info["divergent_docs"] = []
    return info, tracked, pages


def _table_rows(text, header, size):
    """Yield Markdown table data rows, skipping only the first header row and separator rows."""
    header_seen = False
    for line in text.splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [part.strip() for part in s.strip("|").split("|")]
        if not cells or all(set(c) <= {"-", ":"} for c in cells):
            continue
        if not header_seen and cells[0].lower() == header.lower():
            header_seen = True
            continue
        if len(cells) != size:
            raise ValueError(f"malformed {header} table row (expected {size} columns, got {len(cells)})")
        yield cells


def read_ledgers(memory_dir, scope_repos=None):
    """Read memory/open-findings.md and memory/audit-coverage.md.

    Out-of-scope repo rows are preserved for baseline integrity (so removing a repo or running --only
    never crashes the audit), while delta/displayed findings filter cleanly when scope_repos is set.
    """
    mem = Path(memory_dir)
    f_path = mem / "open-findings.md"
    c_path = mem / "audit-coverage.md"

    old = {"open": [], "resolved": [], "clarification": [], "heads": {}}
    records = {}
    all_findings = []

    if c_path.is_file():
        cov_text = c_path.read_text(encoding="utf-8")
        markers = [line[10:].strip() for line in cov_text.splitlines() if line.startswith("Baseline: ")]
        if len(markers) > 1:
            raise ValueError("duplicate Baseline line in audit-coverage.md")
        if len(markers) == 1:
            parsed = json.loads(markers[0])
            for st in STATES:
                parsed.setdefault(st, [])
            parsed.setdefault("heads", {})
            old = parsed
        for repo, path, sha, day in _table_rows(cov_text, "Repo", 4):
            rp = norm_rel(path)
            if (repo, rp) in records:
                raise ValueError(f"duplicate coverage row for {repo}:{rp}")
            if (sha, day) != ("-", "-"):
                if not re.fullmatch(r"[a-f0-9]{7,40}", sha):
                    raise ValueError(f"invalid coverage SHA {sha!r}")
                if date.fromisoformat(day) > date.today():
                    raise ValueError(f"future coverage date {day!r}")
            records[(repo, rp)] = (sha, day)

    previous = {}
    for st in STATES:
        for fid in old.get(st, []):
            if fid in previous:
                raise ValueError(f"duplicate baseline ID {fid}")
            previous[fid] = st

    current_all = {}
    if f_path.is_file():
        f_text = f_path.read_text(encoding="utf-8")
        for row in _table_rows(f_text, "ID", 10):
            fid, repo, loc, quote, sha, first, last, tier, status, note = row
            if (
                fid in current_all
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", fid)
                or status not in STATES
                or tier not in TIERS
                or not repo
                or not re.fullmatch(r"[a-f0-9]{7,40}", sha)
                or not re.search(r":\d+", loc)
                or date.fromisoformat(first) > date.fromisoformat(last)
                or date.fromisoformat(last) > date.today()
            ):
                raise ValueError(f"invalid or duplicate finding row {fid!r}")
            current_all[fid] = status
            all_findings.append(
                {
                    "id": fid,
                    "repo": repo,
                    "location": norm_rel(loc),
                    "quote": redact_text(quote),
                    "sha": sha,
                    "first_seen": first,
                    "last_checked": last,
                    "tier": tier,
                    "status": status,
                    "note": redact_text(note),
                }
            )

    missing_prior = sorted(set(previous) - set(current_all))
    if missing_prior:
        raise ValueError(f"prior baseline finding IDs dropped from ledger: {', '.join(missing_prior[:5])}")

    if scope_repos is not None:
        scope_set = set(scope_repos)
        findings_rows = [r for r in all_findings if r["repo"] in scope_set]
    else:
        findings_rows = all_findings
    current_scoped = {r["id"]: r["status"] for r in findings_rows}

    delta_ids = {
        "NEW": sorted(k for k, v in current_scoped.items() if v == "open" and previous.get(k) != "open"),
        "RESOLVED": sorted(k for k, v in current_scoped.items() if v == "resolved" and previous.get(k) != "resolved"),
        "STILL OPEN": sorted(k for k, v in current_scoped.items() if v == "open" and previous.get(k) == "open"),
        "CLARIFICATION": sorted(k for k, v in current_scoped.items() if v == "clarification"),
    }
    baseline = {st: sorted(k for k, v in current_all.items() if v == st) for st in STATES}
    delta = {
        "counts": {k: len(v) for k, v in delta_ids.items()},
        "ids": delta_ids,
        "status_changes": sum(previous.get(k) != v for k, v in current_scoped.items()),
    }
    return old, records, findings_rows, delta, baseline


def plan_rotation(root, alias, pages, records, head, last_head, window=DEFAULT_WINDOW, batch=DEFAULT_BATCH):
    """Select changed docs (previously audited docs modified since their audited SHA) and rotating due batch.

    Never-audited pages go into `due` / `batch` (respecting `batch` cap) rather than dumping unbounded into `changed`.
    Unreachable or failed `git diff` SHAs conservatively mark the page as changed (never false quiet).
    """
    due, changed = [], []
    revisions = {}
    known = {p for r, p in records if r == alias}
    checked_count = 0
    for path in sorted(pages):
        sha, day = records.get((alias, path), ("-", "-"))
        if day != "-":
            checked_count += 1
        if day == "-" or (date.today() - date.fromisoformat(day)).days >= window:
            due.append((day, path))
        if sha == "-" or path not in known:
            # Never-audited page belongs in due/batch, not unbounded changed
            continue
        if sha != head:
            if sha not in revisions:
                try:
                    diff_out = git(root, "diff", "--name-only", "-z", sha, head, "--", "*.md")
                    revisions[sha] = {norm_rel(x) for x in diff_out.split("\0") if x}
                except Exception:
                    revisions[sha] = None  # Unreachable SHA: treat as changed (fail safe)
            if revisions[sha] is None or path in revisions[sha]:
                changed.append(path)
    return {
        "total_md": len(pages),
        "checked_md": checked_count,
        "pages": sorted(pages),
        "due": len(due),
        "batch": [p for _, p in sorted(due) if p not in changed][:batch],
        "changed": changed,
        "retired": sorted(known - pages),
    }


def merged_prs(root, ref):
    log = git_optional(root, "log", "--first-parent", "-n", "500", "--format=%s", ref or "HEAD")
    found = set(re.findall(r"\(#(\d+)\)$", log, re.MULTILINE))
    found.update(re.findall(r"^Merge pull request #(\d+)\b", log, re.MULTILINE))
    return {number: "MERGED" for number in found}


def _missing_code_paths(line, page_rel_dir, top_dirs, page_sub_dirs, tracked_set, tracked_dirs):
    """Detect backticked code paths missing from repo, resolving against both page directory (monorepos) and repo root."""
    for m in BACKTICK_RE.finditer(line):
        raw = m.group(1).strip()
        if " " in raw or "://" in raw or raw.startswith(("/", "~", "-")) or PLACEHOLDER_RE.search(raw):
            continue
        cand = norm_rel(re.sub(r":\d+(?:-\d+)?$", "", raw))
        if "/" not in cand:
            continue
        if not cand.lower().endswith(CODE_PATH_EXTS):
            continue
        first_seg = cand.split("/", 1)[0]
        rel_from_page = norm_rel(f"{page_rel_dir}/{cand}") if page_rel_dir else cand
        in_page_scope = first_seg in page_sub_dirs
        in_root_scope = first_seg in top_dirs
        if not in_page_scope and not in_root_scope:
            continue
        exists_page = in_page_scope and (rel_from_page in tracked_set or rel_from_page in tracked_dirs)
        exists_root = in_root_scope and (cand in tracked_set or cand in tracked_dirs)
        if not exists_page and not exists_root:
            yield cand


def scan_repo(root, tracked, pages, pr_states):
    root = Path(root).resolve(strict=True)
    findings = []
    checked_links = 0
    checked_fragments = 0
    docs = {}

    for name in sorted(pages):
        path = root / name
        try:
            if path.is_symlink() or not path.resolve().is_relative_to(root):
                findings.append({"kind": "symlinked_page", "file": name, "line": 1})
                continue
            if not path.is_file():
                findings.append({"kind": "missing_page", "file": name, "line": 1})
                continue
            docs[path] = list(visible(path.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            findings.append({"kind": "missing_page", "file": name, "line": 1})

    anchor_index = {p: anchors(lines) for p, lines in docs.items()}
    tracked_abs = {root / p for p in tracked}
    tracked_dirs_abs = {d for p in tracked_abs for d in p.parents}
    top_dirs = {p.split("/", 1)[0] for p in tracked if "/" in p}
    tracked_dirs_rel = set()
    sub_dirs_by_parent = {}
    for p in tracked:
        parts = p.split("/")
        for idx in range(1, len(parts)):
            d = "/".join(parts[:idx])
            tracked_dirs_rel.add(d)
            parent = "/".join(parts[: idx - 1])
            sub_dirs_by_parent.setdefault(parent, set()).add(parts[idx - 1])

    for page, lines in docs.items():
        links = set()
        name = norm_rel(page.relative_to(root))
        page_rel_dir = norm_rel(page.parent.relative_to(root)) if page.parent != root else ""
        page_sub_dirs = sub_dirs_by_parent.get(page_rel_dir, set())

        for i, line in lines:
            if PR_CLAIM_RE.search(line):
                nums = PR_NUM_RE.findall(line)
                values = {n: pr_states.get(n, "unknown") for n in nums}
                if not values or set(values.values()) != {"OPEN"} or "no pr" in line.lower():
                    findings.append({"kind": "pr_claim", "file": name, "line": i, "states": values})

            for missing_ref in _missing_code_paths(line, page_rel_dir, top_dirs, page_sub_dirs, tracked, tracked_dirs_rel):
                findings.append({"kind": "missing_path_ref", "file": name, "line": i, "target": missing_ref})

            for target in targets(line):
                if not target:
                    continue
                try:
                    url = urlsplit(target)
                except ValueError:
                    findings.append({"kind": "malformed_link", "file": name, "line": i, "target": target[:120]})
                    continue
                if url.scheme or url.netloc:
                    continue
                checked_links += 1
                try:
                    path_part = unquote(url.path)
                    if "\x00" in path_part:
                        raise ValueError("null byte in link")
                    base = root if path_part.startswith("/") else page.parent
                    dest = (base / path_part.lstrip("/")).resolve() if path_part else page
                    links.add(dest)
                    kind = None
                    if not dest.is_relative_to(root):
                        kind = "outside_repo"
                    elif not dest.exists():
                        kind = "missing"
                    elif dest not in tracked_abs and dest not in tracked_dirs_abs:
                        kind = "untracked"
                    elif url.fragment and dest.suffix.lower() == ".md":
                        checked_fragments += 1
                        if dest not in anchor_index:
                            anchor_index[dest] = anchors(visible(dest.read_text(encoding="utf-8", errors="replace")))
                        if unquote(url.fragment).lower() not in {a.lower() for a in anchor_index[dest]}:
                            kind = "anchor"
                except (ValueError, OSError):
                    kind = "malformed_link"
                if kind:
                    findings.append({"kind": kind, "file": name, "line": i, "target": target[:120]})

        if name == "docs/README.md":
            for other in sorted(docs.keys() - links - {page}):
                if other.parent == page.parent:
                    findings.append(
                        {
                            "kind": "orphan_review",
                            "file": name,
                            "line": 1,
                            "page": norm_rel(other.relative_to(root)),
                        }
                    )

    return {
        "links": checked_links,
        "fragments": checked_fragments,
        "counts": dict(Counter(f["kind"] for f in findings)),
        "findings": findings,
    }


def _unique_aliases(repo_specs):
    counts = Counter(spec["alias"] for spec in repo_specs)
    out = []
    for spec in repo_specs:
        alias = spec["alias"]
        if counts[alias] > 1:
            h = hashlib.sha256(str(Path(spec["path"]).resolve()).encode("utf-8", errors="replace")).hexdigest()[:6]
            alias = f"{alias}#{h}"
        out.append(dict(spec, alias=alias))
    return out


def _repo_pr_states(pr_states, alias):
    if not isinstance(pr_states, dict):
        return {}
    if alias in pr_states and isinstance(pr_states[alias], dict):
        return {str(k): str(v) for k, v in pr_states[alias].items()}
    return {str(k): str(v) for k, v in pr_states.items() if isinstance(v, str)}


def _safe_probe_reason(exc):
    """Map any probe exception to a fixed safe reason string — never leak local paths."""
    if isinstance(exc, (subprocess.TimeoutExpired, TimeoutError)):
        return "git command timed out"
    if isinstance(exc, FileNotFoundError):
        if getattr(exc, "filename", None) == "git":
            return "git executable not found"
        return "repository path not found"
    if isinstance(exc, NotADirectoryError):
        return "repository path is not a directory"
    if isinstance(exc, PermissionError):
        return "permission denied reading repository"
    if isinstance(exc, ValueError):
        msg = str(exc)
        if msg == "path is not a git repository root":
            return msg
        if msg.startswith("invalid baseline SHA"):
            return "invalid baseline SHA"
        return "repository validation failed"
    if isinstance(exc, RuntimeError):
        return "git command failed"
    return "repository probe failed"


def run_audit(repo_specs, memory_dir, pr_states=None, precheck=False, excluded=None, window=DEFAULT_WINDOW, batch=DEFAULT_BATCH, deadline=None, only=None):
    specs = _unique_aliases(repo_specs)
    if only:
        want = set(only)
        specs = [s for s in specs if s["alias"] in want]
    if not specs:
        raise ValueError("no repositories configured (pass --repo or configure memory/dochound-config.md)")
    scope = {s["alias"] for s in specs}
    old, records, findings_rows, delta, baseline = read_ledgers(memory_dir, scope_repos=scope)

    results = {}
    heads = {}
    quiet = not delta["status_changes"]
    incomplete = []

    for spec in specs:
        if deadline and time.monotonic() > deadline:
            raise TimeoutError("precheck exceeded time limit")
        alias = spec["alias"]
        try:
            info, tracked, pages = probe_repo(spec["path"], excluded or [], configured_branch=spec.get("default_branch", ""))
            heads[alias] = info["head"]
            if info["default_sha"] and info["default_sha"] != info["head"]:
                heads[f"{alias}:{info['default_ref']}"] = info["default_sha"]
                quiet = False

            last = old.get("heads", {}).get(alias, "-")
            if last not in ("-", "") and not re.fullmatch(r"[a-f0-9]{7,40}", last):
                raise ValueError(f"invalid baseline SHA for {alias}")

            plan = plan_rotation(Path(spec["path"]).resolve(), alias, pages, records, info["head"], last, window=window, batch=batch)
            quiet &= not (
                info["dirty"]
                or info["missing"]
                or (info["default_branch"] and info["branch"] != info["default_branch"])
                or plan["due"]
                or plan["changed"]
                or plan["retired"]
            )
            entry = {"preflight": info, "rotation": plan}
            if not precheck:
                merged = merged_prs(Path(spec["path"]).resolve(), info["default_ref"])
                entry["audit"] = scan_repo(spec["path"], tracked, pages, {**merged, **_repo_pr_states(pr_states, alias)})
            results[alias] = entry
        except Exception as exc:
            incomplete.append({"repo": alias, "reason": _safe_probe_reason(exc)})
            quiet = False

    # Compare only heads for repos in this scope (supporting --only without losing other baseline heads)
    old_heads = old.get("heads", {})
    old_scoped_heads = {k: v for k, v in old_heads.items() if k in scope or k.split(":", 1)[0] in scope}
    quiet &= (not incomplete) and (heads == old_scoped_heads) and bool(old_scoped_heads)

    merged_heads = dict(old_heads)
    for k in list(merged_heads):
        if k in scope or k.split(":", 1)[0] in scope:
            merged_heads.pop(k, None)
    merged_heads.update(heads)
    baseline["heads"] = merged_heads

    result = {
        "as_of": int(time.time()),
        "scope": sorted(scope),
        "repos": results,
        "incomplete": incomplete,
        "ledger": delta,
        "findings_rows": findings_rows,
        "quiet": quiet,
    }
    if not incomplete and not precheck:
        result["next_baseline"] = baseline
    return result


def advance_baseline(audit_path, memory_dir):
    """Recompute Baseline from the updated ledgers + heads in audit.json and write it atomically into audit-coverage.md."""
    audit_data = json.loads(Path(audit_path).read_text(encoding="utf-8"))
    if audit_data.get("incomplete"):
        raise ValueError("refusing to advance baseline while audit has incomplete repos")
    old, _, _, _, baseline = read_ledgers(memory_dir, scope_repos=None)
    merged_heads = dict(old.get("heads", {}))
    for alias, rdata in (audit_data.get("repos") or {}).items():
        pre = rdata.get("preflight") or {}
        for k in list(merged_heads):
            if k == alias or k.startswith(alias + ":"):
                merged_heads.pop(k, None)
        if pre.get("head"):
            merged_heads[alias] = pre["head"]
        if pre.get("default_sha") and pre.get("default_sha") != pre.get("head") and pre.get("default_ref"):
            merged_heads[f"{alias}:{pre['default_ref']}"] = pre["default_sha"]
    baseline["heads"] = merged_heads
    new_line = "Baseline: " + json.dumps(baseline, ensure_ascii=False, separators=(",", ":"), sort_keys=True)

    c_path = Path(memory_dir) / "audit-coverage.md"
    if c_path.is_file():
        lines = c_path.read_text(encoding="utf-8").splitlines()
        replaced = False
        out_lines = []
        for ln in lines:
            if ln.startswith("Baseline: "):
                if not replaced:
                    out_lines.append(new_line)
                    replaced = True
            else:
                out_lines.append(ln)
        if not replaced:
            out_lines.insert(0, new_line)
        content = "\n".join(out_lines) + "\n"
    else:
        content = f"# Audit Coverage Ledger\n\n{new_line}\n\n| Repo | Path | Audited SHA | Last Audited |\n| --- | --- | --- | --- |\n"
    c_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = c_path.with_suffix(".md.tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(str(tmp), str(c_path))
    return baseline


def write_private(path, text):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(str(p), flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    if not sys.platform.startswith("win"):
        try:
            os.chmod(str(p), 0o600)
        except OSError:
            pass


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(
        description="Read-only documentation drift audit. Exit 0 clean, 1 mechanical candidates, 2 incomplete, 3 safe precheck skip."
    )
    parser.add_argument("--repo", type=Path, action="append", default=None, help="Git repository root to audit (repeatable)")
    parser.add_argument("--alias", action="append", default=None, help="Optional alias matching --repo order")
    parser.add_argument("--only", action="append", default=None, help="Filter configured repos by alias (repeatable)")
    parser.add_argument("--config", type=Path, default=Path("memory/dochound-config.md"), help="Optional dochound-config.md path")
    parser.add_argument("--memory", type=Path, default=Path("memory"), help="Memory directory holding open-findings.md and audit-coverage.md")
    parser.add_argument("--pr-states", type=Path, default=None, help="Optional JSON map of PR states (flat or per-repo)")
    parser.add_argument("--out", type=Path, default=None, help="Optional private output JSON file path (must not exist)")
    parser.add_argument("--precheck", action="store_true", help="Fast read-only check; exit 3 only when safe to skip")
    parser.add_argument("--advance-baseline", type=Path, default=None, help="Recompute and save Baseline in audit-coverage.md from audit.json after ledger edits")
    args = parser.parse_args(argv)

    try:
        if args.advance_baseline:
            bl = advance_baseline(args.advance_baseline, args.memory)
            print(json.dumps({"baseline": bl}, ensure_ascii=False))
            return 0

        cfg = parse_config(args.config)
        if args.repo:
            aliases = args.alias or []
            specs = [
                {
                    "alias": aliases[i] if i < len(aliases) else r.resolve().name,
                    "path": str(r),
                    "default_branch": "",
                    "remote_repo": "",
                }
                for i, r in enumerate(args.repo)
            ]
        else:
            specs = cfg["repos"]
        states = json.loads(args.pr_states.read_text(encoding="utf-8")) if args.pr_states else {}
        deadline = (time.monotonic() + 40.0) if args.precheck else None
        result = run_audit(
            specs,
            args.memory,
            pr_states=states,
            precheck=args.precheck,
            excluded=cfg["excluded"],
            window=cfg["window"],
            batch=cfg["batch"],
            deadline=deadline,
            only=args.only,
        )
        payload = json.dumps({"quiet": result["quiet"]} if args.precheck else result, ensure_ascii=False, indent=2)
        if args.out:
            write_private(args.out, payload)
        else:
            print(payload)
        if args.precheck:
            return 3 if result["quiet"] else 0
        if result["incomplete"]:
            return 2
        has_candidates = any((r.get("audit") or {}).get("findings") for r in result["repos"].values())
        return 1 if has_candidates else 0
    except Exception as exc:
        detail = redact_text(str(exc))[:160]
        print(f"audit incomplete: {type(exc).__name__}" + (f": {detail}" if detail else ""), file=sys.stderr)
        return 0 if args.precheck else 2


if __name__ == "__main__":
    sys.exit(main())
