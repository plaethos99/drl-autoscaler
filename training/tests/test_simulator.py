"""Simulator checks that run in GitHub Actions without PyTorch or Stable-Baselines3.

Only the simulator part of drl_autoscaler_training.py (sections 1-3) is executed, not the training.
"""
import math
import os
from pathlib import Path

import gymnasium as gym
import numpy as np
import pytest
from gymnasium import spaces

SRC = (Path(__file__).resolve().parents[1] / "drl_autoscaler_training.py").read_text(encoding="utf-8")
START, END = "# ## 1. Simulation constants", "# ## 4. Baselines"
NS = dict(np=np, math=math, os=os, gym=gym, spaces=spaces)
exec(compile(SRC[SRC.index(START):SRC.index(END)], "simulator", "exec"), NS)
Env, PROFILES = NS["CloudScalingEnv"], NS["PROFILES"]


@pytest.mark.parametrize("mode", ["k8s", "k8s_resize", "vm", "function"])
def test_episode_runs_and_observations_are_finite(mode):
    env = Env(mode=mode, continuous=True)
    obs, _ = env.reset(seed=1)
    assert obs.shape == (9,)
    for _ in range(NS["EPISODE_STEPS"]):
        obs, reward, term, trunc, info = env.step(env.action_space.sample())
        assert np.isfinite(obs).all() and math.isfinite(reward)
    assert trunc


def test_azure_trace_patterns_are_loaded_and_split_by_time():
    import csv
    import gzip
    windows = NS["TRACE_WINDOWS"]
    assert len(windows["train"]) > 100 and len(windows["test"]) > 50
    assert "azure_trace" in NS["TRAIN_PATTERNS"] and "azure_trace_test" in NS["HELDOUT_PATTERNS"]
    assert "azure_trace_test" not in NS["TRAIN_PATTERNS"]
    rows = list(csv.DictReader(gzip.open(Path(__file__).resolve().parents[1] / "data" / NS["TRACE_FILE"], "rt")))
    last_train = max(int(r["start_s"]) for r in rows if r["split"] == "train")
    first_test = min(int(r["start_s"]) for r in rows if r["split"] == "test")
    assert last_train < first_test                            # held-out windows come strictly later
    rng = np.random.default_rng(0)
    for pattern in ("azure_trace", "azure_trace_test"):
        rps = NS["gen_workload"](pattern, NS["EPISODE_STEPS"], 20.0, rng)
        assert rps.shape == (NS["EPISODE_STEPS"],) and rps.min() >= 0.5 and rps.max() <= 22.0
    env = Env(mode="vm", patterns=["azure_trace"])
    env.reset(seed=3)
    assert env.pattern == "azure_trace"


def test_observation_has_no_lookahead():
    """A spike that starts at step k must not be visible in the observation taken before step k runs."""
    env = Env(mode="vm", randomize=False, fixed_pattern="steady")
    env.reset(seed=0)
    env.rps[:] = 2.0
    env.rps[10:] = 25.0
    for _ in range(10):
        obs, *_ = env.step(2)                 # discrete action 2 = no change
    cap = PROFILES["vm"]["max_units"] * env.mu
    assert obs[4] < 4.0 / cap                 # still the quiet rate after 10 quiet steps
    obs, *_ = env.step(2)                     # the first spike step happens now
    assert obs[4] > 4.0 / cap                 # and only now shows up (partly, 15 s window)


def test_vm_latency_matches_aws_calibration():
    """Medians measured on AWS (docs/aws-results-2026-11-26, training/calibrate_vm.py): about 205 ms at
    4 units and 4.5 req/s, about 89 ms at 8 units and 4.5 req/s, about 356 ms at 8 units and 25 req/s."""
    env = Env(mode="vm", randomize=False, fixed_pattern="steady")
    env.reset(seed=0)
    env.mu, env.overhead = 3.9, 15.0          # fitted centre values

    def p95_at(units, rps, steps=8):
        env.units, env.queue, env.pending = units, 0.0, []
        env.rps[:] = rps
        env.t = 0
        vals = []
        for _ in range(steps):
            _, _, _, _, info = env.step_target(units)
            vals.append(info["p95"])
        return float(np.median(vals))

    assert 120 < p95_at(4, 4.5) < 320
    assert 50 < p95_at(8, 4.5) < 160
    assert 250 < p95_at(8, 25.0) < 800        # near 80 % utilisation, so Poisson noise matters
    assert p95_at(8, 4.5) < p95_at(4, 4.5)     # more CPU makes each request faster


def test_k8s_latency_matches_aws_calibration():
    """AWS k3s testbed (2026-11-27): 3.9 req/s per 0.1-vCPU pod within the 500 ms SLA (MU_PER_UNIT), about
    120-150 ms at light load, CPU for ~7.2 req/s per pod; beyond that the backlog grows."""
    p = PROFILES["k8s"]
    assert p["max_units"] == 8 and p["latency"] == "random"
    env = Env(mode="k8s", randomize=False, fixed_pattern="steady")
    env.reset(seed=0)
    env.mu, env.overhead = 3.9, 60.0          # calibrated centre values
    env.p = {**env.p, "after_up": (), "p95_noise": 0.0}      # the steady-state model without the measured scatter

    def run(units, rps, steps=8):
        env.units, env.queue, env.pending = units, 0.0, []
        env.rps[:] = rps
        env.t = 0
        infos = [env.step_target(units)[4] for _ in range(steps)]
        return float(np.median([i["p95"] for i in infos])), infos

    assert 100 < run(4, 2.0)[0] < 220                       # light load
    assert 330 < run(4, 4 * 3.9)[0] < 750                   # at MU_PER_UNIT per pod: around the SLA
    assert run(8, 4 * 3.9)[0] < run(4, 4 * 3.9)[0]          # more pods -> less queueing
    assert env.cpu_mu == pytest.approx(3.9 * 1.86)
    _, infos = run(4, 4 * 7.25 * 1.3, steps=12)              # 30 % above CPU capacity: backlog builds up
    assert infos[-1]["p95"] > 1000 and env.queue > 100       # (p95 soon reaches the 10 s client timeout)
    assert env.last["cpu_demand"] <= 1.0                     # request = limit: HPA never sees > 100 %


def test_k8s_new_pods_start_after_a_delay():
    env = Env(mode="k8s", randomize=False, fixed_pattern="steady")
    env.reset(seed=0)
    env.units, env.pending = 2, []
    _, _, _, _, info = env.step_target(4)
    assert info["units"] == 2 and info["pending"] == 2       # startup_steps lower bound is 2 steps (10 s)
    env.step_target(4)
    _, _, _, _, info = env.step_target(4)
    assert info["units"] == 4 and info["pending"] == 0


def test_k8s_simulator_reproduces_the_aws_violations():
    """AWS (docs/aws-results-k8s-v0.3): static 4 pods 26.7 %, static 6 pods 7.7 % on paper5min; 48.3 and 15.7 % on real
    traffic. The simulator must stay in that region, and a fixed 6 pods must not look nearly free of violations."""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import calibrate_transitions as ct
    ns = ct.load_simulator()
    v = {(s, m): ct.closed_loop(ns, {}, s, m, 24.8, seeds=20)[0]
         for s in ("paper5min", "azure_typical") for m in ("static4", "static6")}
    assert 20 < v["paper5min", "static4"] < 40 and 7 < v["paper5min", "static6"] < 24
    assert 24 < v["azure_typical", "static4"] < 55 and 8 < v["azure_typical", "static6"] < 24


def test_a_new_pod_costs_latency_and_removing_one_does_not():
    env = Env(mode="k8s", randomize=False, fixed_pattern="steady")
    env.p = {**env.p, "p95_noise": 0.0, "p95_window": False}
    env.reset(seed=0)
    env.mu, env.overhead, env.startup = 3.9, 60.0, 1
    env.rps[:] = 8.0
    env.units, env.pending = 5, []
    p95 = [env.step_target(n)[4]["p95"] for n in (5, 5, 6, 6, 6, 5, 5)]
    assert p95[3] > 1.4 * p95[1]            # the step in which the sixth pod starts to serve
    assert p95[5] < 1.4 * p95[1]            # the step after removing it


def test_resizing_a_running_pod_acts_at_once_and_costs_the_same_per_unit():
    env = Env(mode="k8s_resize", randomize=False, fixed_pattern="steady")
    env.reset(seed=0)
    env.units = 2
    info = env.step_target(6)[4]
    assert info["units"] == 6 and info["pending"] == 0
    assert PROFILES["k8s_resize"]["unit_cost"] == PROFILES["k8s"]["unit_cost"]
