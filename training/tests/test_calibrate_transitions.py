"""The calibration must recover effects that we put into synthetic runs, and find none where there are none."""
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import calibrate_transitions as ct

NS = ct.load_simulator()
SCHEMA = ("CREATE TABLE decisions (run_id TEXT, step INTEGER, shadow INTEGER, rps REAL, p95_ms REAL, "
          "units_before INTEGER, pending INTEGER, units_after INTEGER)")


def fake_db(path, truth, runs=24, seed=0):
    """Runs recorded the way the controller does it: values read at step t+1 describe the 15 s up to step t."""
    rng, db = np.random.default_rng(seed), sqlite3.connect(path)
    db.execute(SCHEMA)
    for i in range(runs):
        static = i % 3 == 0
        env = NS["CloudScalingEnv"]("k8s", randomize=False, fixed_pattern="periodic")
        env.p = {**env.p, **truth}
        env.reset(seed=100 + i)
        env.mu, env.overhead, env.startup = 3.9, 60.0, 2
        env.units, env.pending = 5, []
        env.rps[:] = [25.0 * ct.users_at(5.0 * t, "periodic") for t in range(60)]
        rps, p95 = 0.0, None
        hist, target, hold = [], 5, 0
        for t in range(60):
            before, pending = env.total_target, len(env.pending)
            hold -= 1
            if not static and hold <= 0 and not env.pending:
                target, hold = int(np.clip(before + rng.choice([-2, -1, 1, 2]), 3, 8)), int(rng.integers(4, 9))
            db.execute("INSERT INTO decisions VALUES (?,?,0,?,?,?,?,?)",
                       (f"k8s-{'static5' if static else 'rl'}-periodic-{i:02d}", t, rps, p95, before, pending, target))
            info = env.step_target(target)[4]
            hist = (hist + [(info["arrivals"] / 5.0,)])[-3:]
            rps, p95 = float(np.mean([h[0] for h in hist])), info["p95"]      # p95_window: already over 15 s
    db.commit()
    db.close()


@pytest.fixture(scope="module")
def recovered(tmp_path_factory):
    out = {}
    for name, truth in (("effect", dict(after_up=(0.6, 0.3), after_down=(0.5,), p95_noise=0.2, p95_noise_rho=0.5,
                                             p95_window=True)),
                        ("none", dict(after_up=(), after_down=(), p95_noise=0.2, p95_noise_rho=0.5,
                                           p95_window=True))):
        db = str(tmp_path_factory.mktemp(name) / "d.sqlite")
        fake_db(db, truth)
        runs = ct.load_runs(db)
        m = ct.measure(NS, runs, boot=100)
        out[name] = (m, ct.startup_steps(runs), ct.refine(NS, runs, ct.to_profile(m)))
    return out


def test_recovers_known_effects(recovered):
    m, startup, prof = recovered["effect"]
    assert m["lo"][4] > 0 and m["lo"][7] > 0
    assert prof["after_up"][0] == pytest.approx(0.6, abs=0.2) and prof["after_down"][0] == pytest.approx(0.5, abs=0.2)
    assert sum(prof["after_up"][2:]) + sum(prof["after_down"][1:]) < 0.25 and 0.1 < prof["p95_noise"] < 0.35
    assert np.median(startup) == 3      # start-up 2 steps: the pod serves during step 2, so reading 3 is the first to see it


def test_finds_nothing_when_there_is_nothing(recovered):
    m, _, prof = recovered["none"]
    assert np.abs(m["beta"][4:]).max() < 0.25              # chance level for 24 runs; no bias with 120 runs
    assert sum(prof["after_up"]) + sum(prof["after_down"]) < 0.15


def test_step_load_keeps_the_recorded_level_and_restores_bursts():
    rec = np.full(60, 10.0)
    load = ct.step_load("k8s-rl-azure_typical-20261127-000000", rec)
    win = np.array([load[t - 2:t + 1].mean() for t in range(10, 60)])
    assert abs(win.mean() - 10.0) < 0.5 and load[10:].max() > 15.0


def test_p95_window_lets_one_busy_step_set_the_p95():
    assert NS["pooled_p95"]([200.0] * 3, [10, 10, 10]) == pytest.approx(200, rel=0.01)
    mixed = NS["pooled_p95"]([200.0, 200.0, 1000.0], [10, 10, 20])
    assert 600 < mixed < 1000 and NS["pooled_p95"]([200.0, 200.0, 1000.0], [20, 20, 1]) < mixed


def test_closed_loop_runs_for_the_baselines():
    viol6, u6 = ct.closed_loop(NS, ct.OLD, "paper5min", "static6", 24.8, seeds=5)
    viol4, u4 = ct.closed_loop(NS, ct.OLD, "paper5min", "static4", 24.8, seeds=5)
    assert u6 == 6 and u4 == 4 and viol6 < viol4
    viol_hpa, u_hpa = ct.closed_loop(NS, ct.OLD, "paper5min", "hpa70", 24.8, seeds=5)
    assert viol_hpa > viol4 and 1 <= u_hpa < 4
