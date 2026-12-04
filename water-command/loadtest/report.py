"""Turn Locust CSV stats into docs/LOADTEST.md tables. Usage: python loadtest/report.py <prefix> <label> [<prefix> <label> ...]"""
import csv
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path


def table(prefix):
    rows = list(csv.DictReader(open(f"{prefix}_stats.csv")))
    out = ["| Endpoint | Requests | Failures | Error % | RPS | p50 ms | p95 ms | p99 ms | max ms |",
           "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        n, f = int(r["Request Count"]), int(r["Failure Count"])
        name = "**All**" if r["Name"] == "Aggregated" else f"`{r['Name']}`"
        out.append(f"| {name} | {n} | {f} | {100 * f / max(n, 1):.2f} | {float(r['Requests/s']):.1f} | {r['50%']} | "
                   f"{r['95%']} | {r['99%']} | {float(r['Max Response Time']):.0f} |")
    return "\n".join(out)


if __name__ == "__main__":
    args = sys.argv[1:]
    parts = [f"_Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC} on {platform.system()} "
             f"{platform.machine()}, Python {platform.python_version()}_\n"]
    for prefix, label in zip(args[::2], args[1::2]):
        parts.append(f"### {label}\n\n{table(prefix)}\n")
    print("\n".join(parts))
