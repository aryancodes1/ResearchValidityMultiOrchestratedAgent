"""Outputs: report.md, report.html, data/*.json (OUT-2..OUT-5, OUT-9)."""
from __future__ import annotations

import html
import json
import os
import re

DISCLAIMER = (  # OUT-9: fixed in code
    "This is an automated prior-art search report, not legal advice. It is not an opinion on "
    "patentability, validity, infringement or freedom to operate. Agents read the titles and abstracts "
    "of every document found and the full text of some open-access papers; when enabled, Indian patents "
    "only, and no other patent offices. It can miss relevant prior art, so a low rating is not proof "
    "that an idea is new. Discuss any filing decision with a registered patent attorney."
)
LABEL = {"disclosed": "Disclosed", "partial": "Partial", "not_found": "Not found"}
PLAIN = {"disclosed": "Already published", "partial": "Partly published", "not_found": "Nothing found"}
FIX = {"cite_and_compare": "Cite and compare", "add_baseline": "Add a baseline", "add_experiment": "Add an experiment",
       "narrow_claim": "Narrow the claim", "reposition": "Reframe", "search_further": "Search further"}
FONT_DIR = os.path.join(os.path.dirname(__file__), "fonts")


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
        from .report_html import html_report
        f.write(html_report(run, plan, els, chart, docs, risk, cite, rep, stats, summ))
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
    if rep:
        L += ["", f"**{rep['verdict']}**"]
    L += ["", "## Summary", "", _cite_md(rep["summary"], docs) if rep else "_Orchestrator summary failed._", ""]
    if rep:
        L += ["## What a reviewer is likely to say", ""]
        for i, it in enumerate(rep["issues"], 1):
            L += [f"### {i}. {it['title']} ({it['severity']}; {', '.join(it['elements'])})", "",
                  f"> {it['objection']}", "", _cite_md(it["why"], docs), "", "How to address it:"]
            L += [f"- *{FIX[f['kind']]}:* {_cite_md(f['action'], docs)}" for f in it["fixes"]]
            L.append("")
        L += ["## Next steps", ""] + [f"{i}. {_cite_md(x, docs)}" for i, x in enumerate(rep["next_steps"], 1)] + [""]
    L += [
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


