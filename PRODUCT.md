# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users
Primary: researchers writing a paper, and students with their advisors checking a thesis or project idea. They want to know whether their idea has already been done before they invest in writing it up or submitting it, and how to position it if it partly has. (Confirmed by the owner, 2026-12-20.)

## Product Purpose
ResearchValidityMultiOrchestratedAgent (CLI `inventcheck`, Claude Code skill `research-validity`) checks an idea against published papers (OpenAlex, open-access full texts) and, optionally, Indian patents (Lens). A swarm of agents reads every document found and produces a report: a novelty-risk rating computed by code, a feature-by-feature evidence chart with verbatim quotes, the issues a reviewer is likely to raise, and how to address them. Success: the reader knows what already exists, what reviewers will object to, and what to do next.

## Positioning
Agents read every retrieved document rather than ranking by keyword similarity; every claim in the report is tied to a verbatim, code-verified quote; the risk rating is a deterministic rule over audited evidence, not an LLM opinion.

## Operating Context
The report is a static HTML file (`report.html`) generated locally under `~/.inventcheck/clients/<name>/runs/<run>/`, opened in a laptop browser, also read on a phone and printed or saved as PDF for an advisor. No server, no JavaScript framework, no external assets.

## Capabilities and Constraints
- Report sections: rating, summary, reviewer issues and fixes (paper-focused), evidence chart, room to differentiate, next steps, method, gaps, disclaimer.
- Fixes are framed for papers (related work to cite, baselines and ablations to add, claims to scope), not patent claim drafting. (Owner choice.)
- Must work offline and print cleanly.

## Evidence on Hand
Real runs exist only locally (git-ignored, private to the owner); `runs/demo.yaml` is a fictional demo. No testimonials or user metrics exist; none may be invented.

## Product Principles
- Evidence first: every statement links to a source and quote.
- Honest about limits: a Low rating is never presented as proof of novelty.
- Actionable: each problem comes with something the reader can do.
- Not legal advice.
