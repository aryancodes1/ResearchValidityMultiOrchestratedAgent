"""Mode B: invention check, run as an agent loop.

plan -> initial search -> rounds of [screen every new document (agents read all of them) -> map
features -> deep-read full texts -> orchestrator decides: more queries / follow citation trails /
send hunters / deep-read / stop] -> final audit -> risk (code) -> report.
Code enforces the limits (rounds, queries, full texts, budget, time) and every evidence check.
"""
from __future__ import annotations

import itertools
import json
import os
import random
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor


from . import agents as A
from .guards import check_hits, filter_queries
from .fulltext import fetch_fulltext
from .harvest import (Cache, HarvestError, dedupe, doc_text, lens_india_search, openalex_by_ids,
                      openalex_cited_by, openalex_search)
from .llm import LLM, LLMError

RANK = {"disclosed": 2, "partial": 1, "not_found": 0}


class Run:
    def __init__(self, cfg: dict, root: str):
        self.cfg = cfg
        self.client = cfg["client_id"]
        self.run_id = cfg.get("run_id") or time.strftime("%Y%m%d-%H%M%S")
        self.dir = os.path.join(root, "clients", self.client, "runs", self.run_id)  # CF-3
        self.mem_dir = os.path.join(self.dir, "memory")
        os.makedirs(self.mem_dir, exist_ok=True)
        self.cache = Cache(os.path.join(root, "cache", "public"))
        self.llm = LLM(os.path.join(self.dir, "run.log.json"), cfg.get("budget_usd", 5), cfg)
        self.deadline = time.time() + 60 * cfg.get("max_minutes", 20)
        self.gaps: list[str] = []
        self.use_ruflo = cfg.get("ruflo_memory", False) and shutil.which("ruflo")
        with open(cfg["disclosure"]) as f:
            self.disclosure = f.read()
        self.offline = bool(cfg.get("offline"))
        self.search_dead = False                   # set when the search API stops answering
        self.pool: dict[str, dict] = {}            # every document found, by id
        self.screened: dict[str, dict] = {}        # doc_id -> {"relevance", "element_ids"}
        self.mapped: set[tuple[str, str]] = set()  # (element_id, doc_id) already shown to a mapper
        self.fulltext: dict[str, str] = {}         # doc_id -> full text read by a Deep Reader
        self.ft_tried: dict[str, str] = {}         # doc_id -> note
        self.chart: dict[str, list] = {}
        self.queries_used: list[str] = []
        self.rejected: list[dict] = []
        self.pending_deep: list[str] = []
        self.loop = {"rounds": 0, "followed": [], "hunters": [], "stop_reason": "", "per_round": []}

    # ---- memory hand-off (SW-2) ------------------------------------------
    def put(self, key: str, value) -> None:
        path = os.path.join(self.mem_dir, key.replace("/", "__") + ".json")
        with open(path, "w") as f:
            json.dump(value, f, indent=1)
        if self.use_ruflo:
            subprocess.run(["ruflo", "memory", "store", "-n", f"ic-{self.client}-{self.run_id}",
                            "-k", key, "--value", json.dumps(value)[:50000], "--no-embedding",
                            "--provenance", "agent_output", "-Q"],
                           capture_output=True, timeout=60)

    def say(self, msg: str) -> None:
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)

    # ---- worker call with one retry (SW-4) -------------------------------
    def agent(self, role, name, system, prompt, schema, validate=None):
        err = None
        for attempt in (1, 2):
            if time.time() > self.deadline:
                raise LLMError("time limit reached")
            p = prompt if not err else prompt + f"\n\nYour previous answer was rejected:\n{err}\nFix it."
            try:
                out = self.llm.call_json(role, name, system, p, schema)
            except LLMError as e:
                err = str(e)
                if "budget" in err or "time limit" in err or "authenticate" in err:
                    raise
                continue
            problems = validate(out) if validate else []
            if not problems:
                return out
            err = "\n".join(problems[:10])
        self.gaps.append(f"{name} failed twice: {err[:200]}")
        return None

    # ---- stages ------------------------------------------------------------
    def plan(self):
        self.say("AG-3 Element Splitter (Haiku): splitting the invention")
        split = self.agent("AG-3", "element-splitter", A.SPLITTER_SYS, A.splitter_prompt(self.disclosure),
                           A.SPLITTER_SCHEMA, validate=_essential_check)
        if not split:
            raise LLMError("element splitter failed")
        self.say(f"  -> {len(split['elements'])} elements; AG-2 Query Strategist (Haiku)")
        qs = self.agent("AG-2", "query-strategist", A.STRATEGIST_SYS,
                        A.strategist_prompt(split["topic"], split["elements"]), A.STRATEGIST_SCHEMA)
        self.say("AG-1 Orchestrator (Opus): reviewing elements and queries")
        plan = self.agent("AG-1", "plan-review", A.ORCH_SYS,
                          A.plan_prompt(self.disclosure, split, qs or {}), A.PLAN_SCHEMA,
                          validate=_essential_check)
        plan = plan or {**split, **(qs or {}), "notes": "orchestrator review failed; worker plan used"}
        plan["topic"] = split["topic"]
        all_q = plan["topic_queries"] + [q for eq in plan["element_queries"] for q in eq["queries"]]
        ok, rejected = filter_queries(all_q, self.disclosure, limit=self.cfg.get("initial_queries", 40))  # CF-1, CF-2
        plan["approved_queries"], plan["rejected_queries"] = ok, rejected
        self.put("plan", plan)
        self.put("elements", plan["elements"])
        self.plan_ = plan
        leaks = sum(r["reason"] != "over per-run query limit" for r in rejected)
        self.say(f"  -> {len(ok)} queries approved, {leaks} blocked by the leak check, "
                 f"{len(rejected) - leaks} over the query limit")
        return plan

    def harvest(self, queries: list[str], strict: bool = True) -> list[dict]:
        if self.offline or self.search_dead or not queries:
            if self.offline and queries:
                self._gap_once("offline mode: no new searches were run")
            return []
        before = self.cfg.get("priority_date")
        failed = []

        def one(q):
            out = []
            try:
                out += openalex_search(self.cache, q, before, self.cfg.get("from_year", 2005),
                                       self.cfg.get("per_query", 25))
            except HarvestError as e:
                failed.append((q, str(e)))
            try:  # Indian patents: only when LENS_API_KEY is set (no-op otherwise)
                out += lens_india_search(self.cache.root, q, before, self.cfg.get("per_query", 25))
            except HarvestError as e:
                self.gaps.append(f"patent search failed for one query: {str(e)[:160]}")
            return out

        docs = []
        with ThreadPoolExecutor(4) as ex:
            for res in ex.map(one, queries):
                docs += res
        if failed:
            self.gaps.append(f"{len(failed)} of {len(queries)} searches failed "
                             f"(first error: {failed[0][1][:160]})")
            self.say(f"  !! {len(failed)}/{len(queries)} searches failed: {failed[0][1][:120]}")
            if len(failed) > len(queries) / 2:
                if strict:
                    raise HarvestError("more than half the searches failed; stopping instead of "
                                       "writing a report on a thin corpus")
                self.search_dead = True
                self.say("  !! search API stopped answering; continuing with what was found")
        return dedupe(docs)

    def _gap_once(self, msg: str) -> None:
        if msg not in self.gaps:
            self.gaps.append(msg)

    def add_docs(self, docs: list[dict], found_by: str) -> int:
        cap = self.cfg.get("max_corpus", 1000)
        new = 0
        for d in docs:
            if d["doc_id"] in self.pool:
                continue
            if len(self.pool) >= cap:
                self._gap_once(f"document cap reached ({cap}); later finds were not read")
                break
            d.setdefault("found_by", found_by)
            self.pool[d["doc_id"]] = d
            new += 1
        return new

    def run_queries(self, queries: list[str], found_by: str, strict: bool = False) -> int:
        if self.offline or self.search_dead:
            if queries:
                self._gap_once("some searches the agents asked for were not run (search offline or unavailable)")
            return 0
        left = self.cfg.get("max_queries", 80) - len(self.queries_used)
        ok, rej = filter_queries([q for q in queries if q not in self.queries_used], self.disclosure,
                                 limit=max(left, 0))
        self.rejected += rej
        self.queries_used += ok
        return self.add_docs(self.harvest(ok, strict=strict), found_by)

    def rank(self, docs: list[dict], query: str, k: int) -> list[dict]:
        """Text-similarity ranking. Used only by the benchmark to fill its top-20 list (needs scikit-learn:
        `uv run --with scikit-learn==1.7.2 python -m bench.run`)."""
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity
        texts = [doc_text(d) for d in docs]
        vec = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), sublinear_tf=True)
        m = vec.fit_transform(texts + [query])
        sims = cosine_similarity(m[-1], m[:-1]).ravel()
        order = sims.argsort()[::-1][:k]
        return [docs[i] for i in order if sims[i] > 0]

    # ---- agents read every document ---------------------------------------
    def screen(self) -> int:
        """AG-4: every document not yet read is read by a Screener (title + abstract), 25 per call."""
        todo = [d for d in self.pool.values() if d["doc_id"] not in self.screened]
        if not todo:
            return 0
        els = self.plan_["elements"]
        valid = {e["element_id"] for e in els}
        batches = [todo[i:i + 25] for i in range(0, len(todo), 25)]
        self.say(f"AG-4 Screeners (Haiku x{len(batches)}): reading all {len(todo)} new documents")

        def one(i):
            batch = batches[i]
            ids = [d["doc_id"] for d in batch]

            def validate(o):
                got = [x["doc_id"] for x in o["docs"]]
                errs = [f"missing doc {x}: return one entry for every document" for x in ids if x not in got]
                errs += [f"unknown doc {x}" for x in got if x not in ids]
                errs += [f"unknown element {e}" for x in o["docs"] for e in x["element_ids"] if e not in valid]
                return errs
            out = self.agent("AG-4", f"screener-{i + 1}", A.SCREENER_SYS, A.screener_prompt(els, batch),
                             A.SCREENER_SCHEMA, validate=validate)
            return batch, (out or {}).get("docs", [])

        relevant = 0
        with ThreadPoolExecutor(self.cfg.get("max_workers", 6)) as ex:
            for batch, res in ex.map(one, range(len(batches))):
                got = {x["doc_id"]: x for x in res}
                for d in batch:
                    x = got.get(d["doc_id"])
                    if x is None:  # screener failed twice: be safe, let mappers see it
                        x = {"relevance": "medium", "element_ids": sorted(valid), "unread": True}
                    self.screened[d["doc_id"]] = x
                    relevant += x["relevance"] in ("high", "medium")
        self.put(f"screen/round{self.loop['rounds']}", {k: self.screened[k] for k in (d["doc_id"] for d in todo)})
        return relevant

    def merge(self, eid: str, hit: dict, source: str) -> bool:
        lst = self.chart.setdefault(eid, [])
        h = {k: hit[k] for k in ("doc_id", "match", "quote", "difference")}
        h["source"] = source
        if self.pool[h["doc_id"]].get("found_by", "").startswith("hunter"):
            h["by"] = "hunter"
        for i, x in enumerate(lst):
            if x["doc_id"] == h["doc_id"]:
                if RANK[h["match"]] > RANK[x["match"]] or (RANK[h["match"]] == RANK[x["match"]]
                                                           and source == "full text"):
                    lst[i] = h
                    return True
                return False
        lst.append(h)
        lst.sort(key=lambda z: -RANK[z["match"]])
        return True

    def map_new(self) -> int:
        """AG-6: each feature's mapper reads every document the screeners linked to it (15 per call)."""
        jobs = []
        for e in self.plan_["elements"]:
            eid = e["element_id"]
            cands = [d for d, x in self.screened.items()
                     if x["relevance"] in ("high", "medium") and eid in x["element_ids"] and (eid, d) not in self.mapped]
            cands.sort(key=lambda d: self.screened[d]["relevance"] != "high")
            for i in range(0, len(cands), 15):
                jobs.append((e, [self.pool[d] for d in cands[i:i + 15]]))
        if not jobs:
            return 0
        self.say(f"AG-6 Element Mappers (Haiku x{len(jobs)}): checking candidates feature by feature")

        def one(job):
            e, docs = job
            allowed = {d["doc_id"]: doc_text(d) for d in docs}
            out = self.agent("AG-6", f"mapper-{e['element_id']}", A.MAPPER_SYS, A.mapper_prompt(e, docs),
                             A.MAPPER_SCHEMA, validate=lambda o: check_hits(o["hits"], allowed))
            for d in docs:
                self.mapped.add((e["element_id"], d["doc_id"]))
            return e["element_id"], [h for h in (out or {}).get("hits", []) if h["match"] != "not_found"]

        added = 0
        with ThreadPoolExecutor(self.cfg.get("max_workers", 6)) as ex:
            for eid, hits in ex.map(one, jobs):
                added += sum(self.merge(eid, h, "abstract") for h in hits)
        return added

    def auto_deep_candidates(self) -> list[str]:
        ess = {e["element_id"] for e in self.plan_["elements"] if e["essential"]}
        score: dict[str, int] = {}
        for eid, hits in self.chart.items():
            for h in hits:
                score[h["doc_id"]] = score.get(h["doc_id"], 0) + (2 if eid in ess else 1) * RANK[h["match"]]
        return [d for d in sorted(score, key=lambda d: -score[d])
                if d not in self.ft_tried and self.pool[d].get("pdf_url")]

    def deep_read(self, doc_ids: list[str]) -> int:
        """AG-8: fetch open-access full texts and have a Deep Reader read each whole paper."""
        cap = self.cfg.get("max_deep_reads")  # None (default) = every matched open-access paper
        doc_ids = [d for d in dict.fromkeys(doc_ids) if d in self.pool and d not in self.ft_tried]
        if cap is not None:
            left = max(cap - len(self.ft_tried), 0)
            if len(doc_ids) > left:
                self._gap_once(f"full-text limit reached ({cap}); some matched papers were judged on their abstract")
            doc_ids = doc_ids[:left]
        if doc_ids and time.time() > self.deadline - 300:
            self._gap_once(f"time limit approaching: {len(doc_ids)} matched papers were not read in full")
            for d in doc_ids:
                self.ft_tried.setdefault(d, "skipped: time limit")
            return 0
        if not doc_ids:
            return 0
        root = self.cache.root

        def fetch(d):
            if self.offline and not self.pool[d].get("pdf_url"):
                return d, None, "offline"
            text, note = fetch_fulltext(root, self.pool[d])
            return d, text, note

        with ThreadPoolExecutor(4) as ex:
            got = list(ex.map(fetch, doc_ids))
        readable = [(d, t) for d, t, n in got if t]
        for d, t, n in got:
            self.ft_tried[d] = n
        if not readable:
            return 0
        self.say(f"AG-8 Deep Readers (Haiku x{len(readable)}): reading full texts")
        els = self.plan_["elements"]
        valid = {e["element_id"] for e in els}

        def one(item):
            d, text = item
            doc = self.pool[d]
            allowed = {d: f"{doc['title']}. {doc['abstract']} {text}"}

            def validate(o):
                hits = [{**h, "doc_id": d} for h in o["hits"]]
                return check_hits(hits, allowed) + [f"unknown element {h['element_id']}" for h in o["hits"]
                                                    if h["element_id"] not in valid]
            out = self.agent("AG-8", f"deep-reader-{d}", A.DEEP_SYS, A.deep_prompt(els, doc, text), A.DEEP_SCHEMA,
                             validate=validate)
            return d, text, out

        n = 0
        with ThreadPoolExecutor(self.cfg.get("max_workers", 6)) as ex:
            for d, text, out in ex.map(one, readable):
                if not out:
                    continue
                self.fulltext[d] = text
                self.pool[d]["fulltext_summary"] = out["summary"]
                for h in out["hits"]:
                    if h["match"] != "not_found":
                        self.merge(h["element_id"], {**h, "doc_id": d}, "full text")
                n += 1
        self.put(f"deepread/round{self.loop['rounds']}", {d: self.ft_tried[d] for d in doc_ids})
        return n

    def follow(self, doc_ids: list[str]) -> int:
        """Citation trails: pull in what a close paper cites and what cites it (before the priority date)."""
        if self.offline or self.search_dead:
            if doc_ids:
                self._gap_once("citation trails were not followed (search offline or unavailable)")
            return 0
        before, new = self.cfg.get("priority_date"), 0
        for d in [x for x in doc_ids if x in self.pool and x.startswith("oa:")][:6]:
            if d in self.loop["followed"]:
                continue
            self.loop["followed"].append(d)
            try:
                refs = self.pool[d].get("refs") or []
                docs = openalex_by_ids(self.cache, refs[:50], before) if refs else []
                docs += openalex_cited_by(self.cache, d[3:], before, 25)
            except HarvestError as e:
                self._gap_once(f"citation trail failed: {str(e)[:150]}")
                self.search_dead = "budget" in str(e).lower() or "429" in str(e)
                break
            new += self.add_docs(docs, f"citations of {d}")
        return new

    def hunters(self, specs: list[dict]) -> int:
        els, topic = self.plan_["elements"], self.plan_["topic"]
        specs = specs[: self.cfg.get("max_hunters_per_round", 3)]
        if not specs:
            return 0
        self.say(f"AG-7 Prior-Art Hunters (Haiku x{len(specs)}): new angles")

        def one(i):
            sp = specs[i]
            focus = [e for e in els if e["element_id"] in sp["element_ids"]] or els
            out = self.agent("AG-7", f"hunter-r{self.loop['rounds']}-{i + 1}", A.HUNTER_SYS,
                             A.hunter_query_prompt(sp["angle"], topic, focus, self.queries_used[-60:]),
                             A.HUNTER_Q_SCHEMA)
            return sp, (out or {}).get("queries", [])

        new = 0
        with ThreadPoolExecutor(3) as ex:
            for sp, qs in ex.map(one, range(len(specs))):
                self.loop["hunters"].append({"round": self.loop["rounds"], "angle": sp["angle"], "queries": qs})
                new += self.run_queries(qs, f"hunter: {sp['angle'][:60]}")
        return new

    def status(self, new_relevant: int) -> dict:
        els = self.plan_["elements"]
        per = []
        for e in els:
            hits = self.chart.get(e["element_id"], [])
            per.append({
                "element_id": e["element_id"], "essential": e["essential"], "text": e["text"],
                "best_match": hits[0]["match"] if hits else "none",
                "matches": len(hits),
                "candidates_read": sum(1 for x in self.screened.values() if e["element_id"] in x["element_ids"]),
                "closest": [{"doc_id": h["doc_id"], "match": h["match"], "title": self.pool[h["doc_id"]]["title"][:90],
                             "year": self.pool[h["doc_id"]].get("year"), "evidence_from": h["source"],
                             "full_text_available": bool(self.pool[h["doc_id"]].get("pdf_url")),
                             "full_text_read": h["doc_id"] in self.fulltext,
                             "citations_followed": h["doc_id"] in self.loop["followed"]} for h in hits[:4]],
            })
        return {
            "round": self.loop["rounds"], "rounds_left": self.cfg.get("max_rounds", 4) - self.loop["rounds"],
            "documents_read_so_far": len(self.screened),
            "new_relevant_documents_this_round": new_relevant,
            "queries_used": len(self.queries_used), "queries_left": self.cfg.get("max_queries", 80) - len(self.queries_used),
            "full_texts_read": len(self.fulltext), "full_text_reads_left": ("no limit" if self.cfg.get("max_deep_reads") is None
                                     else self.cfg["max_deep_reads"] - len(self.ft_tried)),
            "search_available": not (self.offline or self.search_dead),
            "current_novelty_risk": novelty_risk(els, self.chart)["level"],
            "features": per,
        }

    def confirm_high(self, risk: dict) -> bool:
        """Early stop only if the auditor confirms the single document that drives a High rating."""
        d = risk["docs"][0]
        ess = [e for e in self.plan_["elements"] if e["essential"]]
        items = []
        for i, e in enumerate(ess):
            h = next(x for x in self.chart[e["element_id"]] if x["doc_id"] == d)
            items.append({"check_id": f"H{i}", "doc_id": d, "match": h["match"], "quote": h["quote"],
                          "element_text": e["text"], "doc_text": self.text_of(d)})
        out = self.agent("AG-9", "confirm-high", A.CHECK_SYS, A.check_prompt(items), A.CHECK_SCHEMA)
        return bool(out) and all(c["supported"] for c in out["checks"]) and len(out["checks"]) == len(items)

    def text_of(self, d: str) -> str:
        doc = self.pool[d]
        return f"{doc['title']}. {doc['abstract']} {self.fulltext.get(d, '')}".strip()

    def loop_rounds(self) -> None:
        stale = 0
        while True:
            self.loop["rounds"] += 1
            r = self.loop["rounds"]
            self.say(f"--- Round {r}: {len(self.pool)} documents in the pool")
            relevant = self.screen()
            added = self.map_new()
            auto = self.auto_deep_candidates()  # every matched open-access paper not yet read
            read = self.deep_read(list(self.pending_deep) + auto)
            self.pending_deep = []
            risk = novelty_risk(self.plan_["elements"], self.chart)
            self.loop["per_round"].append({"round": r, "pool": len(self.pool), "new_relevant": relevant,
                                           "matches_added": added, "full_texts_read": read, "risk": risk["level"]})
            self.say(f"  -> {relevant} relevant new documents, {added} new matches, {read} full texts read, "
                     f"risk so far: {risk['level']}")
            stale = stale + 1 if relevant < self.cfg.get("min_new_relevant", 3) else 0
            if risk["level"] == "High" and self.confirm_high(risk):
                self.loop["stop_reason"] = f"one document shows every essential feature ({risk['docs'][0]}), confirmed by the auditor"
                break
            if r >= self.cfg.get("max_rounds", 4):
                self.loop["stop_reason"] = "round limit reached"
                break
            if stale >= 2:
                self.loop["stop_reason"] = "saturated: two rounds in a row found almost nothing new"
                break
            if time.time() > self.deadline - 240:
                self.loop["stop_reason"] = "time limit approaching"
                break
            self.say("AG-1 Orchestrator (Opus): deciding the next round")
            dec = self.agent("AG-1", f"round-{r}", A.ORCH_SYS,
                             A.round_prompt(self.plan_["topic"], self.plan_["elements"], self.status(relevant)),
                             A.ROUND_SCHEMA)
            if not dec:
                self.loop["stop_reason"] = "orchestrator failed to decide"
                break
            self.put(f"round/{r}", dec)
            if dec["stop"]:
                self.loop["stop_reason"] = f"orchestrator: {dec['reason']}"
                break
            new = self.run_queries([q["query"] for q in dec["queries"]], f"round {r} query")
            new += self.follow(dec["follow_citations"])
            new += self.hunters(dec["hunters"])
            self.pending_deep = [d for d in dec["deep_read"] if d in self.pool]
            self.say(f"  -> plan: {len(dec['queries'])} queries, {len(dec['follow_citations'])} citation trails, "
                     f"{len(dec['hunters'])} hunters, {len(self.pending_deep)} full texts; {new} new documents")
            if new == 0 and not self.pending_deep:
                self.loop["stop_reason"] = "nothing new to read"
                break

    def check_citations(self, chart: dict, docs: dict) -> dict:
        """AG-9. Audits EVERY match on an essential element (they decide the risk) plus a sample of
        the rest. Matches the auditor rejects are removed from the chart before risk is computed."""
        els = {e["element_id"]: e for e in self.plan_["elements"]}
        items = [{"check_id": f"C{i}", "element_id": eid, "doc_id": h["doc_id"], "match": h["match"],
                  "quote": h["quote"], "element_text": els[eid]["text"], "doc_text": self.text_of(h["doc_id"])}
                 for i, (eid, h) in enumerate((eid, h) for eid, hs in chart.items() for h in hs)]
        core = [it for it in items if els[it["element_id"]]["essential"]]
        rest = [it for it in items if not els[it["element_id"]]["essential"]]
        random.Random(7).shuffle(rest)
        sample = core + rest[: self.cfg.get("citation_sample", 10)]
        if not sample:
            return {"checked": 0, "supported": 0, "rate": None, "failures": []}
        batches = [sample[i:i + 10] for i in range(0, len(sample), 10)]
        self.say(f"AG-9 Citation Checkers (Haiku x{len(batches)}): auditing {len(sample)} matches "
                 f"({len(core)} on essential elements)")

        def one(i):
            out = self.agent("AG-9", f"citation-checker-{i + 1}", A.CHECK_SYS, A.check_prompt(batches[i]),
                             A.CHECK_SCHEMA)
            return (out or {}).get("checks", [])

        with ThreadPoolExecutor(self.cfg.get("max_workers", 6)) as ex:
            checks = {c["check_id"]: c for cs in ex.map(one, range(len(batches))) for c in cs}
        sup = [s for s in sample if checks.get(s["check_id"], {}).get("supported")]
        fails = [{"doc_id": s["doc_id"], "element_id": s["element_id"], "element": s["element_text"],
                  "reason": checks.get(s["check_id"], {}).get("reason", "not checked")}
                 for s in sample if s not in sup]
        for f in fails:  # rejected evidence never reaches the risk rule or the report
            chart[f["element_id"]] = [h for h in chart[f["element_id"]] if h["doc_id"] != f["doc_id"]]
        res = {"checked": len(sample), "supported": len(sup), "removed": len(fails),
               "rate": round(len(sup) / len(sample), 3), "failures": fails}
        self.put("citecheck", res)
        return res


def _essential_check(o: dict) -> list[str]:
    n = sum(e["essential"] for e in o.get("elements", []))
    return [] if 2 <= n <= 4 else [f"{n} elements are marked essential; mark exactly 2-4 (the core idea only)"]


def novelty_risk(elements: list[dict], chart: dict) -> dict:
    """IB-5, computed by code."""
    ess = [e["element_id"] for e in elements if e["essential"]]
    cover: dict[str, dict[str, str]] = {}
    for eid, hits in chart.items():
        for h in hits:
            prev = cover.setdefault(h["doc_id"], {}).get(eid)
            if not prev or RANK[h["match"]] > RANK[prev]:
                cover[h["doc_id"]][eid] = h["match"]
    for did, m in cover.items():
        if all(m.get(e) == "disclosed" for e in ess):
            return {"level": "High", "rule": "one document discloses every essential element",
                    "docs": [did]}
    cands = [d for d in cover if any(e in cover[d] for e in ess)]
    cands.sort(key=lambda d: -sum(e in cover[d] for e in ess))
    cands = cands[:40]
    for n in (1, 2, 3):
        for combo in itertools.combinations(cands, n):
            if all(any(e in cover[d] for d in combo) for e in ess):
                return {"level": "Medium",
                        "rule": f"{n} document(s) together cover every essential element (disclosed or partial)",
                        "docs": list(combo)}
    missing = [e for e in ess if not any(e in m for m in cover.values())]
    return {"level": "Low", "rule": "no set of 3 or fewer documents covers every essential element",
            "docs": [], "uncovered_essential": missing}


def _seed(path: str) -> list[dict]:
    docs = json.load(open(path))
    for d in docs:
        d.pop("fulltext_summary", None)
        m = re.search(r"10\.48550/arxiv\.(\S+)$", (d.get("doi") or "").lower())
        if not d.get("pdf_url") and m:
            d["pdf_url"] = f"https://export.arxiv.org/pdf/{m.group(1)}"
    return docs


def run_mode_b(cfg: dict, root: str) -> str:
    from .render import render
    if not cfg.get("offline"):
        from .harvest import openalex_preflight
        openalex_preflight()
    r = Run(cfg, root)
    t0 = time.time()
    plan = r.plan()
    r.rejected += plan["rejected_queries"]
    if cfg.get("seed_corpus"):
        n = r.add_docs(_seed(cfg["seed_corpus"]), "seed corpus")
        r.say(f"Seed corpus: {n} documents from {cfg['seed_corpus']}")
    if not cfg.get("offline"):
        r.say(f"Initial search: {len(plan['approved_queries'])} queries (before {cfg.get('priority_date')})")
        n = r.run_queries(plan["approved_queries"], "initial search", strict=not cfg.get("seed_corpus"))
        r.say(f"  -> {n} new documents")
    r.loop_rounds()
    r.say(f"Stopped after {r.loop['rounds']} round(s): {r.loop['stop_reason']}")
    chart, by_id = r.chart, r.pool
    cite = r.check_citations(chart, by_id)
    r.say(f"  -> {cite['supported']}/{cite['checked']} supported; {cite.get('removed', 0)} removed from the chart")
    risk = novelty_risk(plan["elements"], chart)
    r.say(f"Novelty risk (code): {risk['level']}")
    r.say("AG-1 Orchestrator (Opus): writing summary and claim-room directions")
    in_chart = {h["doc_id"] for hs in chart.values() for h in hs}
    valid_els = {e["element_id"] for e in plan["elements"]}

    def check_report(o):
        errs = []
        for i, it in enumerate(o["issues"]):
            errs += [f"issue {i + 1}: {d} is not in the chart" for d in it["docs"] if d not in in_chart]
            errs += [f"issue {i + 1}: unknown feature {e}" for e in it["elements"] if e not in valid_els]
        return errs
    rep = r.agent("AG-1", "report", A.ORCH_SYS,
                  A.report_prompt(plan["topic"], plan["elements"], chart, risk, by_id), A.REPORT_SCHEMA,
                  validate=check_report)
    if rep:  # cited IDs must exist
        cited = set(re.findall(r"\[((?:oa|in):[^\]\s]+)\]", json.dumps(rep)))
        bad = cited - set(by_id)
        if bad:
            r.gaps.append(f"report cited unknown documents, removed: {sorted(bad)}")
            rep = json.loads(re.sub(r"\[(?:%s)\]" % "|".join(re.escape(b) for b in bad), "", json.dumps(rep)))
    r.put("report", rep)
    plan["hunters"] = r.loop["hunters"]
    stats = {"docs": len(by_id), "queries": len(r.queries_used),
             "blocked_queries": sum(x["reason"] != "over per-run query limit" for x in r.rejected),
             "capped_queries": sum(x["reason"] == "over per-run query limit" for x in r.rejected),
             "network_calls": r.cache.network_calls, "minutes": round((time.time() - t0) / 60, 1),
             "read_by_agents": len(r.screened),
             "unread": sum(1 for x in r.screened.values() if x.get("unread")),
             "fulltexts_read": len(r.fulltext), "fulltexts_tried": len(r.ft_tried),
             "fulltext_notes": r.ft_tried, "loop": r.loop}
    out = render(r, plan, chart, by_id, risk, cite, rep, stats)
    r.say(f"Done in {stats['minutes']} min, ${r.llm.spent:.2f}. Report: {out}")
    return out


def purge(root: str, client_id: str) -> None:
    """CF-5."""
    path = os.path.join(root, "clients", client_id)
    runs = os.listdir(os.path.join(path, "runs")) if os.path.isdir(os.path.join(path, "runs")) else []
    if shutil.which("ruflo"):
        for run_id in runs:
            subprocess.run(["ruflo", "memory", "purge", "-n", f"ic-{client_id}-{run_id}", "-Q"],
                           capture_output=True, timeout=60)
    shutil.rmtree(path, ignore_errors=True)
    assert not os.path.exists(path)
