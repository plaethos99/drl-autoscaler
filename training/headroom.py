"""Can any autoscaler beat a fixed allocation of the same cost on the Kubernetes tier? Reference rules, no training.

    python training/headroom.py                 # pods (tier k8s)
    python training/headroom.py k8s_resize      # one pod, CPU resized in place

Plays two rule-based scalers in the simulator: "foresight" knows the future load (the best any autoscaler could hope
for with this rule), "reactive" sees only the past 15 s, like a real controller. Both ask for enough pods to keep
the load per pod below a limit over a look-ahead / hold time; limit and hold are swept, and every setting is compared
with the fixed allocation of the same average cost. Three pod start-up conditions:

  measured   pods as measured on AWS: ready after 2-4 steps, p95 doubled in a new pod's first 5 s
  warmed     same start-up time, but a new pod is warmed up before it gets traffic (no p95 penalty)
  in-place   CPU changes take effect at once and cost nothing (resizing running pods, as on the VM tier)
"""
from __future__ import annotations

import math
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import calibrate_transitions as ct

TIER = sys.argv[1] if len(sys.argv) > 1 else "k8s"
VARIANTS = {"measured": {}}
if TIER == "k8s":
    VARIANTS.update({"warmed": dict(after_up=()), "in-place": dict(after_up=(), startup_steps=(0, 0))})
# load per unit the rules aim for, as a share of what one unit serves within the SLA
LIMITS, HOLDS, EPISODES = (0.4, 0.5, 0.6, 0.7, 0.85, 1.0), (1, 4, 10), 20


def play(ns, profile, pattern, seed, rule):
    env = ns["CloudScalingEnv"](TIER, continuous=True, fixed_pattern=pattern)
    env.p = {**env.p, **profile}
    env.reset(seed=seed)
    kind, limit, hold = rule
    v = u = reward = 0.0
    seen = [env.rps[0]]
    for t in range(ns["EPISODE_STEPS"]):
        if kind == "static":
            target = limit
        else:
            load = env.rps[t:t + env.startup + hold].max() if kind == "foresight" else max(seen[-hold:])
            want = int(np.clip(math.ceil(load / (limit * float(np.mean(env.p["mu"])))), 1, 8))
            target = env.total_target + int(np.clip(want - env.total_target, -2, 2))      # same step limit as RL
        _, r, _, _, info = env.step_target(target)
        seen.append(float(np.mean([w[0] for w in env.win])))
        v += info["violated"]; u += info["units"] + info["pending"]; reward += r
    n = ns["EPISODE_STEPS"]
    return 100.0 * v / n, u / n, reward


def job(args):
    variant, pattern = args
    ns = ct.load_simulator()
    rules = ([("static", n, 0) for n in range(3, 9)]
             + [(k, lim, h) for k in ("foresight", "reactive") for lim in LIMITS for h in HOLDS])
    return variant, pattern, {r: np.mean([play(ns, VARIANTS[variant], pattern, 10_000 + e, r)
                                          for e in range(EPISODES)], axis=0) for r in rules}


def main():
    ns = ct.load_simulator()
    patterns = ns["TRAIN_PATTERNS"] + ns["HELDOUT_PATTERNS"]
    with ProcessPoolExecutor() as pool:
        out = list(pool.map(job, [(v, p) for v in VARIANTS for p in patterns]))
    groups = {"all patterns": patterns, "paper5min": ["paper5min"], "real traffic": ["azure_trace_test"]}
    print("best setting of each rule vs the fixed allocation of the same cost (SLA violations %)")
    for variant in VARIANTS:
        for name, pats in groups.items():
            res = [r for v, p, r in out if v == variant and p in pats]
            mean = {rule: np.mean([r[rule] for r in res], axis=0) for rule in res[0]}
            xs = [mean["static", n, 0][1] for n in range(3, 9)]
            cells = []
            for kind in ("foresight", "reactive"):
                best = None
                for rule, (viol, units, rew) in mean.items():
                    if rule[0] == kind and xs[0] <= units <= xs[-1]:
                        same = float(np.interp(units, xs, [mean["static", n, 0][0] for n in range(3, 9)]))
                        gain = same - viol
                        if best is None or gain > best[0]:
                            best = (gain, viol, same, units, rule[1:])
                cells.append(f"{kind}: {best[1]:5.1f} vs {best[2]:5.1f} at {best[3]:.1f} pods {best[4]}" if best else kind)
            br = {k: max(m[2] for r, m in mean.items() if r[0] == k) for k in ("static", "foresight", "reactive")}
            print(f"{variant:9s} {name:13s} " + " | ".join(cells)
                  + "  || best reward " + " ".join(f"{k} {x:.1f}" for k, x in br.items()))


if __name__ == "__main__":
    main()
