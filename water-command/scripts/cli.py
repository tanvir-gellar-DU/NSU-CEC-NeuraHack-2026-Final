"""Command-line ingest / replay / inspection.

  python -m scripts.cli seed                 # (re)load Data_Pack baseline + generated history
  python -m scripts.cli invalid              # run invalid_ingest.csv rejection test
  python -m scripts.cli replay B C           # replay scenarios (any of A B C D E), in order
  python -m scripts.cli holdout              # optional holdout self-test
  python -m scripts.cli ingest dma_metrics path/to/file.csv
  python -m scripts.cli queue [--top 5]      # print the fused ranked queue

Against a running server use --api http://localhost:8000 (replay/invalid/queue) so the UI updates live.
"""
import argparse
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _post(api, path):
    req = urllib.request.Request(api.rstrip("/") + path, method="POST", data=b"")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def _get(api, path):
    with urllib.request.urlopen(api.rstrip("/") + path, timeout=60) as r:
        return json.loads(r.read())


def print_queue(items, top):
    print(f"{'#':>2} {'DMA':12} {'score':>6} {'conf':>5} {'band':7} {'review':6} pattern / next step")
    for it in items[:top]:
        print(f"{it['rank']:>2} {it['dma_id']:12} {it['priority_score']:6.1f} {it['confidence']:5.2f} "
              f"{it['confidence_band']:7} {'YES' if it['review_required'] else '':6} {it['pattern_label']}"
              f"\n{'':40}→ {it['next_safe_step']['action']}  [{', '.join(r for r in it['rules_fired'] if r != 'R-NO-AUTO-DISPATCH')}]")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api", help="base URL of a running server (otherwise operate on the local DB)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("seed")
    sub.add_parser("invalid")
    sub.add_parser("holdout")
    r = sub.add_parser("replay")
    r.add_argument("scenarios", nargs="+")
    i = sub.add_parser("ingest")
    i.add_argument("entity")
    i.add_argument("path")
    q = sub.add_parser("queue")
    q.add_argument("--top", type=int, default=8)
    a = ap.parse_args()

    if a.api:
        if a.cmd == "seed":
            print(_post(a.api, "/api/admin/reset"))
        elif a.cmd == "invalid":
            print(json.dumps(_post(a.api, "/api/ingest-tests/invalid"), indent=2))
        elif a.cmd == "holdout":
            print(json.dumps(_post(a.api, "/api/ingest-tests/holdout"), indent=2))
        elif a.cmd == "replay":
            for s in a.scenarios:
                res = _post(a.api, f"/api/scenarios/{s.upper()}/replay")
                print(f"== scenario {s.upper()}: {res['title']}")
        elif a.cmd == "queue":
            print_queue(_get(a.api, "/api/queue")["items"], a.top)
        else:
            sys.exit("ingest via --api: use the UI or POST /api/ingest/{entity}")
        if a.cmd in ("replay", "holdout"):
            print_queue(_get(a.api, "/api/queue")["items"], 5)
        return

    from app.logging_setup import setup_logging
    setup_logging()
    from app import db
    from app.fusion import engine
    from app.ingest import loaders
    db.init_db()
    if a.cmd != "seed" and db.count("dma") == 0:
        print("database empty -> loading baseline first")
        loaders.load_baseline(reset=True)
    if a.cmd == "seed":
        res = loaders.load_baseline(reset=True)
        print(f"baseline loaded; generated history rows: {res['generated_history_rows']}")
    elif a.cmd == "invalid":
        print(json.dumps(loaders.run_invalid_ingest(), indent=2))
    elif a.cmd == "holdout":
        print(json.dumps(loaders.apply_holdout(), indent=2))
    elif a.cmd == "replay":
        for s in a.scenarios:
            print(f"== scenario {s.upper()}: {loaders.replay(s)['title']}")
    elif a.cmd == "ingest":
        print(json.dumps(loaders.ingest_csv_file(a.entity, Path(a.path)), indent=2))
    if a.cmd in ("queue", "replay", "holdout", "seed"):
        print_queue(engine.compute("cli")["items"], getattr(a, "top", 5))


if __name__ == "__main__":
    main()
