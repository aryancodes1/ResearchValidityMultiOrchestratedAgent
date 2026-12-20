---
name: research-validity
description: Check whether a research idea, invention or paper draft is new. A swarm of agents searches published papers worldwide (OpenAlex) and Indian patents (Lens.org), maps each feature of the idea to the closest prior art with verbatim quotes, tries to break its novelty, audits the evidence, and writes a report with a novelty-risk rating and where there is still room. Use when the user asks "has this been done before?", wants a prior-art or novelty check, a patentability first pass, a related-work search for an idea, or a check before filing a patent in India.
---

# research-validity

The engine is a Python CLI bundled with this plugin. The plugin root is two folders above this skill's base directory (`<base>/../..`). Call it through the launcher:

```bash
"<plugin-root>/scripts/inventcheck" <command>
```

The launcher runs the engine with `uv run --frozen` from the plugin's committed `uv.lock`, so every package is pinned. It needs [uv](https://docs.astral.sh/uv/) and Python 3.10 or later; if uv is missing, the launcher says so, and you should tell the user to install it rather than installing anything yourself. Data lives in `~/.inventcheck` (or `$INVENTCHECK_HOME`).

## What it does
- **Plan:** a fast worker splits the idea into 3–12 features (2–4 marked essential) and writes search queries. The orchestrator (strong model) reviews both.
- **Leak check:** code blocks any query that copies 6 or more consecutive words from the idea, because queries go to public APIs.
- **Search:** OpenAlex for papers, and Lens.org for Indian patents (jurisdiction IN only) when `LENS_API_KEY` is set. Only documents published before the priority date count.
- **Mapping:** one mapper agent per feature finds the closest documents and quotes them. Code rejects invented document IDs and any quote that isn't word for word.
- **Attack and audit:** two "hunter" agents search again from new angles to break novelty, and auditor agents remove matches the source text doesn't support.
- **Risk:** code computes the rating.
  - High: one document shows every essential feature.
  - Medium: up to 3 documents together show them.
  - Low: otherwise.
- **Report:** the orchestrator writes a summary and up to 5 "where you may still have room" directions. Outputs are `report.md`, `report.html`, data JSON files and a run log.

A run takes about 5–10 minutes. Agents read every document the search finds, and the full text of every matched open-access paper, in rounds led by the orchestrator. With the default setup, the agents run through the user's own `claude` login (`claude -p`, no tools), and that usage counts against their Claude plan, about $0.50–1.50 a run.

## Workflow

1. **Get the idea.** Ask for, or use what the user gave:
   - what it is, what problem it solves, and how it works
   - the features they believe are new
   - the priority date. Only earlier prior art counts, and the default is today. If they have filed already, use the filing date.

   If they only give a topic, write a short invention description from it and tell them it is your framing. Ask them to correct it if it's wrong.

2. **Save it outside their repo.** Write it as Markdown to `~/.inventcheck/inputs/<short-name>.md`. The data home holds confidential ideas, so never write into a git repository the user might push.

3. **Check setup once per session.** Run `"<plugin-root>/scripts/inventcheck" doctor`.
   - If it reports no LLM key and no `claude` CLI, tell the user to set one of `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY` or `GROQ_API_KEY` in `~/.inventcheck/.env`. Never ask them to paste keys into the chat.
   - If `OPENALEX_API_KEY` is not set, add `--quick`. Without a key, OpenAlex allows about 100 searches a day per IP, and a full run uses about 60. Suggest the free key from openalex.org.
   - If `LENS_API_KEY` is not set, say that Indian patents will be skipped.

4. **Run it.** Allow up to 20 minutes (`--workers 16` runs more agents at once if the provider's rate limits allow):
   ```bash
   "<plugin-root>/scripts/inventcheck" check --disclosure ~/.inventcheck/inputs/<short-name>.md \
       --priority-date YYYY-MM-DD --client <short-name> [--quick] [--provider openai|gemini|groq]
   ```
   The last line prints the report path: `~/.inventcheck/clients/<client>/runs/<run-id>/report.html`.

5. **Read the report and check it yourself.**
   - Read `report.md` and `data/citecheck.json`. Open two or three of the closest documents' links to confirm they say what the report claims.
   - Then tell the user:
     - the novelty risk and the rule behind it
     - the closest documents, with links
     - which features look new
     - the "room" directions
     - the run's limits: full texts only for open-access papers (see how many were read in the Method section), Indian patents only, and reduced searches if `--quick`
   - Offer to open `report.html`.

6. **Delete on request.** `"<plugin-root>/scripts/inventcheck" purge <client>` deletes every file for that client.

## Rules
- **Not legal advice.** Never call the result a patentability, validity, infringement or freedom-to-operate opinion. It is a search report to take to a registered patent agent or attorney. The report carries a fixed disclaimer, so don't remove it.
- **Don't overstate novelty.** A "Low" risk means this search found nothing close. It does not mean nothing exists. Say so.
- **Only the ID check is enforced by code.** If a run fails with an LLM, quota or authentication error, report it as it happened. Don't paper over it.
- **Keys:** keys live in `.env` files (current folder, `~/.inventcheck/.env`, or the plugin root). Never print, log or commit them.

## Keys (all optional except one way to reach an LLM)
| Variable | Purpose |
|---|---|
| *(none)* | Uses the signed-in `claude` CLI: Opus orchestrator, Haiku workers |
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` / `GEMINI_API_KEY` / `GROQ_API_KEY` | Use that provider instead. `LLM_PROVIDER` forces one. |
| `ORCHESTRATOR_MODEL`, `WORKER_MODEL` | Override model names |
| `OPENALEX_API_KEY` | Full-depth paper search |
| `LENS_API_KEY` | Indian patent search (Lens.org) |
