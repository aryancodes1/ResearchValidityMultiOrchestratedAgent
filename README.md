# ResearchValidityMultiOrchestratedAgent

**Has my idea been done before?** This is a Claude Code plugin and skill. A swarm of AI agents checks a research idea, invention or paper draft against published **papers** worldwide (OpenAlex) and **Indian patents** (Lens.org). It returns:
- a novelty-risk rating, computed by code
- a feature-by-feature prior-art chart with verbatim quotes
- "where you may still have room" directions

> A research aid, not legal advice. Take the report to a registered patent agent or attorney before you file.

## How it works

### What happens when you ask Claude
1. **You describe the idea.** Paste it, point Claude at a file, or describe it in chat. Claude saves it as a disclosure in `~/.inventcheck/inputs/` and asks for a **priority date**: the date by which prior art counts (today, or your filing date). Only documents published before that date are used.
2. **Claude runs the engine.** The skill calls `scripts/inventcheck check`, a local Python program. The program starts the agents, calls the search APIs, applies the rules and writes the report. Claude (the session you're talking to) doesn't do the searching itself.
3. **Claude reads the report back to you.** It opens two or three of the closest papers to check the report, explains the risk rating and lists where you may still have room. It doesn't treat a Low rating as proof that the idea is new.

### Inside the engine: plan → search loop → audit → verdict

**1. Plan: split the idea into features**
- The *Element Splitter* breaks the idea into features, for example "E1: a reward from cosine similarity between solution embeddings". It marks the **2–4 essential** ones: the core of the idea, the features that make it new if anything does. Code rejects a split with fewer than 2 or more than 4 essential features.
- The *Query Strategist* writes short keyword searches for each feature. The *Orchestrator* (the strong model) reviews the features and queries and can rewrite them.
- **Confidentiality check (code):** any query that copies 6 or more consecutive words from your text is blocked. The search APIs see only short generated queries, never your text.

**2. Search loop: read everything, then decide what to do next**

The first searches go to OpenAlex (papers) and Lens (Indian patents, if you have a key). Then rounds run until the search stops finding new things:

| Step | Who | What happens |
|---|---|---|
| Screen | *Screeners*, many in parallel | **Every** new document is read (title and abstract), 25 per agent. Each is tagged with the features it relates to, or marked irrelevant. Code doesn't drop any document before an agent has read it. |
| Map | one or more *Mappers* per feature | Each Mapper reads every document tagged with its feature. It returns the closest matches, each **disclosed** (clearly shows the feature) or **partial** (close, but missing a key part), with a verbatim quote and what the document lacks. |
| Read in full | *Deep Readers* | **Every** paper matched to a feature that is open access (arXiv, open-access PDFs) is downloaded, and the whole paper is read against every feature. Paywalled papers are judged on their abstract. A full text can upgrade or add matches, which show as **FULL TEXT** in the report. |
| Decide | *Orchestrator* | Reads a summary of the evidence: which features are strong, weak or missing, and what has been read. It chooses the next round's actions: new searches for weak features, **citation trails** (what a close paper cites and what cites it), **hunters** with an angle (other fields, older terms, one document combining features), more full texts, or stop. |

**It stops when** two rounds in a row find almost nothing new, when one document shows every essential feature (the citation checker must confirm it first), when the orchestrator decides more searching won't help, or at a limit: rounds, queries, time or budget. The report gives the reason. Full texts have no limit by default: every matched open-access paper is read.

Every agent's answer is checked by code before it's used:
- Each document ID must be one the agent was given, so it can't invent a paper.
- Each quote must appear word for word in that document.

A failed answer is sent back once with the exact errors. If it fails again, the gap is listed in the report.

**3. Audit: second opinion on the evidence**
- *Citation Checkers* review **every match on an essential feature**, plus a sample of the others. Each one sees the claim, the quote and the text around the quote, and answers whether the quote really supports the claim.
- Matches they reject are **removed before the rating is computed**, so weak evidence can't raise your risk. The report shows the count, for example "31/35 supported; 4 removed".

**4. Verdict: the rating is computed by code, not written by an AI**
| Rating | Rule |
|---|---|
| **High** | One document **discloses** every essential feature. |
| **Medium** | Up to 3 documents **together** cover every essential feature, as disclosed or partial. The idea may be an obvious combination of them. |
| **Low** | No set of 3 or fewer documents covers every essential feature. The report lists the essential features nothing was found for. |

Then the Orchestrator writes the summary and the "where you may still have room" directions. It may cite only documents in the evidence chart, and code removes any other citation.

### What the report contains
`report.html` is one self-contained page (fonts embedded, nothing loaded from the web) that reads well on a laptop and a phone and prints cleanly to PDF. It is laid out like a manuscript under review: your idea runs down the page, and the evidence and fixes sit in the margin beside it. Also written: `report.md` and the raw data in `data/`.

| Section | What it tells you |
|---|---|
| **Verdict** | One plain sentence: has this been done? Beside it, the risk rating, the rule behind it, and every feature of your idea marked ● already published, ◐ partly, or ○ nothing found. |
| **What already exists** | A short summary of the closest work, with a numbered citation on every claim. |
| **What a reviewer is likely to say** | The objections this prior art invites, most serious first. Each issue gives the objection in a reviewer's voice, why it holds (with citations), and **how to address it**: papers to cite and compare against, baselines or ablations to add, experiments that show the difference, claims to scope down, or a different framing. Issues are marked *major* (could get the paper rejected) or *minor*. |
| **Where your paper can stand out** | Features or combinations with little or no prior art, where the contribution can rest. |
| **Next steps** | An ordered to-do list for the week. |
| **The evidence** | Each feature beside its closest papers, quoted word for word, with what each paper doesn't cover. Papers read in full or found by a hunter are labelled. |
| **How this check was done** | Documents read, full texts read, searches, rounds, citation trails, audit result, why the search stopped, and any gaps. |
| **References** | Every cited paper, numbered once and used everywhere, with links. |

The issues and fixes are written by the orchestrator from the audited evidence only. Code rejects any issue that cites a paper not in the evidence chart.

### Example
The idea "cosine-similarity rewards for GRPO training of small language models on maths":
- **Read:** agents read all 500 papers found and the full text of 13.
- **Search:** the search ran 2 rounds, then the orchestrator stopped it because nothing new was turning up.
- **Audit:** 31 of 35 matches were upheld.
- **Rating:** **Medium**. The closest paper (arXiv 2509.13081) already uses an embedding-similarity reward with GRPO. Two more papers combine a similarity reward with binary correctness.
- **Room:** no paper was found that anneals the weight between the two rewards.
- **Time and cost:** 4.8 minutes, $0.57.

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

**Updates:** `/plugin marketplace update research-validity-swarm`, then `/plugin update research-validity@research-validity-swarm` (or turn on auto-update for the marketplace in `/plugin`). Keep your keys in `~/.inventcheck/.env`, never in the plugin folder: that folder is replaced on every update.

**What you need:**
- **Claude Code, and [uv](https://docs.astral.sh/uv/getting-started/installation/) (recommended) or Python 3.10+.** With uv, the engine runs from the committed `uv.lock` and uv fetches a suitable Python itself. Without uv, the launcher sets up a private environment in `~/.inventcheck/venv` on first run, with the same pinned package versions. macOS's built-in Python (3.9) is too old, so Mac users should install uv.
- **No API key for the agents.** By default they run through your own `claude` login: an Opus orchestrator and Haiku workers. A check takes 5–15 minutes and makes about 80–120 model calls (a few on Opus), roughly $0.50–1.50 of usage. Claude runs it in the background, so you can keep working. On a Pro plan a check can hit your usage limit partway through; an API key for any provider avoids that.
- **Some memory:** 6 agents run at once (each a `claude` process of a few hundred MB). Lower it with `--workers 3` on a small laptop.
- **Optional keys** go in `~/.inventcheck/.env`. See [Which keys do I need?](#which-keys-do-i-need) and `.env.example`.
  - A free `OPENALEX_API_KEY` is strongly recommended. Without it, OpenAlex allows about 100 searches a day per IP, and a full check uses about 60.
  - `LENS_API_KEY` turns on Indian patent search.

Your ideas and reports stay on your machine in `~/.inventcheck/` (or `$INVENTCHECK_HOME`). Search APIs receive only short generated queries, never your text: code blocks any query that copies 6 or more words from it. `inventcheck purge <name>` deletes a project's files.

## What this plugin runs, sends and stores
**Runs on your machine**
- `scripts/inventcheck`, a bash launcher that starts the Python engine. With uv, it runs from the committed `uv.lock`: uv downloads only those pinned packages from PyPI (`pypi.org`, `files.pythonhosted.org`) into its own cache, plus a Python build if you have no suitable one. Without uv, it makes `~/.inventcheck/venv` and pip-installs the same pinned versions from PyPI.
- With no LLM API key set, the agents run through your own `claude` CLI login as `claude -p` calls with all tools turned off, no MCP servers and no session saved.
- Optional: `ruflo memory` (only if installed and `ruflo_memory: true`) to mirror agent hand-offs locally.

**Sends**
| Destination | What is sent | When |
|---|---|---|
| `api.openalex.org` | Short keyword queries written by the agents (never your text: code blocks any query copying 6+ words from it), plus paper IDs for citation trails | Every check |
| `export.arxiv.org` and open-access links listed by OpenAlex (publisher and repository sites) | Plain downloads of open-access PDFs; nothing about you or your idea | Every check |
| `api.lens.org` | The same short keyword queries, and your `LENS_API_KEY` | Only if `LENS_API_KEY` is set |
| Your LLM provider: Anthropic (via the `claude` CLI or `api.anthropic.com`), or `api.openai.com`, `generativelanguage.googleapis.com`, `api.groq.com` | **Your idea's text**, the papers being judged, and the agents' working notes; the provider's API key | Every check: this is how the agents read |

**Stores, locally only:** your idea, run reports, agent hand-offs and a cache of search results and PDF text under `~/.inventcheck/` (or `$INVENTCHECK_HOME`). Nothing is sent anywhere else, there is no telemetry, and `inventcheck purge <name>` deletes a project's files.

**Keys** are read from `~/.inventcheck/.env` (or a `.env` in the current folder, or your environment) and each one is sent only to its own service.

## Use from the command line
```bash
scripts/inventcheck doctor                                   # which keys and providers are set up
scripts/inventcheck check --disclosure my-idea.md --priority-date 2026-12-19 [--quick] [--provider groq] [--workers 3-32, default 6]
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

## Agents (reference)

| Agent | Tier | Job |
|---|---|---|
| AG-1 Orchestrator | strong | Reviews the plan. After each round it reads the evidence so far and decides the next one: new searches for weak features, citation trails to follow, full texts to read, hunters to send, or stop. Writes the summary and claim-room directions. |
| AG-2 Query Strategist | fast | Writes the first round of search queries |
| AG-3 Element Splitter | fast | Splits the invention into features (2–4 essential) |
| AG-4 Screener ×N | fast | Reads **every** document found (title and abstract), 25 per call, and tags which features each one relates to |
| AG-6 Element Mapper ×N | fast | For each feature, reads every document the screeners linked to it and picks the closest ones, with verbatim quotes |
| AG-7 Prior-Art Hunter ×N | fast | Sent by the orchestrator with an angle (other fields, older terms, one document combining features). Writes new searches. |
| AG-8 Deep Reader ×N | fast | Reads the **full text** of every matched open-access paper (arXiv, open-access PDFs) and maps every feature against the whole paper |
| AG-9 Citation Checker ×N | fast | Audits every essential-feature match (against the full text when read), plus a sample of the rest, and removes unsupported matches |

See [How it works](#how-it-works) for the loop and when it stops.

Code-enforced checks:
- **Model rule (SYS-1):** each agent runs only on its tier's model.
- **Confidentiality (CF-2):** no query copies 6 or more words from the disclosure.
- **Citations (SC-1, SC-2):** no invented document IDs, and every quote is verbatim.
- **Novelty risk (IB-5):** computed by code, never by an LLM.

## Benchmark (AT-2): does it find what the patent examiner cited?
```bash
uv run --project . --with scikit-learn==1.7.2 python -m bench.answer_key 20 US10734673B2     # pick patents from public Google Patents pages
uv run --project . --with scikit-learn==1.7.2 python -m bench.run --limit 9   # run on each claim 1, score recall@20
```
- **Answer key:** examiner-cited references read from individual `patents.google.com/patent/...` pages, which robots.txt allows, at one page every 2 s, and cached. The benchmark uses US patents because they list examiner citations. It scores **paper recall**. Indian-patent recall would need Indian patents with examiner citations, which aren't covered yet.
- **Pilot (3 battery patents, 23 queries each because of the free OpenAlex allowance):**
  - paper recall@20 was 22%
  - all 9 missed papers were never retrieved by the search, not ranked too low
- **Field finding (80 battery patents):** only 5.1% of examiner citations are papers.

## Limits
- Full texts are read only for open-access papers (arXiv and OpenAlex's open-access links). By default every paper matched to a feature is read in full; set `max_deep_reads` in the run YAML to cap it, and `--quick` caps it at 8. Paywalled papers and patents are judged on title and abstract. Indian patents are searched over their claims, but agents read only the title and abstract.
- Every document is read by an agent, so a run with 600 documents makes about 25 screener calls. Agent reading costs more than the old keyword ranking did.
- Indian patents only. No other patent office is searched, by design.
- No Mode A grid, no `resume`, and no element checkpoint yet.
- Hand-offs between agents are stored as JSON under `clients/<id>/runs/<run>/memory/`.
- Built for Claude Code. The claude.ai web app is not supported yet: the engine needs local Python and outbound network access to the search APIs.
- `ruflo_memory: true` mirrors agent hand-offs into ruflo memory, but only if ruflo is installed. It is off by default.
