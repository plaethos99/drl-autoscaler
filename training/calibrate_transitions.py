"""What does scaling really cost on the Kubernetes tier? Compare recorded AWS runs with the simulator, step by step.

    python training/calibrate_transitions.py ~/results/decisions.sqlite            # measure
    python training/calibrate_transitions.py ~/results/decisions.sqlite --check    # + closed-loop check vs AWS
    python training/calibrate_transitions.py ~/results-resize/decisions.sqlite --tier k8s_resize --mu 5 --fit

calibrate_vm.py fits the latency of a *steady* allocation. This script measures what that leaves out:

1. pod start-up in the runs themselves (steps from the scale-up decision until every pod is ready);
2. the steady latency model again (--fit), now with p95 judged over the 15 s window as on AWS, on replayed runs;
3. the extra p95 in the steps after a pod joins or leaves. Each run is replayed: the simulator gets the recorded
   load (its 5 s shape from the scenario, its level from the recorded req/s) and the recorded number of ready pods,
   and the difference log(measured p95) - log(simulated p95) is
   regressed on "a pod joined / left j steps ago". Load, rising load and falling load are regressors too, so an
   effect of the load that triggered the change is not blamed on the change; the fixed-allocation runs (same load,
   no changes) are what separates the two. 95 % intervals: bootstrap over runs;
4. the scatter that remains (SD of log p95 and its correlation from step to step).

It prints these as profile entries for drl_autoscaler_training.py. --check then plays the two AWS scenarios in the
simulator without and with the measured effects, for every method that ran on AWS, next to the AWS result.
Uses only the simulator part of the training script (numpy, gymnasium); --check also loads the released RL model.
"""
from __future__ import annotations

import argparse
import math
import os
import sqlite3
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
LAGS = 3                 # steps after a change that get their own effect
WINDOW = 3               # p95 and req/s are read over 15 s = 3 steps
# Tier being calibrated, its req/s per unit within the SLA (MU_PER_UNIT) and the base latency; main() sets them.
CFG = dict(tier="k8s", mu=3.9, overhead=60.0)
GRIDS = {"k8s": ((2.0, 2.56, 3.2, 4.0), (0.5, 1.0, 1.5), (2.0, 3.0, 4.5, 6.0, 9.0)),          # lat_mu_ratio, k_s, k_q
         "k8s_resize": ((1.03, 1.15, 1.3, 1.6, 2.0, 2.6), (0.0, 0.25, 0.5), (2.0, 4.5, 6.0, 9.0, 13.0, 18.0))}


def cpu_mu_of(ns) -> float:
    return CFG["mu"] * ns["PROFILES"][CFG["tier"]]["cpu_mu_ratio"]


def load_simulator() -> dict:
    import gymnasium as gym
    from gymnasium import spaces
    src = (ROOT / "training" / "drl_autoscaler_training.py").read_text(encoding="utf-8")
    ns = dict(np=np, math=math, os=os, gym=gym, spaces=spaces)
    exec(compile(src[src.index("# ## 1. Simulation constants"):src.index("# ## 5. Quick sanity")], "simulator", "exec"), ns)
    return ns


def load_runs(db_path: str) -> dict[str, dict]:
    """run_id -> arrays per step: rps, p95, ready pods, asked-for pods before/after the decision."""
    db = sqlite3.connect(f"file:{os.path.abspath(db_path)}?mode=ro", uri=True)
    rows = db.execute("SELECT run_id, rps, p95_ms, units_before, COALESCE(pending, 0), units_after FROM decisions "
                      "WHERE run_id LIKE ? AND run_id NOT LIKE '%calibrate%' AND shadow = 0 "
                      "ORDER BY run_id, step", (CFG["tier"] + "-%",)).fetchall()
    runs: dict[str, list] = {}
    for r in rows:
        runs.setdefault(r[0], []).append([np.nan if x is None else float(x) for x in r[1:]])
    out = {}
    for run_id, v in runs.items():
        a = np.array(v)
        if len(a) >= 20:
            out[run_id] = dict(rps=np.nan_to_num(a[:, 0]), p95=a[:, 1], spec=a[:, 2], pending=a[:, 3],
                               ready=np.maximum(a[:, 2] - a[:, 3], 1), after=a[:, 4])
    return out


def startup_steps(runs) -> list[int]:
    """Steps from a scale-up (nothing else pending, no further change) until no pod is pending."""
    out = []
    for r in runs.values():
        n = len(r["spec"])
        for t in range(n - 1):
            if r["after"][t] > r["spec"][t] and r["pending"][t] == 0:
                for k in range(1, n - t):
                    if r["spec"][t + k] != r["after"][t]:
                        break
                    if r["pending"][t + k] == 0:
                        out.append(k)
                        break
    return out


def users_at(t, scenario):
    if str(ROOT / "loadgen") not in sys.path:
        sys.path.insert(0, str(ROOT / "loadgen"))
    import shapes
    return shapes.users_at(t, scenario)


def step_load(run_id, rps):
    """req/s of each 5 s step. The recorded req/s is a 15 s average, which hides bursts; the scenario's own shape
    puts them back, scaled so that its 15 s average is the recorded one."""
    shape = np.array([users_at(5.0 * t, run_id.split("-")[2]) for t in range(len(rps))])
    avg = np.array([shape[max(0, t - WINDOW + 1):t + 1].mean() for t in range(len(rps))])
    return shape * rps / np.maximum(avg, 1e-6)


def replay(ns, rps, ready, profile, seeds=8):
    """Mean log p95 (15 s window) the simulator predicts for a load and a pod count per step."""
    env = ns["CloudScalingEnv"](CFG["tier"], randomize=False, fixed_pattern="steady")
    env.p = {**env.p, **profile}
    steps, out = min(len(rps), ns["EPISODE_STEPS"]), []
    for seed in range(seeds):
        env.reset(seed=seed)
        env.mu, env.overhead, env.startup = CFG["mu"], CFG["overhead"], 0       # ready pods are given, so no start-up here
        env.units, env.pending = int(ready[0]), []
        env.rps[:steps] = np.maximum(rps[:steps], 0.05)
        out.append(np.log([env.step_target(int(ready[t]))[4]["p95"] for t in range(steps)]))
    return np.mean(out, axis=0)


def design(ns, runs, profile, cpu_mu, max_p95, seeds=8):
    """Regression rows. Measured values of step t+1 describe the window that ends with step t."""
    X, y, group, step = [], [], [], []
    for gi, (run_id, r) in enumerate(runs.items()):
        # Pods that served during step t: the count read at t+1. A removal acts right after the decision at t and a
        # pod that joins (11.7 s = 2.3 steps after the decision) serves most of its first step.
        rps, ready = r["rps"][1:], r["ready"][1:]
        pred = replay(ns, step_load(run_id, rps), ready, profile, seeds)
        n = len(pred)
        change = np.diff(ready, prepend=ready[0])
        since = {}
        for name, hit in (("up", change > 0), ("down", change < 0)):
            c, s = 10 ** 6, []
            for h in hit:
                c = 0 if h else c + 1
                s.append(c)
            since[name] = np.array(s)
        trend = np.diff(rps, prepend=rps[0]) / 10.0               # per 10 req/s
        util = rps / (ready * cpu_mu)
        for t in range(WINDOW - 1, n):
            p95 = r["p95"][t + 1]
            if not p95 > 0 or p95 >= max_p95 or rps[t] <= 0.5 or util[t] >= 0.95:
                continue
            w = slice(t - WINDOW + 1, t + 1)
            tr = float(np.mean(trend[w]))
            X.append([1.0, util[t], max(tr, 0.0), max(-tr, 0.0)]
                     + [float(np.mean(since[k][w] == j)) for k in ("up", "down") for j in range(LAGS)])
            y.append(math.log(p95) - pred[t]); group.append(gi); step.append(t)
    return np.array(X), np.array(y), np.array(group), np.array(step)


OLD = dict(p95_window=False, after_up=(), after_down=(), p95_noise=0.0)         # the simulator of model-v0.3
STEADY = dict(after_up=(), after_down=(), p95_noise=0.0, p95_window=True)      # the steady-state model only


def fit_steady(ns, runs, max_p95=5000.0):
    """Latency parameters that best replay the runs (squared error of log p95), by grid search."""
    # with many runs, every second one is enough and twice as fast
    some = dict(list(runs.items())[::2 if len(runs) > 10 else 1])
    cpu_mu, best = cpu_mu_of(ns), (math.inf, {})
    ratios, k_s, k_q = GRIDS[CFG["tier"]]
    for ratio in ratios:
        for ks in k_s:
            for kq in k_q:
                prof = dict(lat_mu_ratio=ratio, k_service=ks, k_queue=kq)
                _, y, _, _ = design(ns, some, {**STEADY, **prof}, cpu_mu, max_p95, seeds=2)
                mse = float(np.mean(y ** 2))
                if mse < best[0]:
                    best = (mse, prof)
    return best[1], math.sqrt(best[0])


def measure(ns, runs, max_p95=5000.0, boot=300, seed=0, steady=None):
    base = {**STEADY, **(steady or {})}
    cpu_mu = cpu_mu_of(ns)
    X, y, g, s = design(ns, runs, base, cpu_mu, max_p95)
    beta = np.linalg.lstsq(X, y, rcond=None)[0]
    rng, ids, reps = np.random.default_rng(seed), np.unique(g), []
    where = {i: np.flatnonzero(g == i) for i in ids}
    for _ in range(boot):
        idx = np.concatenate([where[i] for i in rng.choice(ids, len(ids))])
        reps.append(np.linalg.lstsq(X[idx], y[idx], rcond=None)[0])
    lo, hi = np.percentile(reps, [2.5, 97.5], axis=0)
    res = y - X @ beta
    pair = (g[1:] == g[:-1]) & (s[1:] == s[:-1] + 1)
    rho = float(np.corrcoef(res[1:][pair], res[:-1][pair])[0, 1])
    return dict(beta=beta, lo=lo, hi=hi, n=len(y), sd=float(res.std()), rho=rho)


def to_profile(m) -> dict:
    """Profile entries; pod-change effects are kept only up to the last lag whose interval is above zero."""
    out = {}
    for name, start in (("after_up", 4), ("after_down", 4 + LAGS)):
        idx = range(start, start + LAGS)
        last = max((j + 1 for j, i in enumerate(idx) if m["lo"][i] > 0), default=0)
        out[name] = tuple(round(max(0.0, float(m["beta"][i])), 2) for i in list(idx)[:last])
    return {**out, "p95_noise": round(m["sd"], 2), "p95_noise_rho": round(max(0.0, m["rho"]), 2)}


def refine(ns, runs, prof, steady=None, rounds=5, max_p95=5000.0):
    """The regression is linear, a 15 s p95 is not (one slow step sets it), so it overstates short effects. Replay
    with the effects switched on and move them until the regression finds nothing left."""
    prof, cpu_mu = dict(prof), cpu_mu_of(ns)
    for _ in range(rounds if prof["after_up"] or prof["after_down"] else 0):
        now = {k: prof[k] for k in ("after_up", "after_down")}
        X, y, _, _ = design(ns, runs, {**STEADY, **(steady or {}), **now}, cpu_mu, max_p95, seeds=4)
        beta = np.linalg.lstsq(X, y, rcond=None)[0]
        for key, start in (("after_up", 4), ("after_down", 4 + LAGS)):
            prof[key] = tuple(max(0.0, v + 0.5 * float(beta[start + j])) for j, v in enumerate(prof[key]))
    return {k: tuple(round(x, 2) for x in v) if isinstance(v, tuple) else v for k, v in prof.items()}


def closed_loop(ns, profile, scenario, method, peak_rps, seeds=30, model=None):
    """Mean SLA violations % and mean ready pods of one method on an AWS scenario, in the simulator."""
    viol, units = [], []
    for seed in range(seeds):
        env = ns["CloudScalingEnv"](CFG["tier"], continuous=True, fixed_pattern="steady")
        env.p = {**env.p, **profile}
        env.reset(seed=seed)
        lo, hi = env.p["startup_steps"]                           # reset() drew it from the same profile
        env.startup = int(env.np_random.integers(lo, hi + 1))
        env.rps[:] = [max(0.5, peak_rps * users_at(5.0 * t, scenario)) for t in range(len(env.rps))]
        env.units, env.pending = (int(method[6:]) if method.startswith("static") else 2), []
        env.win, env.prev_obs_rps = [(env.rps[0], env.overhead, 1.0)] * WINDOW, float(env.rps[0])
        obs = env._obs()
        pol = None
        if method.startswith("hpa"):
            pol = ns["HPABaseline"](target=int(method[3:]) / 100.0)
            pol.reset()
        v, u = [], []
        for _ in range(ns["EPISODE_STEPS"]):
            if method == "rl":
                target = env.total_target + model.decide(obs)[0]
            else:
                target = pol.act(env) if pol else int(method[6:])
            obs, _, _, _, info = env.step_target(target)
            v.append(info["violated"]); u.append(info["units"] + info["pending"])
        viol.append(100.0 * np.mean(v)); units.append(np.mean(u))
    return float(np.mean(viol)), float(np.mean(units))


# SLA violations % and average pods on AWS (docs/aws-results-k8s-v0.3, 5 runs each)
AWS = {("paper5min", "rl"): (19.0, 6.0), ("paper5min", "hpa70"): (50.7, 2.4), ("paper5min", "hpa40"): (26.0, 3.9),
       ("paper5min", "static4"): (26.7, 4.0), ("paper5min", "static6"): (7.7, 6.0),
       ("azure_typical", "rl"): (28.3, 6.0), ("azure_typical", "hpa70"): (62.0, 2.4),
       ("azure_typical", "hpa40"): (38.0, 3.5), ("azure_typical", "static4"): (48.3, 4.0),
       ("azure_typical", "static6"): (15.7, 6.0)}


# Calibration runs of the resize tier (2026-12-29, one run each, 61 users)
AWS_RESIZE = {("paper5min", "static5"): (21.7, 5.0), ("paper5min", "hpa70"): (11.7, 5.1),
              ("azure_typical", "static4"): (56.7, 4.0)}


def check(ns, new, peak_rps, seeds=30):
    model, measured = None, AWS if CFG["tier"] == "k8s" else AWS_RESIZE
    try:
        if CFG["tier"] != "k8s":
            raise ValueError(f"none for {CFG['tier']} yet")
        sys.path.insert(0, str(ROOT / "agent"))
        from autoscaler.modelstore import TrainedModel
        model = TrainedModel("k8s", "plaethos99/drl-autoscaler", "model-v0.3",
                             os.path.expanduser("~/.cache/drl-autoscaler"))
    except Exception as exc:                                      # no torch / no internet: baselines only
        print("RL model not available, checking the baselines only:", exc)
    print("\nSLA violations % (avg pods)   AWS          steady model    with measured effects")
    err = [[], []]
    for (scen, method), (viol, pods) in measured.items():
        if method == "rl" and model is None:
            continue
        cells = [closed_loop(ns, prof, scen, method, peak_rps, seeds, model) for prof in (OLD, new)]
        for e, c in zip(err, cells):
            e.append(abs(c[0] - viol))
        print(f"{scen:14s} {method:8s}   {viol:5.1f} ({pods:.1f})   "
              + "   ".join(f"{v:5.1f} ({u:.1f})   " for v, u in cells))
    print(f"mean absolute error of the violations: steady model {np.mean(err[0]):.1f}, with measured effects {np.mean(err[1]):.1f} points")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("db")
    ap.add_argument("--check", action="store_true", help="closed-loop simulation of the AWS runs")
    ap.add_argument("--peak-rps", type=float, default=31 / 1.25, help="31 Locust users, ~1 request per 1.25 s")
    ap.add_argument("--tier", default=CFG["tier"], choices=sorted(GRIDS))
    ap.add_argument("--mu", type=float, default=CFG["mu"], help="req/s per unit within the SLA (MU_PER_UNIT)")
    ap.add_argument("--overhead", type=float, default=CFG["overhead"], help="base latency, ms (calibrate_vm.py)")
    ap.add_argument("--fit", action="store_true", help="also refit the steady latency parameters (about a minute)")
    a = ap.parse_args(argv)
    CFG.update(tier=a.tier, mu=a.mu, overhead=a.overhead)
    ns, runs = load_simulator(), load_runs(a.db)
    print(f"{len(runs)} runs, {sum(len(r['spec']) for r in runs.values())} steps")

    st = startup_steps(runs)
    counts = {k: st.count(k) for k in sorted(set(st))}
    if st:
        print(f"pod start-up, steps of 5 s until ready: {counts}  (median {np.median(st):.0f}, "
              f"10-90 % {np.percentile(st, 10):.0f}-{np.percentile(st, 90):.0f}, n={len(st)})")
    steady = {}
    if a.fit:
        _, y, _, _ = design(ns, runs, STEADY, cpu_mu_of(ns), 5000.0)
        steady, rmse = fit_steady(ns, runs)
        print(f"steady latency model: RMSE(log) {math.sqrt(np.mean(y ** 2)):.2f} now, {rmse:.2f} with {steady}")
    m = measure(ns, runs, steady=steady)
    print(f"extra log p95 vs the steady model, {m['n']} steps (95 % interval over runs):")
    names = ["constant", "utilisation", "load rising /10 rps", "load falling /10 rps"] + [
        f"{w} {j * 5}-{j * 5 + 5} s ago" for w in ("units added", "removed") for j in range(LAGS)]
    for i, name in enumerate(names):
        print(f"  {name:22s} {m['beta'][i]:+.2f}  [{m['lo'][i]:+.2f}, {m['hi'][i]:+.2f}]"
              + (f"   p95 x{math.exp(m['beta'][i]):.2f}" if i >= 4 else ""))
    print(f"scatter left: SD {m['sd']:.2f} (log), step-to-step correlation {m['rho']:.2f}")
    new = {"p95_window": True, **steady, **refine(ns, runs, to_profile(m), steady)}
    if st:
        new["startup_steps"] = (int(np.percentile(st, 10)), int(np.percentile(st, 90)))
    if a.tier == "k8s_resize":            # applied by the next reading = no delay in the simulator
        new["startup_steps"] = (0, 0)
    print("profile:", new)
    if a.check:
        check(ns, new, a.peak_rps)


if __name__ == "__main__":
    main()
