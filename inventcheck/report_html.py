"""report.html: the check set as a manuscript under review.

Your idea is the reading column, feature by feature; the prior art sits beside it as numbered,
quoted references; the reviewer's likely objections are the proof marks, each one carrying its
fixes. One self-contained file: fonts are embedded, nothing is fetched, and it prints cleanly.
"""
from __future__ import annotations

import base64
import html
import os
import re

from .render import DISCLAIMER, FIX, FONT_DIR, PLAIN

E = html.escape
CITE = re.compile(r"(?:\[(?:oa|in):[^\]\s]+\]\s*)+")
ONE = re.compile(r"\[((?:oa|in):[^\]\s]+)\]")


def _fonts() -> str:
    faces = [("Source Serif 4", "source-serif-4-latin.woff2", "normal", "200 900"),
             ("Source Serif 4", "source-serif-4-italic-latin.woff2", "italic", "200 900"),
             ("Public Sans", "public-sans-latin.woff2", "normal", "100 900")]
    out = []
    for fam, fn, style, weight in faces:
        path = os.path.join(FONT_DIR, fn)
        if not os.path.exists(path):
            continue
        b64 = base64.b64encode(open(path, "rb").read()).decode()
        out.append(f"@font-face{{font-family:'{fam}';font-style:{style};font-weight:{weight};font-display:swap;"
                   f"src:url(data:font/woff2;base64,{b64}) format('woff2')}}")
    return "\n".join(out)


def _mark(level: str, size: int = 12) -> str:
    """Match level as a mark, not a hue: filled = published, half = partly, open = nothing found."""
    r = size / 2 - 1
    c = size / 2
    ring = f'<circle cx="{c}" cy="{c}" r="{r}" fill="none" stroke="currentColor" stroke-width="1.4"/>'
    fill = {"disclosed": f'<circle cx="{c}" cy="{c}" r="{r}" fill="currentColor"/>',
            "partial": f'<path d="M{c} {c - r} A{r} {r} 0 0 0 {c} {c + r} Z" fill="currentColor"/>'}.get(level, "")
    return (f'<svg class="mark {level}" width="{size}" height="{size}" viewBox="0 0 {size} {size}" '
            f'aria-hidden="true">{ring}{fill}</svg>')


def _risk_scale(level: str) -> str:
    n = {"Low": 1, "Medium": 2, "High": 3}.get(level, 0)
    bars = "".join(f'<rect x="{i * 7}" y="{12 - 4 * (i + 1)}" width="5" height="{4 * (i + 1)}" rx="1" '
                   f'class="{"on" if i < n else "off"}"/>' for i in range(3))
    return f'<svg class="scale" width="19" height="12" viewBox="0 0 19 12" aria-hidden="true">{bars}</svg>'


class Refs:
    """Scholarly apparatus: every cited document gets one number, used everywhere."""

    def __init__(self, docs: dict):
        self.docs, self.num = docs, {}

    def n(self, d: str) -> int:
        if d not in self.num:
            self.num[d] = len(self.num) + 1
        return self.num[d]

    def link(self, d: str) -> str:
        if d not in self.docs:
            return ""
        k = self.n(d)
        t = E(self.docs[d]["title"])
        return f'<a class="ref" href="#r{k}" title="{t}">{k}</a>'

    def text(self, s: str) -> str:
        """Escape prose and turn [doc_id][doc_id] runs into one [1, 4] citation."""
        out, last = [], 0
        for m in CITE.finditer(s):
            before = E(s[last:m.start()]).rstrip()
            out.append(before)
            links = [x for x in (self.link(d) for d in ONE.findall(m.group(0))) if x]
            pad = "" if (not before or before.endswith("(")) else "\u2009"
            out.append(f'{pad}<span class="cite">{"".join(links)}</span> ' if links else " ")
            last = m.end()
        out.append(E(s[last:]))
        return re.sub(r"</span> ([.,;:)])", r"</span>\1", "".join(out)).strip()


def html_report(run, plan, els, chart, docs, risk, cite, rep, stats, summ) -> str:
    refs = Refs(docs)
    # number references in reading order: issues first, then the evidence
    for it in (rep or {}).get("issues", []):
        for d in ONE.findall(it["why"] + " ".join(f["action"] for f in it["fixes"])) + it["docs"]:
            if d in docs:
                refs.n(d)
    for e in els:
        for h in chart.get(e["element_id"], []):
            refs.n(h["doc_id"])

    def best(eid):
        hs = chart.get(eid, [])
        return hs[0]["match"] if hs else "not_found"

    level = risk["level"]
    nd = len(risk.get("docs", []))
    rule = {"High": "One paper already covers every core feature.",
            "Medium": (f"{'One paper covers' if nd == 1 else f'{nd} papers together cover'} every core feature, "
                       "at least in part."),
            "Low": "No combination of up to three papers covers every core feature."}.get(level, risk["rule"])
    risk_refs = "".join(refs.link(d) for d in risk.get("docs", []))
    loop = stats.get("loop", {})
    patents = sum(d["kind"] == "patent" for d in docs.values())

    # ---- features at a glance -------------------------------------------
    glance = "".join(
        f'<li><span class="lvl">{_mark(best(e["element_id"]))}</span>'
        f'<span class="eid">{e["element_id"]}</span>'
        f'<span class="ftext">{E(e["text"])}</span>'
        f'<span class="core">{"<em class=ess>core</em>" if e["essential"] else ""}</span></li>' for e in els)

    # ---- reviewer issues -----------------------------------------------
    issues = []
    for i, it in enumerate((rep or {}).get("issues", []), 1):
        fixes = "".join(f'<li><span class="kind">{FIX[f["kind"]]}</span> {refs.text(f["action"])}</li>'
                        for f in it["fixes"])
        papers = "".join(x for x in (refs.link(d) for d in it["docs"]) if x)
        issues.append(f"""
<article class="issue {it['severity']}" id="issue-{i}">
  <div class="gutter"><span class="pmark">{i}</span></div>
  <div class="body">
    <h3>{E(it['title'])}</h3>
    <p class="tags"><span class="sev">{it['severity'].capitalize()}</span>
      <span>Features {', '.join(E(x) for x in it['elements'])}</span>
      {f'<span>Papers <span class="cite">{papers}</span></span>' if papers else ''}</p>
    <blockquote class="objection"><p>{E(it['objection'])}</p></blockquote>
    <p class="why">{refs.text(it['why'])}</p>
  </div>
  <aside class="fixes" aria-label="How to address issue {i}"><h4>How to address it</h4><ol>{fixes}</ol></aside>
</article>""")

    # ---- evidence, feature by feature ---------------------------------
    def hit(h):
        d = docs[h["doc_id"]]
        k = refs.n(h["doc_id"])
        who = ", ".join(d.get("institutions", [])[:1]) or d.get("venue") or ""
        tags = []
        if h.get("source") == "full text":
            tags.append('<span class="tag">Read in full</span>')
        if h.get("by") == "hunter":
            tags.append('<span class="tag">Found by a hunter</span>')
        if d["kind"] == "patent":
            tags.append('<span class="tag">Indian patent</span>')
        return f"""<div class="hit">
  <p class="hhead"><a class="ref" href="#r{k}">{k}</a>{_mark(h['match'], 11)}<span class="hlvl">{PLAIN[h['match']]}</span>{''.join(tags)}</p>
  <p class="htitle"><a href="{E(d['url'])}" target="_blank" rel="noopener">{E(d['title'])}</a>
    <span class="hmeta">{d.get('year') or ''}{' · ' + E(who) if who else ''}</span></p>
  <blockquote class="quote"><p>{E(h['quote'])}</p></blockquote>
  {f'<p class="lacks"><span>{"Note" if h["match"] == "disclosed" else "Gap"}</span> {E(h["difference"])}</p>' if h["difference"].strip() else ''}
</div>"""

    rows = []
    for e in els:
        hs = chart.get(e["element_id"], [])
        if hs:
            first = hit(hs[0])
            more = (f'<details><summary>{len(hs[1:4])} more {"paper" if len(hs[1:4]) == 1 else "papers"}</summary>'
                    f'{"".join(hit(h) for h in hs[1:4])}</details>') if len(hs) > 1 else ""
            right = first + more
        else:
            right = '<p class="none">Nothing found for this feature in what was searched.</p>'
        rows.append(f"""<section class="feature" id="{E(e['element_id'])}">
  <div class="fcell"><p class="fid">{_mark(best(e['element_id']), 14)}<span>{e['element_id']}</span>{'<em class="ess">core</em>' if e['essential'] else ''}</p>
    <p class="ftxt">{E(e['text'])}</p><p class="fplain">{PLAIN[best(e['element_id'])]}</p></div>
  <div class="hits">{right}</div>
</section>""")

    room = "".join(f'<li><p class="rdir">{E(c["direction"])} <span class="rels">{", ".join(E(x) for x in c["elements"])}</span></p>'
                   f'<p>{refs.text(c["why"])}</p></li>' for c in (rep or {}).get("claim_room", []))
    steps = "".join(f"<li>{refs.text(x)}</li>" for x in (rep or {}).get("next_steps", []))

    reflist = "".join(
        f'<li id="r{k}"><span class="rk">{k}</span><span>{E(docs[d]["title"])}. '
        f'{docs[d].get("year") or ""}{". " + E(docs[d].get("venue") or "") if docs[d].get("venue") else ""}. '
        f'<a href="{E(docs[d]["url"])}" target="_blank" rel="noopener">{E(docs[d]["url"])}</a></span></li>'
        for d, k in sorted(refs.num.items(), key=lambda x: x[1]))

    gaps = "".join(f"<li>{E(g)}</li>" for g in run.gaps)
    reason = re.sub(r"^orchestrator:\s*", "", loop.get("stop_reason", "n/a"))
    reason = reason[:1].upper() + reason[1:]
    stop = re.sub(r"(?:oa:)?\b(W\d{6,})\b", lambda m: f"[oa:{m.group(1)}]", reason)
    offline = bool(run.cfg.get("offline"))
    searched = ("This run reused documents collected by an earlier search; no new searches were made. "
                if offline else f"Agents ran {stats['queries']} searches over {loop.get('rounds', 0)} rounds, "
                f"followed {len(loop.get('followed', []))} citation trails and sent "
                f"{len(loop.get('hunters', []))} hunters after new angles. ")
    gaps = "".join(f"<li>{E(g)}</li>" for g in run.gaps if not (offline and g.startswith(("offline mode", "some searches", "citation trails were not"))))
    stop = refs.text(stop)
    agents = "".join(f"<li>{E(a)}: {v['calls']} calls ({E(', '.join(v['models']))})</li>"
                     for a, v in summ["by_agent"].items())
    rate = f"{cite['supported']} of {cite['checked']}" if cite["checked"] else "none"
    verdict = refs.text(rep["verdict"]) if rep else "The summary could not be written for this run."
    summary = refs.text(rep["summary"]) if rep else ""

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Novelty check: {E(plan['topic'])}</title>
<style>{_fonts()}
{CSS}</style></head>
<body>
<header class="running"><span>Novelty check</span><span class="rh-risk risk-{level}">{_risk_scale(level)}{level} risk</span><span>Prior art up to {E(str(run.cfg.get('priority_date')))}</span></header>
<main>
<header class="title">
  <div class="tmain">
    <h1>{E(plan['topic'])}</h1>
    <p class="verdict"><strong class="rw risk-{level}">{level} risk.</strong> {verdict}</p>
    <div class="exists"><h2 id="h-sum">What already exists</h2><p>{summary}</p></div>
    <p class="basis">Agents read all {stats.get('read_by_agents', stats['docs'])} documents found{f', including {patents} Indian patents' if patents else ''}, and the full text of {stats.get('fulltexts_read', 0)} papers. This can still miss work, so treat it as a starting point for your related-work section.</p>
  </div>
  <aside class="tside" aria-labelledby="h-glance">
    <p class="rule"><strong class="risk-{level}">Why {level.lower()}:</strong> {E(rule)} {f'<span class="cite">{risk_refs}</span>' if risk_refs else ''}</p>
    <h2 id="h-glance">Your idea, feature by feature</h2>
    <ul class="glance">{glance}</ul>
    <p class="legend">{_mark('disclosed')} Already published {_mark('partial')} Partly {_mark('not_found')} Nothing found<br><em class="ess">core</em> features decide the rating</p>
  </aside>
</header>

<section class="issues" aria-labelledby="h-iss">
  <h2 id="h-iss">What a reviewer is likely to say</h2>
  <p class="lede">The objections this prior art invites, most serious first, and how to answer each one in the paper.</p>
  {''.join(issues) or '<p>No issues were written for this run.</p>'}
</section>

<div class="pair">
<section class="room prose" aria-labelledby="h-room"><h2 id="h-room">Where your paper can stand out</h2><ul>{room or '<li>None identified.</li>'}</ul></section>
<section class="steps prose" aria-labelledby="h-steps"><h2 id="h-steps">Next steps</h2><ol>{steps or '<li>None.</li>'}</ol></section>
</div>

<section class="evidence" aria-labelledby="h-ev">
  <h2 id="h-ev">The evidence</h2>
  <p class="lede">For each feature, the closest work found, quoted word for word. Every quote was checked against its source by code; matches the auditor rejected were removed.</p>
  {''.join(rows)}
</section>

<section class="method prose" aria-labelledby="h-meth">
  <h2 id="h-meth">How this check was done</h2>
  <p>The idea was split into {len(els)} features, {sum(e['essential'] for e in els)} of them core. {searched}The agents worked in {loop.get('rounds', 0)} rounds. Every one of the {stats.get('read_by_agents', stats['docs'])} documents found was read by an agent, and {stats.get('fulltexts_read', 0)} papers were read in full. An auditor confirmed {rate} matches and removed {cite.get('removed', 0)}. The rating comes from a fixed rule in code, not from an AI.</p>
  <p><strong>Why the agents stopped:</strong> {stop}</p>
  {f'<div class="gaps"><h3>Gaps in this run</h3><ul>{gaps}</ul></div>' if gaps else ''}
  <details><summary>Run details</summary>
    <p>{summ['total_calls']} agent calls ({summ['failed_calls']} failed) on {E(summ['provider'])}, {stats['minutes']} minutes, about ${summ['total_cost_usd']}. {stats['blocked_queries']} queries were blocked for copying your wording.</p>
    <ul>{agents}</ul>
  </details>
</section>

<section class="references" aria-labelledby="h-ref"><h2 id="h-ref">References</h2><ol>{reflist}</ol></section>

<footer><p>{E(DISCLAIMER)}</p></footer>
</main>
<script>
addEventListener('beforeprint',()=>document.querySelectorAll('details:not([open])').forEach(d=>{{d.open=true;d.dataset.p=1}}));
addEventListener('afterprint',()=>document.querySelectorAll('details[data-p]').forEach(d=>{{d.open=false;delete d.dataset.p}}));
</script>
</body></html>"""


CSS = """
:root{
  --paper:#fbfbf8;--paper-2:#f1f2ee;--ink:#1a1c20;--ink-2:#454a52;--ink-3:#6b717b;--rule:#dcded8;
  --proof:#b3122d;--proof-tint:#fbe9ec;--pencil:#2f5e86;--pencil-tint:#e8eff6;
  --serif:'Source Serif 4',Georgia,serif;--sans:'Public Sans',system-ui,sans-serif;
  --measure:68ch;--wide:76rem;
}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--paper);color:var(--ink);font:400 1.0625rem/1.6 var(--serif);
  font-optical-sizing:auto;text-rendering:optimizeLegibility}
::selection{background:var(--proof-tint);color:var(--ink)}
a{color:var(--pencil);text-decoration-thickness:1px;text-underline-offset:.18em}
a:hover{text-decoration-thickness:2px}
:focus-visible{outline:2px solid var(--pencil);outline-offset:3px;border-radius:2px}
main{max-width:var(--wide);margin:0 auto;padding:0 2rem 5rem}
.running{display:flex;justify-content:space-between;align-items:center;gap:1rem;max-width:var(--wide);margin:0 auto;
  padding:1rem 2rem;font:500 .8125rem/1.3 var(--sans);color:var(--ink-3);border-bottom:1px solid var(--rule)}
h1,h2,h3,h4{font-family:var(--serif);font-weight:600;letter-spacing:-.015em;text-wrap:balance}
h2{font-size:1.625rem;line-height:1.2;margin:4rem 0 .75rem}
.issues > h2{margin-top:3rem}
h3{font-size:1.25rem;line-height:1.3;margin:0 0 .5rem}
h4{font:600 .8125rem/1.3 var(--sans);margin:0 0 .5rem;color:var(--ink-2)}
.prose p,.prose li,.lede{max-width:var(--measure)}
.lede{color:var(--ink-2);margin:0 0 2rem}

.rh-risk{display:flex;align-items:center;gap:.4rem;font-weight:700;color:var(--proof)}
.rh-risk.risk-Low{color:var(--pencil)}
/* title: the idea in the column, the rating and feature map in the margin */
.title{display:grid;grid-template-columns:minmax(0,1fr) minmax(19rem,25rem);gap:2rem 4.5rem;
  padding:3rem 0 2.5rem;border-bottom:1px solid var(--rule)}
.verdict .rw{color:var(--proof);font-weight:600}.rw.risk-Low{color:var(--pencil)}
.exists{max-width:62ch;margin:0 0 1.25rem}
.exists h2{font:700 .8125rem/1.3 var(--sans);letter-spacing:0;color:var(--ink-2);margin:0 0 .35rem}
.exists p{margin:0;font-size:1rem;line-height:1.6}
h1{font-size:clamp(1.75rem,1.2rem + 2vw,2.75rem);line-height:1.12;margin:0 0 1.25rem;max-width:22ch}
.verdict{font-size:1.5rem;line-height:1.4;max-width:34ch;margin:0 0 1.5rem}
.basis{font-size:.9375rem;color:var(--ink-3);max-width:52ch;margin:0}
.tside{padding-top:.5rem}
.tside h2{font:700 .8125rem/1.3 var(--sans);letter-spacing:0;color:var(--ink-2);margin:1.75rem 0 .25rem}
.risk{display:flex;align-items:center;gap:.6rem;margin:0 0 .4rem;font-family:var(--sans)}
.risk strong{font-weight:700;font-size:1.375rem;letter-spacing:-.01em}
.risk-High strong,.risk-Medium strong{color:var(--proof)}
.risk-Low strong{color:var(--pencil)}
.scale{width:24px;height:16px}.scale .on{fill:var(--proof)}.risk-Low .scale .on{fill:var(--pencil)}.scale .off{fill:var(--rule)}
.rule{font:400 .9375rem/1.5 var(--sans);color:var(--ink-2);margin:0}
.rule strong{color:var(--proof)}.rule strong.risk-Low{color:var(--pencil)}
ul.glance{list-style:none;margin:0;padding:0}
.glance li{display:grid;grid-template-columns:.9rem 2rem 1fr auto;gap:0 .45rem;align-items:baseline;
  padding:.45rem 0;border-top:1px solid var(--rule)}
.glance .lvl{color:var(--proof)}.glance .eid{font:700 .75rem var(--sans);color:var(--ink-2)}
.glance .ftext{font:400 .8125rem/1.4 var(--sans);color:var(--ink);display:-webkit-box;-webkit-line-clamp:2;
  -webkit-box-orient:vertical;overflow:hidden}
.glance .core em.ess{margin-left:0}
.mark{vertical-align:-1px;flex:none}
.mark.disclosed,.mark.partial{color:var(--proof)}.mark.not_found{color:var(--ink-3)}
.legend{font:400 .75rem/1.8 var(--sans);color:var(--ink-3);margin:.6rem 0 0;padding-top:.5rem;border-top:1px solid var(--rule)}
.legend .mark{margin:0 .2rem 0 .5rem}.legend .mark:first-child{margin-left:0}
em.ess{font:600 .6875rem var(--sans);font-style:normal;color:var(--proof);border:1px solid currentColor;
  border-radius:3px;padding:0 .3rem;margin-left:.4rem;vertical-align:1px}
.glance em.ess{font-size:.6875rem;margin-left:.3rem}

/* citations */
.cite{white-space:nowrap}
a.ref + a.ref{margin-left:.2rem}
a.ref{display:inline-block;min-width:1.35em;text-align:center;font:600 .6875rem/1.5 var(--sans);text-decoration:none;
  color:var(--pencil);background:var(--pencil-tint);border-radius:3px;padding:0 .25rem;vertical-align:.12em;
  font-variant-numeric:tabular-nums}
a.ref:hover{background:var(--pencil);color:var(--paper)}

/* issues: proof marks in the gutter, each leading to its fixes */
.issue{display:grid;grid-template-columns:3.5rem minmax(0,40rem) minmax(16rem,1fr);gap:0 1.25rem;margin:0 0 3.5rem}
.issue .body,.issue .fixes li{break-inside:avoid}
.issue .fixes{margin-left:2.25rem;padding-top:.3rem}
.issue .fixes h4{position:relative}
.issue .fixes h4::before{content:"";position:absolute;right:calc(100% + .6rem);top:.55em;width:3rem;height:1px;background:var(--proof);opacity:.5}
.gutter{position:relative;display:flex;justify-content:center}
.gutter::after{content:"";position:absolute;top:2.6rem;bottom:.5rem;width:1px;background:var(--proof);opacity:.45}
.pmark{display:grid;place-items:center;width:2.25rem;height:2.25rem;border:1.5px solid var(--proof);border-radius:50%;
  font:700 1rem var(--sans);color:var(--proof);background:var(--paper);font-variant-numeric:tabular-nums}
.issue.minor .pmark{border-style:dashed}
.tags{display:flex;flex-wrap:wrap;gap:.25rem 1rem;font:500 .8125rem var(--sans);color:var(--ink-3);margin:0 0 1rem}
.sev{font-weight:700;color:var(--proof)}.minor .sev{color:var(--ink-2)}
.objection{margin:0 0 1rem;padding:0 0 0 1.4rem;position:relative}
.objection::before{content:"“";position:absolute;left:0;top:-.35rem;font:600 2.4rem/1 var(--serif);color:var(--proof)}
.objection p{margin:0;font-style:italic;font-size:1.125rem;line-height:1.5;color:var(--ink)}
.objection p::after{content:"”"}
.why{margin:0 0 1.25rem;color:var(--ink)}
.fixes h4{color:var(--proof);margin-bottom:.6rem}
.fixes ol{margin:0;padding:0;list-style:none}
.fixes li{padding:.7rem 0;border-top:1px solid var(--rule);font-size:.9688rem;line-height:1.5}
.fixes li:first-child{border-top:1px solid var(--proof)}
.kind{display:block;font:700 .75rem var(--sans);color:var(--proof);margin-bottom:.1rem}

/* room and steps */
.pair{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:0 4.5rem}
.room ul{padding-left:1.1rem}.room li{margin-bottom:1rem}.room li::marker{color:var(--pencil)}
.rdir{font-weight:600;margin:0 0 .2rem}.rels{font:500 .75rem var(--sans);color:var(--ink-3);margin-left:.3rem}
.room li p{margin:0}
.steps ol{padding-left:1.6rem}.steps li{margin-bottom:.6rem;padding-left:.3rem}
.steps li::marker{font:700 .9375rem var(--sans);color:var(--proof)}

/* evidence: your feature in the column, the prior art in the margin */
.feature{display:grid;grid-template-columns:minmax(13rem,20rem) minmax(0,1fr);gap:1rem 3rem;
  padding:1.75rem 0;border-top:1px solid var(--rule)}
.fcell{position:sticky;top:1rem;align-self:start}
.fid{display:flex;align-items:center;gap:.45rem;font:700 .875rem var(--sans);margin:0 0 .35rem}
.ftxt{margin:0 0 .35rem;font-size:1.0625rem;line-height:1.45}
.fplain{font:500 .75rem var(--sans);color:var(--ink-3);margin:0}
.hits{min-width:0}
.hit{padding:0 0 1.25rem}
.hit + .hit,details .hit{padding-top:1.25rem;border-top:1px dashed var(--rule)}
.hhead{display:flex;align-items:center;flex-wrap:wrap;gap:.45rem;margin:0 0 .35rem;font:500 .75rem var(--sans);color:var(--ink-3)}
.hlvl{color:var(--ink-2);font-weight:600}
.tag{border:1px solid var(--rule);border-radius:3px;padding:0 .35rem;color:var(--ink-2)}
.htitle{margin:0 0 .5rem;font-weight:600;line-height:1.35;max-width:var(--measure)}
.htitle a{color:var(--ink)}.htitle a:hover{color:var(--pencil)}
.hmeta{display:block;font:400 .8125rem var(--sans);color:var(--ink-3);margin-top:.15rem}
.quote{margin:0 0 .5rem;padding:0 0 0 1rem;position:relative}
.quote::before{content:"";position:absolute;left:0;top:.35em;bottom:.35em;width:2px;background:var(--pencil);opacity:.5}
.quote p{margin:0;font-style:italic;color:var(--ink-2);max-width:var(--measure)}
.lacks{margin:0;font-size:.9375rem;color:var(--ink-2);max-width:var(--measure)}
.lacks span{font:700 .75rem var(--sans);color:var(--ink-3);margin-right:.3rem}
.none{font-style:italic;color:var(--ink-3);margin:0}
details summary{cursor:pointer;font:600 .8125rem var(--sans);color:var(--pencil);padding:.25rem 0;list-style-position:inside}
details[open] summary{margin-bottom:.25rem}

/* method, references, footer */
.method p{color:var(--ink-2)}
.gaps{margin:1.5rem 0;padding:1rem 1.25rem;background:var(--paper-2);border-radius:6px;max-width:var(--measure)}
.gaps h3{font:700 .8125rem var(--sans);margin:0 0 .4rem}.gaps ul{margin:0;padding-left:1.1rem;font-size:.9375rem}
.method details{max-width:var(--measure);font-size:.9375rem;color:var(--ink-2)}
.references ol{list-style:none;padding:0;margin:0;font-size:.875rem;line-height:1.5}
.references li{display:grid;grid-template-columns:2.25rem 1fr;padding:.35rem 0;border-top:1px solid var(--rule)}
.references li:target{background:var(--pencil-tint)}
.rk{font:600 .75rem var(--sans);color:var(--pencil);font-variant-numeric:tabular-nums;padding-top:.15rem}
.references a{word-break:break-all;font-family:var(--sans);font-size:.8125rem}
footer{margin-top:4rem;padding-top:1.25rem;border-top:1px solid var(--rule);font:400 .8125rem/1.6 var(--sans);color:var(--ink-3)}
footer p{max-width:var(--measure)}

@media (max-width:1100px){
  .issue{grid-template-columns:3.5rem minmax(0,var(--measure))}
  .issue .fixes{grid-column:2;margin:.25rem 0 0;padding-top:0}
  .issue .fixes h4::before{display:none}
  .title{grid-template-columns:1fr}
  .tside{max-width:var(--measure)}
  .pair{grid-template-columns:1fr}
}
@media (max-width:760px){
  main,.running{padding-left:1.25rem;padding-right:1.25rem}
  .running span:last-child{text-align:right}
  .title{padding-top:2.25rem}
  .verdict{font-size:1.25rem}
  h2{margin-top:3.25rem;font-size:1.375rem}
  .issue{grid-template-columns:2.25rem minmax(0,1fr);gap:0 .9rem}
  .pmark{width:1.85rem;height:1.85rem;font-size:.875rem}
  .gutter::after{top:2.2rem}
  .issue .fixes{grid-column:2}
  .feature{grid-template-columns:1fr;gap:1rem}
  .fcell{position:static}
  .glance .ftext{-webkit-line-clamp:3}
  .rh-risk{display:none}
}
@media print{
  @page{margin:16mm 15mm}
  body{background:#fff;font-size:10pt;line-height:1.5}
  .title{padding:2mm 0 6mm}
  .glance .ftext{display:block;-webkit-line-clamp:unset;overflow:visible}
  .issue{margin-bottom:7mm}
  .feature{padding:5mm 0}
  .hit{padding-bottom:3mm}
  .running{border:0;padding:0 0 4mm}
  main{padding:0;max-width:none}
  h2{margin-top:8mm;break-after:avoid}
  .hit,.feature .fcell{break-inside:avoid}
  a.ref::before{content:"["}a.ref::after{content:"]"}
  .fcell{position:static}
  .objection{background:none;border:1px solid var(--proof)}
  a{color:var(--ink);text-decoration:none}
  a.ref{background:none;padding:0;min-width:0;font-weight:600;color:var(--ink)}
  details summary{display:none}
  ::details-content{content-visibility:visible;display:block}
}
"""
