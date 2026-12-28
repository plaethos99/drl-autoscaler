"""scripts/run_test.sh, VM tier: every static<units> starts with a CPU quota Docker accepts (at most 3 decimals)."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "run_test.sh"


@pytest.mark.skipif(sys.platform == "win32", reason="needs bash and python3 on PATH")
@pytest.mark.parametrize("unit", ["0.05", "0.125", "0.5"])
@pytest.mark.parametrize("units", range(1, 9))
def test_static_quota_is_valid_for_docker(tmp_path, units, unit):
    # The stand-in docker records its arguments and fails, so the script stops right after setting the quota.
    fake = tmp_path / "docker"
    fake.write_text(f'#!/bin/sh\necho "$@" > "{tmp_path}/args"\nexit 1\n', newline="\n")
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "TIER": "vm", "CPUS_PER_UNIT": unit,
           "RESULTS": str(tmp_path / "results")}
    r = subprocess.run(["bash", str(SCRIPT), f"static{units}"], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode != 0
    args = (tmp_path / "args").read_text().split()
    assert args == ["update", "--cpus", f"{units * float(unit):.3f}", "imgsvc-classifier"]
