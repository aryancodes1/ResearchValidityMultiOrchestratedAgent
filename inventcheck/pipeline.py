"""Mode B: invention check. Stages: plan -> harvest -> map -> hunt -> risk -> check -> report."""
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

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from . import agents as A
from .guards import check_hits, filter_queries
from .harvest import Cache, HarvestError, dedupe, doc_text, openalex_search, lens_india_search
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
        ok, rejected = filter_queries(all_q, self.disclosure, limit=self.cfg.get("max_queries", 40))  # CF-1, CF-2
        plan["approved_queries"], plan["rejected_queries"] = ok, rejected
        self.put("plan", plan)
        self.put("elements", plan["elements"])
        self.plan_ = plan
        leaks = sum(r["reason"] != "over per-run query limit" for r in rejected)
        self.say(f"  -> {len(ok)} queries approved, {leaks} blocked by the leak check, "
                 f"{len(rejected) - leaks} over the query limit")
        return plan

    def harvest(self, queries: list[str]) -> list[dict]:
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
                raise HarvestError("more than half the searches failed; stopping instead of "
                                   "writing a report on a thin corpus")
        return dedupe(docs)

    def rank(self, docs: list[dict], query: str, k: int) -> list[dict]:
        texts = [doc_text(d) for d in docs]
        vec = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), sublinear_tf=True)
        m = vec.fit_transform(texts + [query])
        sims = cosine_similarity(m[-1], m[:-1]).ravel()
        order = sims.argsort()[::-1][:k]
        return [docs[i] for i in order if sims[i] > 0]

    def map_elements(self, docs: list[dict]) -> dict:
        els = self.plan_["elements"]
        by_id = {d["doc_id"]: d for d in docs}
        k = self.cfg.get("candidates_per_element", 15)

        def one(e):
            cands = self.rank(docs, e["text"] + " " + self.plan_["topic"], k)
            allowed = {d["doc_id"]: doc_text(d) for d in cands}
            out = self.agent("AG-6", f"mapper-{e['element_id']}", A.MAPPER_SYS, A.mapper_prompt(e, cands),
                             A.MAPPER_SCHEMA, validate=lambda o: check_hits(o["hits"], allowed))
            hits = [h for h in (out or {}).get("hits", []) if h["match"] != "not_found"]
            self.put(f"elements/{e['element_id']}/hits", hits)
            return e["element_id"], hits

        self.say(f"AG-6 Element Mappers (Haiku x{len(els)}): in parallel")
        with ThreadPoolExecutor(self.cfg.get("max_workers", 8)) as ex:
            chart = dict(ex.map(one, els))
        return chart

    def hunt(self, docs: list[dict], chart: dict) -> tuple[dict, list[dict]]:
        els, topic = self.plan_["elements"], self.plan_["topic"]
        used = self.plan_["approved_queries"]

        def get_queries(hid):
            out = self.agent("AG-7", f"hunter-{hid}-queries", A.HUNTER_SYS,
                             A.hunter_query_prompt(A.HUNTER_ANGLES[hid], topic, els, used), A.HUNTER_Q_SCHEMA)
            return hid, (out or {}).get("queries", [])

        self.say("AG-7 Prior-Art Hunters (Haiku x2): new search angles")
        with ThreadPoolExecutor(2) as ex:
            hq = dict(ex.map(get_queries, A.HUNTER_ANGLES))
        new_q, rejected = filter_queries([q for qs in hq.values() for q in qs if q not in used],
                                         self.disclosure, limit=self.cfg.get("max_hunter_queries", 20))
        self.plan_["hunter_queries"], self.plan_["hunter_rejected"] = new_q, rejected
        known = {d["doc_id"] for d in docs}
        fresh = [d for d in self.harvest(new_q) if d["doc_id"] not in known]
        self.say(f"  -> {len(new_q)} hunter queries, {len(fresh)} new documents")
        pool = dedupe(docs + fresh)
        whole = " ".join(e["text"] for e in els if e["essential"]) + " " + topic
        # judge the new docs plus any doc in the pool most similar to the whole invention
        top = self.rank(pool, whole, 24)
        halves = [top[:12], top[12:]]

        def judge(i):
            batch = halves[i]
            if not batch:
                return []
            allowed = {d["doc_id"]: doc_text(d) for d in batch}
            valid_els = {e["element_id"] for e in els}
            out = self.agent("AG-7", f"hunter-H{i + 1}-judge", A.HUNTER_SYS, A.judge_prompt(els, batch),
                             A.JUDGE_SCHEMA,
                             validate=lambda o: check_hits(o["hits"], allowed) +
                             [f"unknown element {h['element_id']}" for h in o["hits"]
                              if h["element_id"] not in valid_els])
            return [h for h in (out or {}).get("hits", []) if h["match"] != "not_found"]

        with ThreadPoolExecutor(2) as ex:
            found = [h for hs in ex.map(judge, range(2)) for h in hs]
        added = 0
        for h in found:
            lst = chart.setdefault(h["element_id"], [])
            if not any(x["doc_id"] == h["doc_id"] for x in lst):
                lst.append({k: h[k] for k in ("doc_id", "match", "quote", "difference")} | {"by": "hunter"})
                added += 1
        for eid in chart:
            chart[eid].sort(key=lambda h: -RANK[h["match"]])
        self.put("hunt", {"queries": hq, "hits": found, "added": added})
        self.say(f"  -> hunters added {added} element matches")
        return chart, pool

    def check_citations(self, chart: dict, docs: dict) -> dict:
        """AG-9. Audits EVERY match on an essential element (they decide the risk) plus a sample of
        the rest. Matches the auditor rejects are removed from the chart before risk is computed."""
        els = {e["element_id"]: e for e in self.plan_["elements"]}
        items = [{"check_id": f"C{i}", "element_id": eid, "doc_id": h["doc_id"], "match": h["match"],
                  "quote": h["quote"], "element_text": els[eid]["text"], "doc_text": doc_text(docs[h["doc_id"]])}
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

        with ThreadPoolExecutor(self.cfg.get("max_workers", 8)) as ex:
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


def run_mode_b(cfg: dict, root: str) -> str:
    from .render import render
    r = Run(cfg, root)
    t0 = time.time()
    plan = r.plan()
    r.say(f"Harvest: {len(plan['approved_queries'])} OpenAlex queries (papers before {cfg.get('priority_date')})")
    docs = r.harvest(plan["approved_queries"])[: cfg.get("max_corpus", 500)]
    r.say(f"  -> {len(docs)} unique papers")
    chart = r.map_elements(docs)
    chart, pool = r.hunt(docs, chart)
    by_id = {d["doc_id"]: d for d in pool}
    cite = r.check_citations(chart, by_id)
    r.say(f"  -> {cite['supported']}/{cite['checked']} supported; {cite.get('removed', 0)} removed from the chart")
    risk = novelty_risk(plan["elements"], chart)
    r.say(f"Novelty risk (code): {risk['level']}")
    r.say("AG-1 Orchestrator (Opus): writing summary and claim-room directions")
    rep = r.agent("AG-1", "report", A.ORCH_SYS,
                  A.report_prompt(plan["topic"], plan["elements"], chart, risk, by_id), A.REPORT_SCHEMA)
    if rep:  # OUT-6 style check: cited IDs must exist
        cited = set(re.findall(r"\[((?:oa|in):[^\]\s]+)\]", json.dumps(rep)))
        bad = cited - set(by_id)
        if bad:
            r.gaps.append(f"report cited unknown documents, removed: {sorted(bad)}")
            for b in bad:
                rep["summary"] = rep["summary"].replace(f"[{b}]", "")
    r.put("report", rep)
    rej = plan["rejected_queries"] + plan.get("hunter_rejected", [])
    stats = {"docs": len(pool), "queries": len(plan["approved_queries"]) + len(plan.get("hunter_queries", [])),
             "blocked_queries": sum(x["reason"] != "over per-run query limit" for x in rej),
             "capped_queries": sum(x["reason"] == "over per-run query limit" for x in rej),
             "network_calls": r.cache.network_calls, "minutes": round((time.time() - t0) / 60, 1)}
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
