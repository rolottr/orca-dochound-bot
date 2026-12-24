#!/usr/bin/env python3
"""Human-first, Orca-theme-aware inline HTML Doc Drift Report and plain-text parity renderer for DocHound."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from html import escape
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _secrets import redact_text
from audit_docs import read_ledgers, write_private

MAX_VISUAL_BYTES = 512 * 1024
TIER_RANK = {
    "Wrong runtime / command": 0,
    "Broken link / stale status": 1,
    "Minor wording": 2,
}


def resolve_tz(tz_name=None):
    if tz_name and tz_name.lower() not in {"host-local", "local", "auto"}:
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo(tz_name), None
        except Exception:
            fb = datetime.now().astimezone().tzinfo or timezone.utc
            return fb, f"Timezone '{tz_name}' unavailable; fell back to host local time."
    return datetime.now().astimezone().tzinfo or timezone.utc, None


def clean_text(val, limit=260):
    s = re.sub(r"\s+", " ", redact_text(str(val or ""))).strip()
    return s[:limit]


def _tier_meta(tier):
    if tier == "Wrong runtime / command":
        return "pb-err", "pb-card-high", "high"
    if tier == "Broken link / stale status":
        return "pb-warn", "pb-card-med", "medium"
    return "pb-muted", "", "minor"


def refresh_coverage_counts(audit_data, records):
    """Recompute per-repo checked_md from fresh audit-coverage.md records intersected with current pages."""
    for alias, rdata in (audit_data.get("repos") or {}).items():
        rot = rdata.get("rotation")
        if not isinstance(rot, dict):
            continue
        pages = rot.get("pages")
        if isinstance(pages, list):
            checked = sum(1 for p in pages if records.get((alias, p), ("-", "-"))[1] != "-")
            rot["checked_md"] = checked
            rot["total_md"] = len(pages)


def render(audit_data, findings_rows=None, tz_name=None):
    tz, tz_warn = resolve_tz(tz_name)
    as_of = audit_data.get("as_of")
    date_str = datetime.fromtimestamp(as_of, tz).strftime("%a, %d %b %Y") if as_of else ""

    rows = findings_rows if findings_rows is not None else (audit_data.get("findings_rows") or [])
    ledger = audit_data.get("ledger") or {}
    ids = ledger.get("ids") or {}
    new_ids = set(ids.get("NEW") or [])
    resolved_ids = set(ids.get("RESOLVED") or [])
    still_ids = set(ids.get("STILL OPEN") or [])

    open_rows = [r for r in rows if r.get("status") == "open"]
    clar_rows = [r for r in rows if r.get("status") == "clarification"]
    resolved_rows = [r for r in rows if r.get("id") in resolved_ids]

    if sorted(new_ids | still_ids) != sorted(r["id"] for r in open_rows):
        raise ValueError("open finding count parity mismatch")

    open_rows.sort(key=lambda r: (TIER_RANK.get(r.get("tier"), 9), r["id"] not in new_ids, r["id"]))

    repos = audit_data.get("repos") or {}
    total_checked = sum((r.get("rotation") or {}).get("checked_md", 0) for r in repos.values())
    total_docs = sum((r.get("rotation") or {}).get("total_md", 0) for r in repos.values())
    incomplete = audit_data.get("incomplete") or []

    drift_cards = []
    for r in open_rows:
        fid = clean_text(r["id"], 64)
        repo = clean_text(r["repo"], 64)
        loc = clean_text(r["location"], 160)
        quote = clean_text(r["quote"], 260)
        note = clean_text(r["note"], 320)
        sha = clean_text(r["sha"], 40)[:8]
        first_seen = clean_text(r.get("first_seen"), 16)
        tier = clean_text(r.get("tier"), 60)
        pill_cls, card_cls, impact_key = _tier_meta(tier)
        is_new = fid in new_ids
        state_pill = '<span class="pb-pill pb-new">New</span>' if is_new else '<span class="pb-pill pb-muted">Still open</span>'

        drift_cards.append(
            f'<article class="pb-card {card_cls}" data-state="{"new" if is_new else "open"}" data-impact="{impact_key}">'
            f'<div class="pb-card-top">'
            f'<label class="pb-title"><input type="checkbox" class="pb-chk" data-id="{escape(fid)}">'
            f'<code>{escape(loc)}</code></label>'
            f'<span class="pb-fid">{escape(fid)}</span>'
            f'</div>'
            f'<div class="pb-meta">'
            f'{state_pill}'
            f'<span class="pb-pill {pill_cls}">{escape(tier)}</span>'
            f'<span class="pb-pill pb-bot">{escape(repo)}</span>'
            f'<span class="pb-age">First seen {escape(first_seen)} · Commit <code>{escape(sha)}</code></span>'
            f'</div>'
            f'<div class="pb-diff">'
            f'<div class="pb-doc"><span class="pb-diff-lbl">Doc says</span><p>{escape(quote)}</p></div>'
            f'<div class="pb-code"><span class="pb-diff-lbl">Code / commit says</span><p>{escape(note)}</p></div>'
            f'</div>'
            f'</article>'
        )

    clar_items = []
    for r in sorted(clar_rows, key=lambda x: x["id"]):
        clar_items.append(
            f'<li><span class="pb-pill pb-muted">{escape(clean_text(r["repo"], 40))}</span> '
            f'<strong><code>{escape(clean_text(r["location"], 120))}</code></strong> '
            f'<span class="pb-fid">{escape(clean_text(r["id"], 40))}</span>: '
            f'{escape(clean_text(r["note"], 240))}</li>'
        )

    res_items = []
    for r in sorted(resolved_rows, key=lambda x: x["id"]):
        sha = clean_text(r["sha"], 40)[:8]
        fid = clean_text(r["id"], 64)
        res_items.append(
            f'<li><span class="pb-pill pb-ok">Resolved</span> '
            f'<span class="pb-pill pb-bot">{escape(clean_text(r["repo"], 40))}</span> '
            f'<code>{escape(clean_text(r["location"], 120))}</code> '
            f'<span class="pb-fid">{escape(fid)}</span> — '
            f'{escape(clean_text(r["note"], 220))} (<code>{escape(sha)}</code>)</li>'
        )

    cov_lines = []
    for alias, rdata in sorted(repos.items()):
        pre = rdata.get("preflight") or {}
        rot = rdata.get("rotation") or {}
        aud = rdata.get("audit") or {}
        head_short = clean_text(pre.get("head"), 40)[:8]
        br = clean_text(pre.get("branch"), 60)
        excl = [clean_text(e, 80) for e in (pre.get("excluded_md") or [])]
        mech_count = len(aud.get("findings") or [])
        line = (
            f"{clean_text(alias, 60)} ({br} @ {head_short}): {rot.get('checked_md', 0)} of {rot.get('total_md', 0)} docs checked"
            f" · {aud.get('links', 0)} links & {aud.get('fragments', 0)} anchors scanned"
        )
        if mech_count:
            line += f" · {mech_count} mechanical candidate{'s' if mech_count != 1 else ''}"
        if excl:
            line += f" · excluded: {', '.join(excl[:5])}"
        if pre.get("dirty"):
            line += " · uncommitted local edits present"
        cov_lines.append("<li>" + escape(line) + "</li>")
    for inc in incomplete:
        cov_lines.append(
            '<li><span class="pb-pill pb-err">Incomplete</span> '
            + escape(f"{clean_text(inc.get('repo'), 60)} — {clean_text(inc.get('reason'), 200)}")
            + "</li>"
        )
    if tz_warn:
        cov_lines.append("<li>" + escape(tz_warn) + "</li>")

    kpi_html = (
        '<div class="pb-kpis">'
        f'<div class="pb-kpi{" pb-kpi-alert" if len(new_ids) else ""}"><span class="pb-kpi-n">{len(new_ids)}</span><span class="pb-kpi-l">New drift</span></div>'
        f'<div class="pb-kpi{" pb-kpi-hi" if len(still_ids) else ""}"><span class="pb-kpi-n">{len(still_ids)}</span><span class="pb-kpi-l">Still open</span></div>'
        f'<div class="pb-kpi"><span class="pb-kpi-n">{len(resolved_ids)}</span><span class="pb-kpi-l">Resolved</span></div>'
        f'<div class="pb-kpi"><span class="pb-kpi-n">{total_checked}/{total_docs}</span><span class="pb-kpi-l">Docs checked</span></div>'
        "</div>"
    )

    empty_msg = (
        '<p class="pb-empty">No open drift found in completed repos — check incomplete probe notes below.</p>'
        if incomplete
        else '<p class="pb-empty">All checked documentation matches the current code.</p>'
    )
    sections = [
        '<section class="pb-sec"><h2>Open documentation drift</h2>'
        + ("".join(drift_cards) or empty_msg)
        + "</section>"
    ]
    if clar_items:
        sections.append(
            f'<section class="pb-sec"><h2>Needs clarification ({len(clar_items)})</h2>'
            '<ul class="pb-list">' + "".join(clar_items) + "</ul></section>"
        )
    if res_items:
        sections.append(
            f'<section class="pb-sec"><h2>Resolved since last audit ({len(res_items)})</h2>'
            '<ul class="pb-list">' + "".join(res_items) + "</ul></section>"
        )
    sections.append(
        f'<details class="pb-details"><summary>Coverage &amp; verification notes ({len(cov_lines)})</summary>'
        '<ul class="pb-list">' + ("".join(cov_lines) or "<li>No repositories audited.</li>") + "</ul></details>"
    )

    page = (
        HEAD
        + escape(date_str)
        + "</small><h1>Doc drift report</h1>"
        + kpi_html
        + CONTROLS
        + "<main>"
        + "".join(sections)
        + "</main>"
        + SCRIPT
    )
    if len(page.encode("utf-8")) >= MAX_VISUAL_BYTES:
        raise ValueError("visual exceeds 512 KB Orca limit")

    reply_lines = [
        f"**DocHound drift report — {len(new_ids)} NEW · {len(resolved_ids)} RESOLVED · {len(still_ids)} STILL OPEN**"
    ]
    if open_rows:
        for r in open_rows:
            tag = "NEW" if r["id"] in new_ids else "OPEN"
            reply_lines.append(
                f"- **[{tag}] {clean_text(r['tier'], 40)}** · `{clean_text(r['repo'], 40)}` `{clean_text(r['location'], 120)}` (`{clean_text(r['id'], 40)}`): "
                f"Doc says \"{clean_text(r['quote'], 120)}\" — {clean_text(r['note'], 180)} (`{clean_text(r['sha'], 8)}`)"
            )
    else:
        reply_lines.append("- No open documentation drift found.")
    if res_items:
        reply_lines.append("")
        reply_lines.append(f"**Resolved ({len(resolved_rows)}):** " + ", ".join(f"`{clean_text(r['id'], 40)}` (`{clean_text(r['location'], 120)}`)" for r in resolved_rows))
    if clar_rows:
        reply_lines.append(f"**Needs clarification ({len(clar_rows)}):** " + ", ".join(f"`{clean_text(r['id'], 40)}` (`{clean_text(r['location'], 120)}`)" for r in clar_rows))

    repo_cov = [
        f"{clean_text(alias, 40)}: {(r.get('rotation') or {}).get('checked_md', 0)}/{(r.get('rotation') or {}).get('total_md', 0)} docs"
        for alias, r in sorted(repos.items())
    ]
    reply_lines.append("")
    reply_lines.append(f"Coverage: {total_checked} of {total_docs} docs checked" + (f" ({' · '.join(repo_cov)})" if repo_cov else "") + ".")
    if incomplete:
        reply_lines.append("Incomplete probes: " + ", ".join(f"{clean_text(i.get('repo'), 40)} ({clean_text(i.get('reason'), 120)})" for i in incomplete) + ".")
    if open_rows:
        reply_lines.append("Reply with the finding IDs you want fixed (and whether to commit locally or open a PR) — nothing is edited without approval.")

    return page, "\n".join(reply_lines)


HEAD = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Doc drift report</title><style>
body{--dh-bg:#ffffff;--dh-fg:#171717;--dh-card:#f8fafc;--dh-card-fg:#171717;--dh-muted:#64748b;--dh-border:#e2e8f0;--dh-sec:#f1f5f9;--dh-sec-fg:#0f172a;--dh-acc:#e2e8f0;--dh-acc-fg:#0f172a;--dh-pri:#0f766e;--dh-ok-bg:#e6f4f1;--dh-warn-bg:#fef3c7;--dh-warn-fg:#b45309;--dh-err-bg:#fee2e2;--dh-err:#dc2626;--dh-doc-bg:#fef2f2;--dh-code-bg:#f0fdfa}
@media (prefers-color-scheme:dark){body{--dh-bg:#0f1419;--dh-fg:#e7eef5;--dh-card:#161e27;--dh-card-fg:#e7eef5;--dh-muted:#94a3b8;--dh-border:#263241;--dh-sec:#1e2936;--dh-sec-fg:#e2e8f0;--dh-acc:#283647;--dh-acc-fg:#f8fafc;--dh-pri:#2dd4bf;--dh-ok-bg:#123331;--dh-warn-bg:#382810;--dh-warn-fg:#fbbf24;--dh-err-bg:#3b181d;--dh-err:#f87171;--dh-doc-bg:#2a1418;--dh-code-bg:#102928}}
html,body{margin:0;padding:0;background:var(--background,var(--dh-bg));color:var(--foreground,var(--dh-fg));font:14.5px/1.5 var(--font-sans,system-ui,-apple-system,sans-serif);overflow-wrap:anywhere}
[hidden]{display:none!important}
.pb-kicker{display:block;font-size:.8rem;color:var(--muted-foreground,var(--dh-muted));letter-spacing:.02em;margin-bottom:.15rem}
h1{font-size:1.35rem;margin:0 0 .7rem;font-weight:700}
h2{font-size:.92rem;text-transform:uppercase;letter-spacing:.04em;color:var(--muted-foreground,var(--dh-muted));margin:0 0 .55rem;font-weight:600}
.pb-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(125px,1fr));gap:.55rem;margin-bottom:.85rem}
.pb-kpi{background:var(--card,var(--dh-card));border:1px solid var(--border,var(--dh-border));border-radius:var(--radius,8px);padding:12px 14px}
.pb-kpi-hi{border-color:var(--primary,var(--dh-pri))}
.pb-kpi-alert{border-color:var(--destructive,var(--dh-err))}
.pb-kpi-n{display:block;font-size:1.38rem;font-weight:700;line-height:1.15}
.pb-kpi-l{display:block;font-size:.78rem;color:var(--muted-foreground,var(--dh-muted));margin-top:.15rem}
.pb-bar{display:flex;flex-wrap:wrap;align-items:center;gap:.45rem;margin:.25rem 0 .35rem}
.pb-hint{font-size:.78rem;color:var(--muted-foreground,var(--dh-muted));margin:0 0 .85rem}
.pb-bar button,.pb-bar select{background:var(--secondary,var(--dh-sec));color:var(--secondary-foreground,var(--dh-sec-fg));border:1px solid var(--border,var(--dh-border));border-radius:var(--radius,6px);padding:.3rem .62rem;font:inherit;font-size:.8rem;cursor:pointer}
.pb-bar button:hover,.pb-bar button[aria-pressed="true"]{background:var(--accent,var(--dh-acc));color:var(--accent-foreground,var(--dh-acc-fg));border-color:var(--primary,var(--dh-pri))}
.pb-status{font-size:.8rem;color:var(--primary,var(--dh-pri))}
.pb-sec{margin:1.1rem 0}
.pb-card{background:var(--card,var(--dh-card));color:var(--card-foreground,var(--dh-card-fg));border:1px solid var(--border,var(--dh-border));border-radius:var(--radius,8px);padding:16px;margin:.6rem 0}
.pb-card-high{border-inline-start:4px solid var(--destructive,var(--dh-err))}
.pb-card-med{border-inline-start:4px solid var(--dh-warn-fg)}
.pb-card-top{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-start;gap:.5rem}
.pb-title{display:flex;align-items:center;gap:.5rem;font-weight:650;font-size:.96rem;cursor:pointer}
.pb-title input{accent-color:var(--primary,var(--dh-pri))}
.pb-title code{font-family:var(--font-mono,ui-monospace,monospace);font-size:.92rem}
.pb-fid{font:600 .76rem/1 var(--font-mono,ui-monospace,monospace);color:var(--muted-foreground,var(--dh-muted));padding:.2rem .45rem;border:1px solid var(--border,var(--dh-border));border-radius:6px}
.pb-meta{display:flex;flex-wrap:wrap;align-items:center;gap:.35rem;margin:.45rem 0 .65rem}
.pb-pill{display:inline-block;padding:.1rem .48rem;border-radius:999px;font-weight:600;font-size:.73rem}
.pb-bot{background:var(--secondary,var(--dh-sec));color:var(--secondary-foreground,var(--dh-sec-fg))}
.pb-new{background:var(--primary,var(--dh-pri));color:var(--primary-foreground,#0b1016)}
.pb-ok{background:var(--secondary,var(--dh-ok-bg));color:var(--primary,var(--dh-pri))}
.pb-warn{background:var(--dh-warn-bg);background:color-mix(in srgb,var(--dh-warn-fg) 16%,var(--card,var(--dh-card)));color:var(--foreground,var(--dh-fg));border:1px solid color-mix(in srgb,var(--dh-warn-fg) 45%,transparent)}
.pb-err{background:var(--muted,var(--dh-err-bg));color:var(--destructive,var(--dh-err))}
.pb-muted{background:var(--muted,var(--dh-sec));color:var(--muted-foreground,var(--dh-muted))}
.pb-age{font-size:.78rem;color:var(--muted-foreground,var(--dh-muted))}
.pb-diff{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:.55rem}
.pb-doc,.pb-code{border-radius:var(--radius,6px);padding:10px 12px;border:1px solid var(--border,var(--dh-border))}
.pb-doc{background:var(--dh-doc-bg);background:color-mix(in srgb,var(--destructive,var(--dh-err)) 11%,var(--card,var(--dh-card)))}
.pb-code{background:var(--dh-code-bg);background:color-mix(in srgb,var(--primary,var(--dh-pri)) 11%,var(--card,var(--dh-card)))}
.pb-diff-lbl{display:block;font-size:.72rem;font-weight:700;text-transform:uppercase;letter-spacing:.04em;color:var(--muted-foreground,var(--dh-muted));margin-bottom:.25rem}
.pb-doc p,.pb-code p{margin:0;font-size:.87rem}
.pb-empty{font-size:.88rem;color:var(--muted-foreground,var(--dh-muted));margin:.2rem 0}
.pb-details{margin:.8rem 0;border:1px solid var(--border,var(--dh-border));border-radius:var(--radius,8px);padding:12px 16px;background:var(--card,var(--dh-card))}
.pb-details summary{font-weight:600;cursor:pointer;font-size:.88rem}
.pb-list{margin:.45rem 0 0;padding-left:1.1rem;font-size:.86rem}
.pb-list li{margin:.35rem 0}
.pb-list code{font-family:var(--font-mono,ui-monospace,monospace);font-size:.82rem}
.pb-fallback{width:100%;min-height:4rem;margin:.4rem 0 .8rem;padding:.5rem;border:1px solid var(--border,var(--dh-border));border-radius:var(--radius,6px);background:var(--card,var(--dh-card));color:var(--foreground,var(--dh-fg));font:12px/1.4 var(--font-mono,ui-monospace,monospace);box-sizing:border-box}
</style></head><body><small class="pb-kicker">DocHound · """

CONTROLS = """<div class="pb-bar">
<button id="f-all" type="button" aria-pressed="true">All</button>
<button id="f-new" type="button" aria-pressed="false">New only</button>
<button id="f-high" type="button" aria-pressed="false">High impact</button>
<select id="delivery-mode" aria-label="Delivery mode for approved fixes">
<option value="open PR">Delivery: Open PR</option>
<option value="local commit">Delivery: Local commit</option>
</select>
<button id="copy-fix" type="button">Copy selected (0)</button>
<span id="copy-status" class="pb-status" aria-live="polite"></span></div>
<p class="pb-hint">Read-only report: tick visible findings you want fixed, pick PR or local commit, copy the approval line, and paste it to DocHound (ticks stay while this view is open).</p>
<textarea id="copy-fallback" class="pb-fallback" hidden readonly aria-label="Copy approval command manually"></textarea>"""

SCRIPT = """<script>
const cards=[...document.querySelectorAll("article.pb-card")],boxes=[...document.querySelectorAll(".pb-chk")];
const copyBtn=document.getElementById("copy-fix"),modeSel=document.getElementById("delivery-mode");
let mode="all";
function visibleSelected(){
  return boxes.filter(b=>{const c=b.closest("article.pb-card");return b.checked&&c&&!c.hidden}).map(b=>b.dataset.id);
}
function updateCount(){
  const n=visibleSelected().length;
  copyBtn.textContent="Copy selected ("+n+")";
}
function applyFilter(){
  cards.forEach(c=>{
    const show=mode==="all"||(mode==="new"&&c.dataset.state==="new")||(mode==="high"&&c.dataset.impact==="high");
    c.hidden=!show;
  });
  for(const [id,m] of [["f-all","all"],["f-new","new"],["f-high","high"]]){
    document.getElementById(id).setAttribute("aria-pressed",String(mode===m));
  }
  updateCount();
}
boxes.forEach(b=>{b.onchange=updateCount});
for(const [id,m] of [["f-all","all"],["f-new","new"],["f-high","high"]]){
  document.getElementById(id).onclick=()=>{mode=m;applyFilter()};
}
async function copyText(text,label){
  const st=document.getElementById("copy-status"),fb=document.getElementById("copy-fallback");
  fb.hidden=true;
  try{await navigator.clipboard.writeText(text);st.textContent=label;return true}catch{}
  fb.value=text;fb.hidden=false;fb.focus();fb.select();
  let ok=false;try{ok=Boolean(document.execCommand("copy"))}catch{}
  if(ok){fb.hidden=true;st.textContent=label;return true}
  st.textContent="Select and copy the command from the box below.";return false;
}
copyBtn.onclick=()=>{
  const ids=visibleSelected();
  if(!ids.length){document.getElementById("copy-status").textContent="Select visible findings first.";return}
  const delivery=modeSel.value;
  copyText("Approve DocHound fixes ("+delivery+"): "+ids.join(", "),"Copied "+ids.length+" finding ID(s) ("+delivery+") — paste to DocHound to approve.");
};
applyFilter();</script></body></html>"""


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Render DocHound's inline HTML drift report and plain-text parity reply.")
    parser.add_argument("--audit", type=Path, required=True, help="Path to audit.json produced by audit_docs.py")
    parser.add_argument("--memory", type=Path, default=None, help="Optional memory/ dir to re-read reconciled ledgers and coverage")
    parser.add_argument("--out", type=Path, required=True, help="Output HTML path (must not already exist)")
    parser.add_argument("--timezone", default=None, help="Optional IANA timezone (default: host local)")
    args = parser.parse_args(argv)
    try:
        audit_data = json.loads(args.audit.read_text(encoding="utf-8"))
        rows = None
        if args.memory and ((args.memory / "open-findings.md").is_file() or (args.memory / "audit-coverage.md").is_file()):
            if isinstance(audit_data.get("scope"), list) and audit_data["scope"]:
                scope = set(audit_data["scope"])
            else:
                scope = set((audit_data.get("repos") or {}).keys()) | {
                    inc["repo"]
                    for inc in (audit_data.get("incomplete") or [])
                    if isinstance(inc, dict) and inc.get("repo")
                }
                scope = scope or None
            _, records, rows, delta, _ = read_ledgers(args.memory, scope_repos=scope)
            audit_data["ledger"] = delta
            refresh_coverage_counts(audit_data, records)
        page, reply = render(audit_data, findings_rows=rows, tz_name=args.timezone)
        write_private(args.out, page)
        print(reply)
        return 0
    except Exception as exc:
        detail = redact_text(str(exc))[:160]
        print(f"report rejected: {type(exc).__name__}" + (f": {detail}" if detail else ""), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
