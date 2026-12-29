"""Step-level view of the test runs: in which 5 s steps p95 is over the SLA, and how many units were set.

    python docs/aws-results-k8s-resize-v0.5/steps.py ~/results-resize/decisions.sqlite 20261229-1324

The second argument is the first run to include (date-time in the run id). One character per step (60 steps):
"slow" = number of runs over the SLA in that step (. = 0), "units" = median units, "load" = mean req/s / 5.
"""
import sqlite3
import statistics as st
import sys

SLA, MU = 500.0, 7.2
db = sqlite3.connect(sys.argv[1])
first = sys.argv[2] if len(sys.argv) > 2 else ""
runs = {}
for (rid,) in db.execute("SELECT run_id FROM runs ORDER BY started"):
    _, pol, scen, stamp = rid.split("-", 3)
    if stamp >= first:
        rows = db.execute("SELECT rps, p95_ms, units_before, units_after FROM decisions WHERE run_id=? ORDER BY step",
                          (rid,)).fetchall()
        runs.setdefault((scen, pol), []).append(rows)

for scen in sorted({k[0] for k in runs}):
    every = [r for k, v in runs.items() if k[0] == scen for r in v]
    n = max(map(len, every))
    print(f"{scen}\nload  " + "".join(str(min(9, round(st.mean(r[i][0] or 0 for r in every if i < len(r)) / 5)))
                                      for i in range(n)))
    for pol in ("rl", "threshold50", "static5", "static6"):
        rs = runs.get((scen, pol), [])
        if not rs:
            continue
        slow = [sum((r[i][1] or 0) > SLA for r in rs if i < len(r)) for i in range(n)]
        units = [round(st.median(r[i][2] for r in rs if i < len(r))) for i in range(n)]
        steps = [s for r in rs for s in r]
        bad = [s for s in steps if (s[1] or 0) > SLA]
        over = sum(s[0] > s[2] * MU for s in bad)
        full = sum(s[2] >= 8 for s in bad)
        print(f"{pol}: slow {len(bad)}/{len(steps)}, of these load > units x {MU}: {over}, at 8 units: {full}, "
              f"> 1000 ms: {sum(s[1] > 1000 for s in bad)}")
        print("slow  " + "".join(str(s) if s else "." for s in slow) + "\nunits " + "".join(map(str, units)))
