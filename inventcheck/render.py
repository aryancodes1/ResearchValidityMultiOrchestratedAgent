"""Outputs: report.md, report.html, data/*.json (OUT-2..OUT-5, OUT-9)."""
from __future__ import annotations

import html
import json
import os
import re

DISCLAIMER = (  # OUT-9: fixed in code
    "This is an automated prior-art search report, not legal advice. It is not an opinion on "
    "patentability, validity, infringement or freedom to operate. It searched paper titles and "
    "abstracts and, when enabled, Indian patents only; no other patent offices and no full texts. "
    "It can miss relevant prior art. Discuss any "
    "filing decision with a registered patent attorney."
)
LABEL = {"disclosed": "Disclosed", "partial": "Partial", "not_found": "Not found"}


def _cite_md(text: str, docs: dict) -> str:
    return re.sub(r"\[((?:oa|in):[^\]\s]+)\]",
                  lambda m: f"[[{m.group(1)}]]({docs[m.group(1)]['url']})" if m.group(1) in docs else m.group(0),
                  text)


def _cite_html(text: str, docs: dict) -> str:
    t = html.escape(text)
    return re.sub(r"\[((?:oa|in):[^\]\s]+)\]",
                  lambda m: (f'<a class="cite" href="{html.escape(docs[m.group(1)]["url"])}" target="_blank">'
                             f'{m.group(1)}</a>') if m.group(1) in docs else m.group(0), t)


def render(run, plan, chart, docs, risk, cite, rep, stats) -> str:
    els = plan["elements"]
    os.makedirs(os.path.join(run.dir, "data"), exist_ok=True)
    for name, obj in {"elements": els, "chart": chart, "risk": risk, "citecheck": cite,
                      "plan": plan, "loop": stats.get("loop", {}),
                      "corpus": [{k: v for k, v in d.items() if k != "refs"} for d in docs.values()]}.items():
        with open(os.path.join(run.dir, "data", f"{name}.json"), "w") as f:
            json.dump(obj, f, indent=1)
    summ = run.llm.summary()
    _md(run, plan, els, chart, docs, risk, cite, rep, stats, summ)
    path = os.path.join(run.dir, "report.html")
    with open(path, "w") as f:
        f.write(_html(run, plan, els, chart, docs, risk, cite, rep, stats, summ))
    return path


def _best(chart, eid):
    hs = chart.get(eid, [])
    return hs[0]["match"] if hs else "not_found"


def _md(run, plan, els, chart, docs, risk, cite, rep, stats, summ):
    L = [f"# Prior-art check: {plan['topic']}", "",
         f"Client `{run.client}` · run `{run.run_id}` · priority date {run.cfg.get('priority_date')}", "",
         f"## Novelty risk: **{risk['level']}**", "", f"Rule: {risk['rule']}."]
    if risk.get("docs"):
        L.append("Documents: " + ", ".join(f"[{d}]({docs[d]['url']})" for d in risk["docs"]))
    L += ["", "## Summary", "", _cite_md(rep["summary"], docs) if rep else "_Orchestrator summary failed._", "",
          "## Prior-art chart", "", "| Element | Best match | Closest documents |", "|---|---|---|"]
    for e in els:
        hs = chart.get(e["element_id"], [])
        cell = "<br>".join(f"{LABEL[h['match']]}: [{h['doc_id']}]({docs[h['doc_id']]['url']}) "
                           f"{docs[h['doc_id']]['title'][:70]} ({docs[h['doc_id']].get('year')})"
                           for h in hs[:3]) or "—"
        ess = " *(essential)*" if e["essential"] else ""
        L.append(f"| **{e['element_id']}** {e['text']}{ess} | {LABEL[_best(chart, e['element_id'])]} | {cell} |")
    L += ["", "## Evidence", ""]
    for e in els:
        for h in chart.get(e["element_id"], [])[:3]:
            d = docs[h["doc_id"]]
            L += [f"- **{e['element_id']} · {LABEL[h['match']]}** · [{d['title']}]({d['url']}) ({d.get('year')}, "
                  f"{', '.join(d['institutions'][:2]) or d.get('venue') or 'n/a'})",
                  f"  > \"{h['quote']}\" ({h.get('source', 'abstract')})", f"  Lacks: {h['difference']}"]
    L += ["", "## Where you may still have room (for discussion with counsel)", ""]
    for c in (rep or {}).get("claim_room", []):
        L.append(f"- **{c['direction']}** ({', '.join(c['elements'])}): {_cite_md(c['why'], docs)}")
    L += ["", "## Method and quality", "",
          f"- Documents searched: {stats['docs']} unique ({sum(d['kind'] == 'paper' for d in docs.values())} papers from OpenAlex, "
          f"{sum(d['kind'] == 'patent' for d in docs.values())} Indian patents from Lens), {stats['queries']} queries, "
          f"{stats['blocked_queries']} blocked by the confidentiality check, "
          f"{stats.get('capped_queries', 0)} over the query limit",
          f"- Read by agents: {stats.get('read_by_agents', 0)} documents (title + abstract, every one), "
          f"full texts read: {stats.get('fulltexts_read', 0)} of {stats.get('fulltexts_tried', 0)} attempted",
          f"- Search loop: {stats.get('loop', {}).get('rounds', 0)} round(s), "
          f"{len(stats.get('loop', {}).get('followed', []))} citation trails followed, "
          f"{len(stats.get('loop', {}).get('hunters', []))} hunters; stopped: {stats.get('loop', {}).get('stop_reason', '')}",
          f"- Citation audit: {cite['supported']}/{cite['checked']} matches supported "
          f"(all essential-element matches plus a sample); {cite.get('removed', 0)} unsupported matches removed",
          f"- LLM provider: {summ['provider']} ({summ['backend']})",
          f"- Agents: {summ['total_calls']} calls, {summ['failed_calls']} failed, "
          f"~${summ['total_cost_usd']}, {stats['minutes']} min",
          *[f"  - {a}: {v['calls']} calls on {', '.join(v['models'])}" for a, v in summ["by_agent"].items()],
          "", "## Gaps in this run", ""]
    L += [f"- {g}" for g in run.gaps] or ["- none"]
    L += ["", "## Disclaimer", "", DISCLAIMER, ""]
    with open(os.path.join(run.dir, "report.md"), "w") as f:
        f.write("\n".join(L))


CSS = """
:root{--bg:#f7f6f2;--card:#fff;--ink:#1d1d1b;--mute:#6b6a65;--line:#e4e2da;
--hi:#c2410c;--hi-bg:#fff1e8;--md:#a16207;--md-bg:#fdf6e0;--lo:#15803d;--lo-bg:#ebf7ef}
*{box-sizing:border-box}body{margin:0;font:15px/1.55 -apple-system,BlinkMacSystemFont,"Inter",sans-serif;
background:var(--bg);color:var(--ink)}main{max-width:1080px;margin:0 auto;padding:40px 24px 80px}
h1{font-size:26px;margin:0 0 4px;letter-spacing:-.01em}h2{font-size:17px;margin:36px 0 12px}
.meta{color:var(--mute);font-size:13px}.card{background:var(--card);border:1px solid var(--line);
border-radius:10px;padding:18px 20px}.risk{display:flex;gap:20px;align-items:center;margin-top:22px}
.badge{font-weight:700;font-size:22px;padding:10px 18px;border-radius:8px}
.High{color:var(--hi);background:var(--hi-bg)}.Medium{color:var(--md);background:var(--md-bg)}
.Low{color:var(--lo);background:var(--lo-bg)}
.strip{display:flex;gap:6px;flex-wrap:wrap;margin-top:14px}.chip{font-size:12px;padding:4px 9px;border-radius:5px;
font-weight:600}.chip.disclosed{color:var(--hi);background:var(--hi-bg)}.chip.partial{color:var(--md);
background:var(--md-bg)}.chip.not_found{color:var(--lo);background:var(--lo-bg)}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{text-align:left;vertical-align:top;
padding:10px 12px;border-bottom:1px solid var(--line)}th{font-size:12px;color:var(--mute);font-weight:600;
text-transform:uppercase;letter-spacing:.04em}td.el{width:30%}.ess{font-size:11px;color:var(--mute)}
.hit{margin-bottom:10px}.hit:last-child{margin-bottom:0}.q{color:#3f3e3a;font-style:italic;font-size:13px;
border-left:2px solid var(--line);padding-left:8px;margin:4px 0}.lack{font-size:12px;color:var(--mute)}
a{color:#1d4ed8;text-decoration:none}a:hover{text-decoration:underline}a.cite{font-size:12px;
background:#eef2ff;padding:1px 5px;border-radius:4px}ul{padding-left:18px}li{margin-bottom:8px}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}.stat b{display:block;font-size:20px}
.stat span{font-size:12px;color:var(--mute)}.small{font-size:13px;color:var(--mute)}
.hunter{font-size:10px;font-weight:700;color:#7c3aed;margin-left:4px}
.ft{font-size:10px;font-weight:700;color:#0f766e;margin-left:4px}
"""


def _html(run, plan, els, chart, docs, risk, cite, rep, stats, summ):
    e_ = html.escape
    chips = "".join(f'<span class="chip {_best(chart, e["element_id"])}" title="{e_(e["text"])}">'
                    f'{e["element_id"]}{"*" if e["essential"] else ""} · {LABEL[_best(chart, e["element_id"])]}</span>'
                    for e in els)
    rows = []
    for e in els:
        hs = chart.get(e["element_id"], [])
        hits = "".join(
            f'<div class="hit"><span class="chip {h["match"]}">{LABEL[h["match"]]}</span>'
            f'{"<span class=hunter>HUNTER</span>" if h.get("by") == "hunter" else ""}'
            f'{"<span class=ft>FULL TEXT</span>" if h.get("source") == "full text" else ""} '
            f'<a href="{e_(docs[h["doc_id"]]["url"])}" target="_blank">{e_(docs[h["doc_id"]]["title"])}</a> '
            f'<span class="small">({docs[h["doc_id"]].get("year")}'
            f'{", " + e_(docs[h["doc_id"]]["institutions"][0]) if docs[h["doc_id"]]["institutions"] else ""})</span>'
            f'<div class="q">“{e_(h["quote"])}”</div><div class="lack">Lacks: {e_(h["difference"])}</div></div>'
            for h in hs[:3]) or '<span class="chip not_found">Nothing found</span>'
        rows.append(f'<tr><td class="el"><b>{e["element_id"]}</b> {e_(e["text"])}'
                    f'{"<div class=ess>essential</div>" if e["essential"] else ""}</td><td>{hits}</td></tr>')
    room = "".join(f'<li><b>{e_(c["direction"])}</b> <span class="small">({", ".join(c["elements"])})</span><br>'
                   f'{_cite_html(c["why"], docs)}</li>' for c in (rep or {}).get("claim_room", []))
    risk_docs = ", ".join(f'<a class="cite" href="{e_(docs[d]["url"])}" target="_blank">{d}</a>'
                          for d in risk.get("docs", []))
    gaps = "".join(f"<li>{e_(g)}</li>" for g in run.gaps) or "<li>none</li>"
    agents = "".join(f"<li>{a}: {v['calls']} calls on {', '.join(v['models'])}</li>"
                     for a, v in summ["by_agent"].items())
    rate = f"{cite['supported']}/{cite['checked']}" if cite["checked"] else "n/a"
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Prior-art check: {e_(plan['topic'])}</title>
<style>{CSS}</style></head><body><main>
<div class="meta">Prior-art check · client {e_(run.client)} · priority date {e_(str(run.cfg.get('priority_date')))}</div>
<h1>{e_(plan['topic'])}</h1>
<div class="card risk"><div class="badge {risk['level']}">{risk['level']} risk</div>
<div><div>{e_(risk['rule'])}.</div><div class="small">{risk_docs}</div>
<div class="strip">{chips}</div><div class="small" style="margin-top:6px">* essential element</div></div></div>
<h2>Summary</h2><div class="card">{_cite_html(rep['summary'], docs) if rep else 'Summary failed.'}</div>
<h2>Prior-art chart</h2><div class="card" style="padding:4px 8px"><table>
<tr><th>Your element</th><th>Closest existing work (quoted)</th></tr>{''.join(rows)}</table></div>
<h2>Where you may still have room <span class="small">for discussion with counsel</span></h2>
<div class="card"><ul>{room or '<li>none</li>'}</ul></div>
<h2>Method and quality</h2><div class="card"><div class="grid">
<div class="stat"><b>{stats.get('read_by_agents', stats['docs'])}</b><span>documents read by agents ({sum(d['kind'] == 'patent' for d in docs.values())} Indian patents)</span></div>
<div class="stat"><b>{stats.get('fulltexts_read', 0)}</b><span>full papers read</span></div>
<div class="stat"><b>{stats.get('loop', {}).get('rounds', 0)}</b><span>search rounds · {len(stats.get('loop', {}).get('followed', []))} citation trails</span></div>
<div class="stat"><b>{stats['queries']}</b><span>queries ({stats['blocked_queries']} blocked by leak check)</span></div>
<div class="stat"><b>{rate}</b><span>matches confirmed by audit ({cite.get('removed', 0)} removed)</span></div>
<div class="stat"><b>{stats['minutes']} min</b><span>{summ['total_calls']} agent calls, {summ['failed_calls']} failed</span></div>
</div><div class="small" style="margin-top:10px"><b>Why the search stopped:</b> {e_(stats.get('loop', {}).get('stop_reason', ''))}</div>
<ul class="small" style="margin-top:14px">{agents}</ul>
<div class="small"><b>Gaps in this run</b></div><ul class="small">{gaps}</ul></div>
<p class="small" style="margin-top:28px">{e_(DISCLAIMER)}</p>
</main></body></html>"""
