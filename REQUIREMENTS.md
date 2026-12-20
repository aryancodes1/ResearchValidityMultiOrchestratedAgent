# Landscape Swarm — Functional Requirements (v0.2)

"Shall" means required for the MVP and "should" means later. Every requirement has an ID so code, tests and the report can point to it.

**Model policy:** the orchestrator runs on the provider's strong model and every worker on its fast model. Default provider Anthropic: Opus (`claude-opus-5-5`) and Haiku (`claude-haiku-5-5`). OpenAI, Gemini and Groq are also supported (see README). Code checks this before each call (SYS-1).

---

## 0. What the service is

One engine with two products that share the same corpus, agents and map.

| | **Mode A — Topic Landscape** | **Mode B — Invention Check** |
|---|---|---|
| Client gives | A topic ("solid-state electrolytes for EV batteries") | Their own research: an invention disclosure, draft claims or a paper draft |
| Question answered | "Where is this field crowded, and where is the open space?" | "Has this been done already, by whom, and how close is it? Where can we still claim?" |
| Main output | Landscape map + ranked white spaces | Element-by-element prior-art chart + novelty risk + nearby white spaces to steer claims or R&D |
| Buyer | R&D strategy, VC due diligence, grant writers | Inventors, startups and university tech-transfer offices **before** they pay a patent attorney |

**Mode B always runs Mode A around the invention.** The client sees both what already exists and where they sit on the map.

**What it is not:** not a legal opinion on patentability, infringement or freedom to operate. It is a search report that a patent attorney can use. Every report shall carry that statement (OUT-9).

---

## 1. Agents (the swarm)

| ID | Agent | Model | Count | Job | Writes to memory key |
|---|---|---|---|---|---|
| AG-1 | **Orchestrator** | Opus | 1 | Plans the run, approves queries, builds the grid, scores white spaces, writes the report | `run/<id>/plan`, `run/<id>/report` |
| AG-2 | **Query Strategist** | Haiku | 1 | Expands the topic or invention into search queries, synonyms and CPC codes | `run/<id>/queries` |
| AG-3 | **Element Splitter** (Mode B) | Haiku | 1 | Splits the invention into 3–12 elements | `run/<id>/elements` |
| AG-4 | **Doc Tagger** | Haiku | ⌈N/50⌉ | Tags each doc with grid rows and columns (batches of 50) | `run/<id>/tags/<batch>` |
| AG-5 | **Cluster Analyst** | Haiku | 1 per cluster | Writes the cluster summary JSON (§5) | `run/<id>/clusters/<cid>` |
| AG-6 | **Element Mapper** (Mode B) | Haiku | 1 per element | Finds the closest prior art for one element and quotes the passages | `run/<id>/elements/<eid>/hits` |
| AG-7 | **Prior-Art Hunter** (Mode B) | Haiku | 2 | Adversarial: tries to find a single doc, or a pair, that kills novelty, with queries the strategist did not use | `run/<id>/hunt` |
| AG-8 | **Gap Verifier** | Haiku | 1 per top white space | Re-searches to confirm the white space is really empty | `run/<id>/ws/<wid>/verify` |
| AG-9 | **Citation Checker** | Haiku | 1 | Checks a sample of claims against the source text | `run/<id>/citecheck` |

| ID | Requirement |
|---|---|
| SW-1 | Hierarchical topology. Only the orchestrator spawns agents. Workers never spawn workers. |
| SW-2 | Workers shall not share files. All hand-off goes through ruflo memory under the keys above. |
| SW-3 | Max concurrent workers: default 8, configurable 1–32. |
| SW-4 | A worker that fails or returns invalid JSON shall be retried once with the validation error attached. On a second failure it is marked `failed`, the run continues and the report lists it under "Gaps in this run". |
| SW-5 | Workers only see their own slice (one cluster, one element, one batch). No worker gets the full corpus. |

---

## 2. Inputs

| ID | Requirement |
|---|---|
| IN-1 | Mode A input: a topic string (10–300 chars), plus optional seed keywords (≤20), seed DOIs (≤20) and seed patent numbers (≤20). |
| IN-2 | Mode B input: one disclosure file (PDF, DOCX, MD or TXT, ≤30 pages) **or** a claim set (≤40 claims). It shall also accept an optional priority date: only prior art dated before it counts. |
| IN-3 | Filters: year range (default: last 20 years), sources (`papers`, `patents`, `both`; default `both`), patent jurisdictions (MVP: `US`), max corpus (default 500, max 3,000). |
| IN-4 | Limits: `budget_usd` (default 5) and `max_minutes` (default 20). When either reaches 100%, the run stops spawning, finishes in-flight agents and writes a partial report marked `PARTIAL`. |
| IN-5 | Every run is defined by `runs/<name>.yaml`. The same config and the same cache give the same corpus and clusters (fixed random seed). |

---

## 3. Confidentiality (Mode B)

Client inventions are unpublished. Leaking them can destroy their patent rights.

| ID | Requirement |
|---|---|
| CF-1 | The disclosure text shall **never** be sent to a search API. Only short generated queries go out (≤12 words each, ≤40 queries per run), and the orchestrator checks them first. |
| CF-2 | No query may contain a sentence of 6 or more consecutive words copied from the disclosure. Code checks this before sending. |
| CF-3 | Client files and all outputs are stored per client under `clients/<client_id>/`, never in shared caches. The public-doc cache may be shared. |
| CF-4 | The LLM API key used for Mode B should be on a zero-data-retention agreement. The README states this as a deployment requirement. |
| CF-5 | `purge <client_id>` deletes every client file, memory key and output. A test proves nothing is left. |

---

## 4. Harvest (code only, no LLM)

| ID | Requirement |
|---|---|
| HV-1 | Papers come from the OpenAlex API: id, DOI, title, abstract, year, venue, authors, institutions, cited_by_count, concepts. |
| HV-2 | Patents: **India only** (jurisdiction IN) from the Lens.org Patent API, full-text over title, abstract and claims, published before the priority date: publication number, title, abstract, applicants, publication date. No other patent office is searched. (Changed from US/PatentsView: that host no longer exists, and the scope is now India.) |
| HV-3 | Dedupe: same DOI → one doc; same family ID → one family record that keeps all publication numbers; normalized title similarity ≥ 0.95 → merge. |
| HV-4 | Docs with no abstract are kept with `text_quality = "title_only"` and count at half weight in the grid. |
| HV-5 | All API responses are cached on disk by request hash. A re-run with a warm cache makes 0 network calls (test). |
| HV-6 | Rate limits: OpenAlex ≤ 10 req/s, PatentsView per its key limits. The client name is generic. Keys live in `.env`. |
| HV-7 | Every doc has a stable `doc_id` (`oa:W…` or `us:…`) and a source URL. |

---

## 5. Clustering

| ID | Requirement |
|---|---|
| CL-1 | Embeddings come from a local model (`BAAI/bge-small-en-v1.5`) over title + abstract (+ first claim for patents). |
| CL-2 | Clustering uses UMAP to 10 dimensions, then HDBSCAN with `min_cluster_size = max(8, N/60)`, seed fixed. |
| CL-3 | Targets: 8–40 clusters, each 8–150 docs. A cluster over 150 docs is re-clustered once. Noise points go to an "Other" bucket, which is reported but not analysed. |
| CL-4 | Stability test: two runs on the same corpus with different seeds shall give an Adjusted Rand Index ≥ 0.6. |
| CL-5 | Each cluster gets a label from its top 8 c-TF-IDF terms. The Cluster Analyst may rewrite it to ≤ 6 words. |

---

## 6. Agent output schemas (validated, strict)

**Cluster summary (AG-5):**
```json
{
  "cluster_id": "c07",
  "label": "Sulfide electrolytes, air stability",
  "problem": "string ≤ 40 words",
  "approaches": [{"name": "≤ 8 words", "doc_ids": ["oa:W…"], "count": 12}],
  "maturity": {"level": "lab|prototype|pilot|commercial", "evidence_doc_ids": ["…"]},
  "top_players": [{"name": "…", "type": "university|company|lab", "doc_count": 9}],
  "stated_gaps": [{"gap": "≤ 25 words", "quote": "verbatim ≤ 40 words", "doc_id": "…"}],
  "adjacent_clusters": ["c03", "c11"]
}
```

**Element hit (AG-6):**
```json
{
  "element_id": "E3",
  "hits": [{
    "doc_id": "us:US11234567B2",
    "match": "disclosed|partial|not_found",
    "quote": "verbatim ≤ 60 words from the doc",
    "difference": "≤ 30 words: what the doc lacks vs the element"
  }]
}
```

| ID | Requirement |
|---|---|
| SC-1 | Every `doc_id` an agent outputs shall exist in its input slice. Code rejects invented IDs (0 tolerance). |
| SC-2 | Every `quote` shall be a substring of the doc text after whitespace normalization. Code checks it, and failures trigger SW-4. |
| SC-3 | `players`, `count` and the trend are **computed by code** from metadata, never estimated by an LLM. |

---

## 7. The landscape grid

| ID | Requirement |
|---|---|
| GD-1 | The orchestrator derives **rows = problems/applications** (6–15) and **columns = approaches/technologies** (6–15) from the cluster summaries. Each comes with a one-line definition. |
| GD-2 | Doc Taggers assign each doc to 1–2 rows and 1–2 columns, or `none`. Each cell stores `n_papers`, `n_families`, a year histogram and its doc IDs. |
| GD-3 | Tagging accuracy: on a 50-doc sample hand-labelled once for the test topic, agreement shall be ≥ 75%. |

---

## 8. White spaces — exact definitions

Let `P` = papers in a cell, `F` = patent families in a cell, `R` = row total and `C` = column total, all as share of corpus.

| ID | Type | Rule (all conditions required) |
|---|---|---|
| WS-1 | **Empty intersection** | `P + F ≤ 2` and `R ≥ 8%` and `C ≥ 8%` |
| WS-2 | **Science, no IP** | `P ≥ 15` and `F ≤ 0.1 × P` |
| WS-3 | **IP, thin science** | `F ≥ 10` and `P ≤ 0.2 × F` |
| WS-4 | **Recurring unsolved gap** | The same gap (embedding similarity ≥ 0.80) is stated in ≥ 3 docs from ≥ 2 clusters, and no doc from the last 3 years claims to solve it (checked by AG-8) |
| WS-5 | **Cooling area** | Peak-year count ≥ 10 and mean of the last 2 complete years ≤ 40% of peak |

**Score** (0–100) = 40 × demand + 30 × emptiness + 20 × evidence + 10 × recency.
- demand = normalized (row cited_by_count + gap mentions)
- emptiness = 1 − (cell docs ÷ median non-empty cell docs), clipped to 0–1
- evidence = verified citations ÷ citations
- recency = share of row docs from the last 5 years

| ID | Requirement |
|---|---|
| WS-6 | The top 10 by score go to Gap Verifiers (AG-8). Each verifier runs ≥ 5 new queries not used before. Verdict: `confirmed` (0 relevant docs found), `partial` (1–3, listed) or `rejected` (≥ 4). |
| WS-7 | Only `confirmed` and `partial` reach the report, with a rationale of ≤ 80 words and ≥ 2 citations. |

---

## 9. Mode B — invention check

| ID | Requirement |
|---|---|
| IB-1 | The Element Splitter turns the invention into 3–12 elements. Each is one testable feature (≤ 25 words) marked `essential` or `optional`. The orchestrator approves the list, and the client may edit it at a checkpoint (`--checkpoint elements`). |
| IB-2 | Corpus = the Mode A harvest on the invention's topic plus element-specific queries (≥ 3 per element). Only docs dated before the priority date count. |
| IB-3 | Each Element Mapper returns its top 5 hits per element using the schema in §6. |
| IB-4 | The Prior-Art Hunters run ≥ 15 queries using wording, synonyms and CPC codes not used by AG-2. Any new hit rated `disclosed` or `partial` is added to the chart. |
| IB-5 | **Novelty risk** (computed by code, not LLM): **High** if one doc is `disclosed` on every essential element. **Medium** if ≤ 3 docs together cover every essential element as `disclosed` or `partial`. **Low** otherwise. The rule is printed in the report. |
| IB-6 | **Claim-room suggestions:** for each element rated `not_found` or `partial`, plus the white spaces within 1 grid cell of the invention, the orchestrator writes ≤ 5 directions where claims or R&D could focus. They are labelled "for discussion with counsel". |

---

## 10. Outputs

| ID | Requirement |
|---|---|
| OUT-1 | `map.html`: a single self-contained file with a grid heatmap (P and F toggle), a cluster bubble map and a white-space list. Clicking a cell or bubble shows its docs with links. |
| OUT-2 | `report.md`, with these sections in order: Summary (≤ 200 words), White spaces, (Mode B) Prior-art chart and Novelty risk, Clusters, Players, Method, Limits, Gaps in this run, Disclaimer. |
| OUT-3 | (Mode B) A claim chart table: elements × top hits, with match level and quote. |
| OUT-4 | `data/`: `corpus.csv`, `clusters.json`, `grid.json`, `whitespaces.json` (and `elements.json`, `hits.json` for Mode B). |
| OUT-5 | `run.log.json`: per-agent model, tokens, cost, duration and status, plus totals. |
| OUT-6 | Every factual sentence in the report ends with ≥ 1 `[doc_id]` link. Code counts sentences without citations in the White spaces and Prior-art sections, and the run fails if any are found. |
| OUT-9 | Disclaimer text is fixed in code and cannot be removed by the LLM. |

---

## 11. System

| ID | Requirement |
|---|---|
| SYS-1 | Before every spawn, code asserts the model: orchestrator = `claude-opus-5-5`, worker = `claude-haiku-5-5`. A mismatch aborts the run. |
| SYS-2 | Stages: `harvest → cluster → analyse → grid → whitespace → verify → (elements → map → hunt) → render`. Each stage writes its outputs. `resume --from <stage>` works. |
| SYS-3 | CLI: `swarm landscape --config runs/x.yaml`, `swarm check --config runs/y.yaml`, `swarm resume`, `swarm purge`. |
| SYS-4 | Opus sees only summaries, the grid and hits, never raw abstracts in bulk (max 30k input tokens per orchestrator call). |

---

## 12. Acceptance tests (MVP is done when all pass)

| ID | Test | Pass |
|---|---|---|
| AT-1 | Mode A, topic "solid-state battery electrolytes", 500 docs | Completes in ≤ 20 min and ≤ $5, with 8–40 clusters and ≥ 3 white spaces after verification |
| AT-2 | **Prior-art benchmark:** 20 granted US patents. Feed each one's first independent claim into Mode B with its priority date. Ground truth = the examiner-cited references. | Recall@20 of examiner-cited docs ≥ 40% (averaged) |
| AT-3 | Novelty-risk sanity check: feed 5 claims copied from existing granted patents | All 5 rated **High** |
| AT-4 | Hallucination check | 0 invented doc IDs, 0 quotes that are not substrings (SC-1, SC-2) |
| AT-5 | Citation Checker on 30 random report claims | ≥ 95% supported |
| AT-6 | Confidentiality | CF-2 check passes, and `purge` leaves 0 client files |
| AT-7 | Model policy | `run.log.json` shows only Opus for AG-1 and only Haiku for AG-2…AG-9 |
| AT-8 | Re-run with warm cache | 0 network calls to search APIs, and the same clusters |

---

## 13. MVP scope

**In:** Modes A and B; OpenAlex + PatentsView (US); local embeddings; all agents AG-1…AG-9; WS-1, WS-2, WS-4 (WS-3 and WS-5 are computed but not verified); `map.html` + `report.md`; CLI.

**Later:** EP/WO patents, a PDF report, a client web portal, scheduled re-runs that diff the landscape, non-English sources.

## 14. Decisions needed from you

1. First test topic for AT-1 (the default is solid-state battery electrolytes).
2. Is US-only patent data OK for the MVP? (EP adds an EPO OPS key and about a week of work.)
3. Mode B checkpoint: should the client approve the element list before searching (slower, more accurate), or should it run straight through?


## v0.3: agentic search loop (Mode B)
| ID | Requirement |
|---|---|
| AL-1 | Every harvested document is read by an agent (AG-4 Screener, title + abstract, 25 per call, all in parallel). No document is dropped by a similarity score before an agent has read it. |
| AL-2 | Element Mappers (AG-6) read every document the screeners linked to their feature, 15 per call. |
| AL-3 | Deep Readers (AG-8) read the full text of every open-access paper matched to a feature (arXiv, OpenAlex OA links; PDF text only, never executed). No limit by default; `max_deep_reads` caps it (`--quick`: 8). Near the time limit, remaining papers are skipped and listed as a gap. Quotes are checked against the full text. |
| AL-4 | After each round the orchestrator (AG-1) decides: new queries for weak features, citation trails (references + citing works before the priority date), hunters with an angle, full texts to read, or stop. |
| AL-5 | Stop when two rounds in a row find fewer than `min_new_relevant` (3) relevant documents, when an auditor-confirmed document shows every essential feature, when the orchestrator stops, or at the round, query, full-text, time or budget limit. The reason is in the report. |
| AL-6 | All CF/SC/IB code checks still apply to every agent output in the loop. `max_workers` (CLI `--workers`, default 8, max 32) sets how many agents run at once. |
