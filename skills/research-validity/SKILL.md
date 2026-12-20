---
name: research-validity
description: Check whether a research idea, invention or paper draft is new. A swarm of agents reads every paper the search finds (OpenAlex), the full text of every matched open-access paper and, optionally, Indian patents (Lens.org), then reports the closest prior art with verbatim quotes, the objections a peer reviewer is likely to raise with concrete fixes, where the idea still has room, and a novelty-risk rating computed by code. Use when the user asks "has this been done before?", wants a prior-art or novelty check, a related-work search for an idea, reviewer-proofing before submitting a paper, a patentability first pass, or a check before filing a patent in India.
---

# research-validity

The engine is a Python CLI bundled with this plugin. The plugin root is two folders above this skill's base directory (`<base>/../..`). Always call it through the launcher, from any folder:

```bash
"<plugin-root>/scripts/inventcheck" <command>
```

The launcher needs either [uv](https://docs.astral.sh/uv/) (preferred: it runs the pinned `uv.lock` and fetches a suitable Python itself) or Python 3.10+ on the PATH (then it sets up a private environment in `~/.inventcheck/venv` on first run, with the same pinned versions). If it says neither is available, tell the user to install uv and stop; don't install anything yourself.

## What happens in a check
1. **Plan.** A Haiku agent splits the idea into features (E1, E2, …) and marks the 2–4 essential ("core") ones; another writes keyword searches. The Opus orchestrator reviews both. Code blocks any search that copies 6+ consecutive words from the idea, so search engines never see the user's wording.
2. **Search loop, in rounds led by the orchestrator:**
   - **Screeners** read the title and abstract of *every* document found and tag the features it touches.
   - **Element Mappers** compare each feature with its candidates and return the closest matches (disclosed or partial) with a verbatim quote. Code rejects invented document IDs and any quote that isn't word for word.
   - **Deep Readers** read the full text of every matched open-access paper (arXiv or open-access PDF).
   - The **orchestrator** then picks new searches for weak features, citation trails from close papers, and **Prior-Art Hunters** with new angles, or stops when nothing new turns up.
3. **Audit.** Citation Checkers re-check every match on a core feature (and a sample of the rest); unsupported matches are deleted before the rating.
4. **Rating, computed by code:** High = one document shows every core feature; Medium = up to 3 documents together show them; Low = otherwise.
5. **Report.** The orchestrator writes a verdict, the objections a reviewer is likely to raise with fixes (cite and compare, add a baseline or experiment, narrow the claim, reposition, search further), where the idea still has room, and next steps. Code rejects any objection that cites a document not in the audited evidence.

Cost and load: a check makes about 80–120 model calls, a few on Opus, and runs 6 agents at once. Through the `claude` CLI login this counts against the user's Claude plan (roughly what $0.50–1.50 of API use would be); on a Pro plan it can hit usage limits mid-run.

## Workflow

1. **Get the idea.** Ask for, or use what the user gave:
   - what it is, what problem it solves, and how it works
   - the features they believe are new
   - the priority date: only earlier documents count. Default is today; if they have filed or published already, use that date.

   If they only give a topic, write a short description from it, tell them it is your framing, and ask them to correct it.

2. **Save it outside their repo.** Write it as Markdown to `~/.inventcheck/inputs/<short-name>.md`. Ideas are confidential, so never write into a git repository the user might push.

3. **Check setup once per session:** `"<plugin-root>/scripts/inventcheck" doctor`.
   - No LLM key and no `claude` CLI: tell the user to put one of `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY` or `GROQ_API_KEY` in `~/.inventcheck/.env`. Never ask them to paste a key into the chat.
   - `OPENALEX_API_KEY` not set: add `--quick` and suggest the free key from openalex.org. Without one, OpenAlex allows about 100 searches a day per network, and a full check uses about 60.
   - `LENS_API_KEY` not set: say Indian patents will be skipped.

4. **Run it in the background.** A check takes 5–15 minutes (up to 20), longer than a foreground shell command is allowed to run. Start it as a background command (in Claude Code: Bash with `run_in_background: true`) and wait for the completion notice; don't poll it in a loop and don't run it in the foreground.
   ```bash
   "<plugin-root>/scripts/inventcheck" check --disclosure ~/.inventcheck/inputs/<short-name>.md \
       --priority-date YYYY-MM-DD --client <short-name> [--quick] [--provider openai|gemini|groq]
   ```
   Tell the user it has started and roughly how long it takes. Exit codes:
   - `0`: done; the last line is `Done in N min, $X. Report: <path>/report.html`
   - `1`: bad input or setup (the message says what)
   - `2`: search stopped, usually OpenAlex's free daily allowance used up (it checks this before any agent runs, so nothing is spent). Suggest `OPENALEX_API_KEY` or retrying tomorrow.
   - `3`: the LLM failed (quota, login, key). Suggest `doctor`.

   Report a failure as it happened; don't paper over it or retry more than once.

5. **Read the report and check it yourself.** It is in `~/.inventcheck/clients/<client>/runs/<run-id>/`. Read `report.md` (sections: Novelty risk, Summary, What a reviewer is likely to say, Next steps, Prior-art chart, Evidence, Where you may still have room, Method and quality, Gaps in this run). Open two or three of the closest documents' links to confirm they say what the report claims. Then tell the user:
   - the risk level and the rule behind it, in one line
   - the closest documents, with links
   - each reviewer objection with its most useful fix: this is the most actionable part, so don't skip it
   - which features look new, and the room directions
   - next steps
   - the limits, from "Method and quality" and "Gaps in this run": how many full texts were read, paywalled papers judged on abstracts, Indian patents only, fewer searches if `--quick`

   Offer to open `report.html` (it also prints cleanly to PDF).

6. **Delete on request.** `"<plugin-root>/scripts/inventcheck" purge <client>` deletes every file for that project.

## Rules
- **Not legal advice.** Never call the result a patentability, validity, infringement or freedom-to-operate opinion. It is a search report to take to a registered patent agent or attorney. Keep the report's fixed disclaimer.
- **Don't overstate novelty.** Low risk means this search found nothing close, not that nothing exists. Say so.
- **What code enforces:** real document IDs, word-for-word quotes, the query leak check, objections citing only audited evidence, and the rating rule. Everything else (relevance, which feature a passage shows, how strong an objection is) is agent judgement; check the closest matches yourself.
- **Keys** go in `~/.inventcheck/.env` (or the user's environment). Not in the plugin folder: it is replaced on every update. Never print, log or commit keys.

## Keys (all optional except one way to reach an LLM)
| Variable | Purpose |
|---|---|
| *(none)* | Uses the signed-in `claude` CLI: Opus orchestrator, Haiku workers |
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` / `GEMINI_API_KEY` / `GROQ_API_KEY` | Use that provider instead. `LLM_PROVIDER` forces one. |
| `ORCHESTRATOR_MODEL`, `WORKER_MODEL` | Override model names |
| `OPENALEX_API_KEY` | Full-depth paper search (free) |
| `LENS_API_KEY` | Indian patent search (Lens.org) |
