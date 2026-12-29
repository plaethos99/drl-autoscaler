"""How long does an in-place CPU resize take? Resizes the classifier pod N times and watches its cgroup quota.

    cd /opt/drl-autoscaler/agent && KUBECONFIG=... /opt/venv/bin/python scripts/resize_probe.py [N]

Needs one classifier pod (python -m autoscaler set 4). Prints per change: when `kubectl patch` returned and when the
new quota was active in both the pod's and the container's cpu.max, both in ms after the start of the patch call."""
from __future__ import annotations

import glob
import random
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from autoscaler.adapters.k8s import ResizeAdapter, pod_cgroup  # noqa: E402
from autoscaler.config import Settings  # noqa: E402


def quota(path: str) -> float:
    limit, period = Path(path).read_text().split()
    return float("inf") if limit == "max" else int(limit) / int(period)


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    s = Settings(tier="k8s_resize")
    unit = s.profile["cpus_per_unit"]
    a = ResizeAdapter(s.k8s_namespace, s.k8s_deployment, unit)
    snap = a.refresh()
    base = pod_cgroup(snap.pods[0].uid)
    # the pod's own limit and its containers' (the pause container has none: "max")
    files = [f"{base}/cpu.max", *glob.glob(f"{base}/*/cpu.max")]
    restarts, units, up, down, returned = a.restarts, snap.spec, [], [], []
    for _ in range(n):
        target = random.choice([u for u in range(2, 9) if u != units])
        t0 = time.monotonic()
        a.set_units(target)
        t_ret = time.monotonic() - t0
        while abs(min(quota(f) for f in files) - target * unit) > 1e-3:
            if time.monotonic() - t0 > 60:
                raise SystemExit(f"{units} -> {target}: not applied after 60 s: {[quota(f) for f in files]}")
            time.sleep(0.01)
        t_done = time.monotonic() - t0
        returned.append(t_ret)
        (up if target > units else down).append(t_done)
        print(f"{units} -> {target}: patch returned {1000 * t_ret:5.0f} ms, quota active {1000 * t_done:5.0f} ms",
              flush=True)
        units = target
        time.sleep(1.5)
    a.refresh()
    for name, x in (("patch returned", returned), ("up active", up), ("down active", down)):
        if x:
            print(f"{name}: median {1000 * statistics.median(x):.0f} ms, max {1000 * max(x):.0f} ms (n={len(x)})")
    print(f"container restarts during the probe: {a.restarts - restarts}")


if __name__ == "__main__":
    main()
