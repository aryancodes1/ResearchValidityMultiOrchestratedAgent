"""AT-2 benchmark: does Mode B find what the patent examiner cited?

For each patent in bench/data/answer_key.json:
  1. Treat title + claim 1 as a new client invention, with the patent's priority date.
  2. Run Mode B (inventcheck) on it.
  3. Rank everything the run found (chart matches first, then text similarity to the claim).
  4. recall@20 = examiner-cited references found in our top 20 / examiner-cited references.

Two scores:
  - paper recall: against examiner-cited papers only (what a paper-only tool could find)
  - full recall:  against ALL examiner-cited references, patents included (the real bar)

Usage: python3 -m bench.run [--limit N] [--max-queries Q] [--max-hunter-queries H]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time

from inventcheck.harvest import doc_text
from inventcheck.pipeline import RANK, Run, run_mode_b

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
K = 20


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower()).split().__str__()


def _tokens(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", (s or "").lower())


def npl_matches(npl_text: str, title: str) -> bool:
    """Does an examiner's free-text paper citation refer to this paper title?
    True if >= 85% of the title's words (min 4 words) appear in order-insensitive form in the
    citation, or the whole normalized title is a substring of it."""
    t, n = _tokens(title), _tokens(npl_text)
    if len(t) < 4:
        return False
    if " ".join(t) in " ".join(n):
        return True
    ns = set(n)
    return sum(w in ns for w in t) / len(t) >= 0.85


def ranked_docs(run_dir: str) -> list[dict]:
    chart = json.load(open(os.path.join(run_dir, "data", "chart.json")))
    corpus = {d["doc_id"]: d for d in json.load(open(os.path.join(run_dir, "data", "corpus.json")))}
    score: dict[str, float] = {}
    for hits in chart.values():
        for h in hits:
            score[h["doc_id"]] = score.get(h["doc_id"], 0) + RANK[h["match"]]
    top = sorted(score, key=lambda d: -score[d])
    return [corpus[d] for d in top if d in corpus]


def fill_by_similarity(run: Run, ranked: list[dict], corpus: list[dict], claim: str) -> list[dict]:
    have = {d["doc_id"] for d in ranked}
    extra = [d for d in run.rank(corpus, claim, K * 2) if d["doc_id"] not in have]
    return (ranked + extra)[:K]


def score_one(p: dict, top: list[dict]) -> dict:
    exam_papers = [n["text"] for n in p["cited_npl"] if n["examiner"] and n["paper"]]
    exam_patents = sorted({c["pub"] for c in p["cited_patents"] if c["examiner"]})
    found_papers = [t for t in exam_papers if any(npl_matches(t, d["title"]) for d in top)]
    digits = lambda x: re.sub(r"\D", "", re.sub(r"[A-Z]\d?$", "", x))  # US11217781B2 -> 11217781
    top_pats = {digits(d["doc_id"][3:]) for d in top if d["doc_id"].startswith("us:")}
    found_patents = [x for x in exam_patents if x.startswith("US") and digits(x) in top_pats]
    n_all = len(exam_papers) + len(exam_patents)
    return {
        "pub": p["pub"], "title": p["title"], "priority_date": p["priority_date"],
        "examiner_papers": len(exam_papers), "found_papers": len(found_papers),
        "examiner_patents": len(exam_patents), "found_patents": len(found_patents),
        "paper_recall": round(len(found_papers) / len(exam_papers), 3) if exam_papers else None,
        "full_recall": round((len(found_papers) + len(found_patents)) / n_all, 3) if n_all else None,
        "found_paper_citations": found_papers,
        "missed_paper_citations": [t for t in exam_papers if t not in found_papers],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--max-queries", type=int, default=40)
    ap.add_argument("--max-hunter-queries", type=int, default=20)
    ap.add_argument("--tag", default=time.strftime("%Y%m%d-%H%M"))
    ap.add_argument("--pubs", nargs="*", help="only these patent numbers")
    a = ap.parse_args()
    from inventcheck.llm import load_dotenv
    load_dotenv(os.path.join(ROOT, ".env"))
    from bench.answer_key import parse
    key = [parse(p["pub"]) for p in json.load(open(os.path.join(ROOT, "bench", "data", "answer_key.json")))]
    key = [p for p in key if (not a.pubs or p["pub"] in a.pubs)
           and sum(n["examiner"] and n["paper"] for n in p["cited_npl"]) >= 1][: a.limit]
    os.makedirs(os.path.join(ROOT, "bench", "clients"), exist_ok=True)
    results = []
    out_path = os.path.join(ROOT, "bench", "data", f"results-{a.tag}.json")
    for i, p in enumerate(key, 1):
        print(f"\n=== [{i}/{len(key)}] {p['pub']} {p['title'][:70]} (priority {p['priority_date']})")
        disc = os.path.join(ROOT, "bench", "clients", f"{p['pub']}.md")
        open(disc, "w").write(f"# {p['title']}\n\n{p['claim1']}\n")
        cfg = {"client_id": f"bench-{p['pub']}", "run_id": a.tag, "disclosure": disc,
               "priority_date": p["priority_date"], "from_year": 1990, "per_query": 25, "max_corpus": 500,
               "candidates_per_element": 15, "citation_sample": 6, "max_workers": 8, "budget_usd": 3,
               "max_minutes": 15, "initial_queries": a.max_queries,
               "max_queries": a.max_queries + a.max_hunter_queries}
        try:
            run_mode_b(cfg, ROOT)
        except Exception as e:
            print(f"  !! run failed: {e}")
            results.append({"pub": p["pub"], "error": str(e)[:300]})
            json.dump(results, open(out_path, "w"), indent=1)
            if "budget" in str(e).lower() or "half the searches" in str(e):
                print("  stopping: search budget exhausted")
                break
            continue
        run_dir = os.path.join(ROOT, "clients", cfg["client_id"], "runs", a.tag)
        r = Run.__new__(Run)  # only need .rank()
        corpus = json.load(open(os.path.join(run_dir, "data", "corpus.json")))
        top = fill_by_similarity(r, ranked_docs(run_dir), corpus, p["title"] + " " + p["claim1"])
        res = score_one(p, top)
        res["cost_usd"] = json.load(open(os.path.join(run_dir, "run.log.json")))["summary"]["total_cost_usd"]
        res["corpus"] = len(corpus)
        results.append(res)
        json.dump(results, open(out_path, "w"), indent=1)
        print(f"  paper recall@{K}: {res['found_papers']}/{res['examiner_papers']}   "
              f"full recall@{K}: {res['found_papers'] + res['found_patents']}/"
              f"{res['examiner_papers'] + res['examiner_patents']}")
    ok = [r for r in results if "error" not in r]
    if ok:
        pr = [r["paper_recall"] for r in ok if r["paper_recall"] is not None]
        fr = [r["full_recall"] for r in ok if r["full_recall"] is not None]
        summary = {"patents_run": len(ok), "failed": len(results) - len(ok),
                   "mean_paper_recall@20": round(sum(pr) / len(pr), 3) if pr else None,
                   "mean_full_recall@20": round(sum(fr) / len(fr), 3) if fr else None,
                   "total_cost_usd": round(sum(r["cost_usd"] for r in ok), 3)}
        print("\nSUMMARY", json.dumps(summary, indent=1))
        json.dump({"summary": summary, "results": results}, open(out_path, "w"), indent=1)


if __name__ == "__main__":
    main()
