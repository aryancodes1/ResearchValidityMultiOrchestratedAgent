"""CLI.

  inventcheck check --disclosure idea.md [--priority-date 2026-12-19] [--client name] [--run-id r1]
                    [--provider anthropic|openai|gemini|groq] [--quick]
  inventcheck check --config runs/demo.yaml
  inventcheck purge <client_id>
  inventcheck doctor

Data (client folders, reports, caches) lives in the data home: $INVENTCHECK_HOME, else
~/.inventcheck. It is kept apart from the code so plugin updates never touch client files.
Keys load from .env in the current folder, then the data home, then the code folder.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import shutil
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # code


def data_home() -> str:
    home = os.path.expanduser(os.environ.get("INVENTCHECK_HOME") or "~/.inventcheck")
    os.makedirs(home, exist_ok=True)
    return home


def _resolve(path: str) -> str:
    for base in (os.environ.get("INVENTCHECK_CWD") or os.getcwd(), data_home(), ROOT):
        p = path if os.path.isabs(path) else os.path.join(base, path)
        if os.path.exists(p):
            return os.path.abspath(p)
    raise SystemExit(f"file not found: {path}")


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40] or "client"


def doctor() -> int:
    from .llm import PROVIDERS, resolve_provider, models_for
    ok = True
    print(f"code:      {ROOT}\ndata home: {data_home()}")
    p = resolve_provider()
    print(f"LLM:       provider={p} models={models_for(p)}")
    if p == "anthropic" and not os.environ.get("ANTHROPIC_API_KEY"):
        if shutil.which("claude"):
            print("           using the signed-in `claude` CLI (no API key set)")
        else:
            ok = False
            print("  !! no LLM key and no `claude` CLI: set ANTHROPIC_API_KEY, OPENAI_API_KEY, "
                  "GEMINI_API_KEY or GROQ_API_KEY")
    for env, label in [("OPENALEX_API_KEY", "papers: free key recommended (~100 searches/day without)"),
                       ("LENS_API_KEY", "Indian patents: skipped without it")]:
        print(f"{env:17s} {'set' if os.environ.get(env) else 'not set'}  ({label})")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="inventcheck")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="Mode B: check an invention against papers and Indian patents")
    c.add_argument("--config")
    c.add_argument("--disclosure", help="Markdown/text file describing the invention")
    c.add_argument("--priority-date", help="YYYY-MM-DD; only prior art before it counts (default: today)")
    c.add_argument("--client", help="client/project id (default: from the file name)")
    c.add_argument("--run-id", help="default: timestamp")
    c.add_argument("--provider", choices=["anthropic", "openai", "gemini", "groq"])
    c.add_argument("--quick", action="store_true", help="fewer searches (fits the no-key OpenAlex allowance)")
    c.add_argument("--workers", type=int, help="agents run at the same time (default 6; raise if your provider's rate limits allow)")
    c.add_argument("--max-rounds", type=int, help="search rounds the orchestrator may run (default 4)")
    c.add_argument("--seed-corpus", help="start from a previous run's data/corpus.json")
    c.add_argument("--offline", action="store_true", help="no new searches (use with --seed-corpus)")
    p = sub.add_parser("purge", help="delete every file of a client (CF-5)")
    p.add_argument("client_id")
    sub.add_parser("doctor", help="show which keys and providers are set up")
    a = ap.parse_args(argv)

    from .llm import load_dotenv
    for base in (os.environ.get("INVENTCHECK_CWD") or os.getcwd(), data_home(), ROOT):
        load_dotenv(os.path.join(base, ".env"))

    if a.cmd == "doctor":
        return doctor()
    if a.cmd == "purge":
        from .pipeline import purge
        purge(data_home(), a.client_id)
        print(f"purged {a.client_id}")
        return 0

    from .pipeline import run_mode_b
    if a.config:
        with open(_resolve(a.config)) as f:
            cfg = yaml.safe_load(f)
    elif a.disclosure:
        cfg = {}
    else:
        ap.error("check needs --disclosure FILE or --config FILE")
    if a.disclosure:
        cfg["disclosure"] = a.disclosure
    cfg["disclosure"] = _resolve(cfg["disclosure"])
    cfg.setdefault("client_id", a.client or _slug(os.path.splitext(os.path.basename(cfg["disclosure"]))[0]))
    if a.client:
        cfg["client_id"] = a.client
    if a.run_id:
        cfg["run_id"] = a.run_id
    if a.priority_date:
        cfg["priority_date"] = a.priority_date
    cfg.setdefault("priority_date", dt.date.today().isoformat())
    if a.provider:
        cfg["llm_provider"] = a.provider
    if a.quick:
        cfg.update(initial_queries=15, max_queries=30, max_rounds=3, max_deep_reads=8)
    if a.max_rounds:
        cfg["max_rounds"] = a.max_rounds
    if a.workers:
        cfg["max_workers"] = max(1, min(a.workers, 32))
    if a.seed_corpus:
        cfg["seed_corpus"] = _resolve(a.seed_corpus)
    if a.offline:
        cfg["offline"] = True
    from .harvest import HarvestError
    from .llm import LLMError
    try:
        run_mode_b(cfg, data_home())
    except HarvestError as e:
        print(f"\nRUN STOPPED (search): {e}\n"
              "If this is OpenAlex HTTP 429 'Insufficient budget', the free no-key daily allowance is "
              "used up: set OPENALEX_API_KEY (free at openalex.org) or retry after the daily reset.",
              file=sys.stderr)
        return 2
    except LLMError as e:
        print(f"\nRUN STOPPED (LLM): {e}\nRun `inventcheck doctor` to check providers and keys.",
              file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
