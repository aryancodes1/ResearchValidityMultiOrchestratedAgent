"""CLI: python -m inventcheck check --config runs/demo.yaml | purge <client_id>"""
from __future__ import annotations

import argparse
import os
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="inventcheck")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="Mode B: invention check")
    c.add_argument("--config", required=True)
    p = sub.add_parser("purge", help="delete every file of a client (CF-5)")
    p.add_argument("client_id")
    a = ap.parse_args(argv)
    from .llm import load_dotenv
    load_dotenv(os.path.join(ROOT, ".env"))
    if a.cmd == "check":
        from .pipeline import run_mode_b
        with open(a.config) as f:
            cfg = yaml.safe_load(f)
        if not os.path.isabs(cfg["disclosure"]):
            cfg["disclosure"] = os.path.join(ROOT, cfg["disclosure"])
        run_mode_b(cfg, ROOT)
    elif a.cmd == "purge":
        from .pipeline import purge
        purge(ROOT, a.client_id)
        print(f"purged {a.client_id}")


if __name__ == "__main__":
    sys.exit(main())
