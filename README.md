# ResearchValidityMultiOrchestratedAgent

**Has my idea been done before?** This is a Claude Code plugin and skill. A swarm of AI agents checks a research idea, invention or paper draft against published **papers** worldwide (OpenAlex) and **Indian patents** (Lens.org). It returns:
- a novelty-risk rating, computed by code
- a feature-by-feature prior-art chart with verbatim quotes
- "where you may still have room" directions

> A research aid, not legal advice. Take the report to a registered patent agent or attorney before you file.

## Install as a Claude Code skill
In Claude Code (2.1.275 or later):
```
/plugin install research-validity --marketplace aryancodes1/ResearchValidityMultiOrchestratedAgent
```
On older versions:
```
/plugin marketplace add aryancodes1/ResearchValidityMultiOrchestratedAgent
/plugin install research-validity@research-validity-swarm
```
Then ask Claude: *"Has this been done before? <your idea>"* or *"Run a prior-art check on this invention for India."*

**What you need:**
- **Claude Code and Python 3.9+.** On first use the skill sets up its own Python environment in `~/.inventcheck/venv`.
- **No API key for the agents.** By default they run through your own `claude` login: an Opus orchestrator and Haiku workers, about 5–10 minutes and $0.50–1.50 of usage per check (agents read every document found).
- **Optional keys** go in `~/.inventcheck/.env`. See [Which keys do I need?](#which-keys-do-i-need) and `.env.example`.
  - A free `OPENALEX_API_KEY` is strongly recommended. Without it, OpenAlex allows about 100 searches a day per IP, and a full check uses about 60.
  - `LENS_API_KEY` turns on Indian patent search.

Your ideas and reports stay on your machine in `~/.inventcheck/` (or `$INVENTCHECK_HOME`). Search APIs receive only short generated queries, never your text: code blocks any query that copies 6 or more words from it. `inventcheck purge <name>` deletes a project's files.

## Use from the command line
```bash
scripts/inventcheck doctor                                   # which keys and providers are set up
scripts/inventcheck check --disclosure my-idea.md --priority-date 2026-12-19 [--quick] [--provider groq] [--workers 16]
scripts/inventcheck check --config runs/demo.yaml            # fictional demo invention
scripts/inventcheck purge my-idea                            # delete every file of that project
```
Reports are written to `~/.inventcheck/clients/<name>/runs/<run>/report.html` (and `report.md` and `data/`).

## Which keys do I need?

Put keys in `~/.inventcheck/.env` (copy `.env.example`). Never commit that file or paste keys into a chat. Run `scripts/inventcheck doctor` to see what is set up.

### By kind of analysis
| What you want to check | Keys needed | What you get without the optional ones |
|---|---|---|
| **Quick try-out** (one idea, papers only) | **None.** Uses your Claude Code login. | Works. Add `--quick`: about 27 searches, which fits OpenAlex's free no-key allowance (about 100 searches a day per IP). |
| **Full paper / literature check** (ML, CS, physics, biology: fields that publish mainly in journals and arXiv) | `OPENALEX_API_KEY` (free) | Without it, a full check (about 60 searches) runs only about 1.5 times a day, and the run stops with a clear message when the allowance is used up. |
| **Indian patent check** (before filing in India, or checking an idea against Indian patents) | `OPENALEX_API_KEY` + `LENS_API_KEY` | Without the Lens key, patents are skipped and the report covers papers only. |
| **Patent-heavy fields** (batteries, materials, devices, mechanical, chemistry) | `OPENALEX_API_KEY` + `LENS_API_KEY` | Without Lens, paper-only coverage is thin in these fields. In our benchmark of 80 battery patents, only 5% of what examiners cited were papers. |
| **Several checks a day, or a service for other people** | `OPENALEX_API_KEY` + `LENS_API_KEY` + one LLM API key (`ANTHROPIC_API_KEY` recommended) | Your `claude` login works, but it counts against your plan and can expire mid-run. For confidential client inventions, use an API key on a zero-data-retention agreement. |
| **Use a different LLM** (cost or preference) | `OPENAI_API_KEY`, `GEMINI_API_KEY` or `GROQ_API_KEY` | Default is Claude: Opus orchestrator, Haiku workers. |

### Where to get each key
| Key | Get it from | Cost | Notes |
|---|---|---|---|
| `OPENALEX_API_KEY` | openalex.org (create an account, then API key) | Free | Paper search. Strongly recommended for any real use. |
| `LENS_API_KEY` | lens.org (create an account, then request Patent API access) | Free for non-commercial use, paid plan for commercial | Indian patents only (jurisdiction IN). Approval can take a few days. |
| `ANTHROPIC_API_KEY` | console.anthropic.com | Pay per use | Optional: without it, your Claude Code login is used |
| `OPENAI_API_KEY` | platform.openai.com | Pay per use | Optional alternative LLM |
| `GEMINI_API_KEY` | aistudio.google.com | Free tier, then pay per use | Optional alternative LLM |
| `GROQ_API_KEY` | console.groq.com | Free tier, then pay per use | Optional alternative LLM, fast but smaller models |

**Not needed:** USPTO, EPO or IP India keys. Patent search is India-only, through Lens. IP India's own search (InPASS) has no API.

### All variables
| Variable | For | Notes |
|---|---|---|
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` / `GEMINI_API_KEY` / `GROQ_API_KEY` | LLM agents | Set one. With none set, the signed-in `claude` CLI is used. |
| `LLM_PROVIDER` | Force a provider | `anthropic`, `openai`, `gemini` or `groq`. Optional: otherwise the first key found, in that order. |
| `ORCHESTRATOR_MODEL`, `WORKER_MODEL` | Override model names | Also settable per run as `orchestrator_model` / `worker_model` in the YAML |
| `OPENALEX_API_KEY` | Paper search | Free key at openalex.org. Without one, OpenAlex allows about 100 searches a day per IP, about 1.5 runs. |
| `LENS_API_KEY` | Indian patent search | From lens.org. Free for non-commercial use, a paid plan for commercial. Without it, patents are skipped. |

## LLM providers
| Provider | Orchestrator (AG-1) | Workers (AG-2…AG-9) | How |
|---|---|---|---|
| anthropic (default) | `claude-opus-5-5` | `claude-haiku-5-5` | Messages API with forced tool output, or `claude -p --json-schema` |
| openai | `gpt-5` | `gpt-5-mini` | Chat Completions |
| gemini | `gemini-2.5-pro` | `gemini-2.5-flash` | Google's OpenAI-compatible endpoint |
| groq | `llama-3.3-70b-versatile` | `llama-3.1-8b-instant` | OpenAI-compatible |

- **Structured output:** OpenAI, Gemini and Groq share one code path. It asks for JSON-schema output, falls back to JSON mode, then to extracting JSON from plain text. Every answer is validated against the agent's schema, and a failure is retried once with the error attached.
- **Stale model names:** the non-Anthropic defaults may go out of date as providers rename models, so set them in `.env` if a call fails with "model not found".
- **Model rule:** code enforces it for every provider (SYS-1). The orchestrator runs only on the strong model, and a worker may never run on the orchestrator's model.
- **Cost tracking:** only the `claude` CLI reports dollar cost. Other providers log tokens per call in `run.log.json`.

**Status:** Anthropic (CLI) is tested end to end. OpenAI, Gemini and Groq are tested against a mock server: the request format, the fallback chain and the schema checks. They have not yet been run against the real APIs.

## Indian patents
- **Source:** Lens.org Patent API, full-text query over title, abstract and claims.
- **Filters:** `jurisdiction = IN`, and only documents published before the priority date.
- **Why not IP India directly:** its own search (InPASS) has no API and is behind a CAPTCHA, so it is not used.
- **Status: untested against the live API.** It was written from docs.api.lens.org, and the response parsing is tested on a sample. Run it once with a real key and check `data/corpus.json`.

## Agents
The check runs as a **loop led by the orchestrator**. Agents read every document the search finds: no document is dropped by a text-similarity score before an agent has read it.

| Agent | Tier | Job |
|---|---|---|
| AG-1 Orchestrator | strong | Reviews the plan. After each round it reads the evidence so far and decides the next one: new searches for weak features, citation trails to follow, full texts to read, hunters to send, or stop. Writes the summary and claim-room directions. |
| AG-2 Query Strategist | fast | Writes the first round of search queries |
| AG-3 Element Splitter | fast | Splits the invention into features (2–4 essential) |
| AG-4 Screener ×N | fast | Reads **every** document found (title and abstract), 25 per call, and tags which features each one relates to |
| AG-6 Element Mapper ×N | fast | For each feature, reads every document the screeners linked to it and picks the closest ones, with verbatim quotes |
| AG-7 Prior-Art Hunter ×N | fast | Sent by the orchestrator with an angle (other fields, older terms, one document combining features). Writes new searches. |
| AG-8 Deep Reader ×N | fast | Reads the **full text** of the closest papers (open-access PDFs, arXiv) and maps every feature against the whole paper |
| AG-9 Citation Checker ×N | fast | Audits every essential-feature match (against the full text when read), plus a sample of the rest, and removes unsupported matches |

**One round:**
```
new documents → Screeners read all of them → Mappers read the candidates for each feature
→ Deep Readers read full texts of the closest → Orchestrator decides: more queries / follow citations
  (what a close paper cites and what cites it) / send hunters / read more full texts / stop
```
**When it stops** (whichever comes first):
- two rounds in a row find fewer than 3 new relevant documents (the search is saturated)
- one document shows every essential feature, and the auditor confirms it (risk is clearly High)
- the orchestrator decides more searching won't help
- the round, query, full-text, time or budget limit is reached (`max_rounds` 4, `max_queries` 80, `max_deep_reads` 15)

The report says how many documents agents read, how many full texts, how many rounds and citation trails, and why the search stopped. Matches found in a full text are marked **FULL TEXT**.

Code-enforced checks:
- **Model rule (SYS-1):** each agent runs only on its tier's model.
- **Confidentiality (CF-2):** no query copies 6 or more words from the disclosure.
- **Citations (SC-1, SC-2):** no invented document IDs, and every quote is verbatim.
- **Novelty risk (IB-5):** computed by code, never by an LLM.

## Benchmark (AT-2): does it find what the patent examiner cited?
```bash
python3 -m bench.answer_key 20 US10734673B2     # pick patents from public Google Patents pages
python3 -m bench.run --limit 9                  # run on each claim 1, score recall@20
```
- **Answer key:** examiner-cited references read from individual `patents.google.com/patent/...` pages, which robots.txt allows, at one page every 2 s, and cached. The benchmark uses US patents because they list examiner citations. It scores **paper recall**. Indian-patent recall would need Indian patents with examiner citations, which aren't covered yet.
- **Pilot (3 battery patents, 23 queries each because of the free OpenAlex allowance):**
  - paper recall@20 was 22%
  - all 9 missed papers were never retrieved by the search, not ranked too low
- **Field finding (80 battery patents):** only 5.1% of examiner citations are papers.

## Limits
- Full texts are read only for open-access papers (arXiv and OpenAlex's open-access links), and only the closest ones (up to 15 a run). Paywalled papers and patents are judged on title and abstract. Indian patents are searched over their claims, but agents read only the title and abstract.
- Every document is read by an agent, so a run with 600 documents makes about 25 screener calls. Agent reading costs more than the old keyword ranking did.
- Indian patents only. No other patent office is searched, by design.
- No Mode A grid, no `resume`, and no element checkpoint yet.
- Hand-offs are stored as JSON under `clients/<id>/runs/<run>/memory/` and mirrored to ruflo memory when `ruflo_memory: true`.
- Built for Claude Code. The claude.ai web app is not supported yet: the engine needs local Python and outbound network access to the search APIs.
- `ruflo_memory: true` mirrors agent hand-offs into ruflo memory, but only if ruflo is installed. It is off by default.
