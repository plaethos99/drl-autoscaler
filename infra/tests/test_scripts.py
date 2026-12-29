"""testbed.sh and run_suite.sh against stand-ins for aws, terraform and the tests themselves (Linux, no AWS account)."""
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs bash")


def script(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/usr/bin/env bash\n" + text, newline="\n")
    path.chmod(0o755)


# ------------------------------------------------------------------ run_suite.sh (on the box)
def run_suite(tmp_path, suite, tests_exit=0, **env):
    home, bin_ = tmp_path / "home", tmp_path / "bin"
    shutil.copy(ROOT / "agent/scripts/run_suite.sh", tmp_path / "run_suite.sh")
    result_dir = "results-resize" if suite == "resize" else "results"
    script(tmp_path / "run_all.sh", f'''env | grep -E "^(REPEATS|SCENARIOS|POLICIES|MU_PER_UNIT|SCALING|SHADOW)=" > "$HOME/env"
mkdir -p "$HOME/{result_dir}"; echo run,violations > "$HOME/{result_dir}/summary.csv"; exit {tests_exit}''')
    script(tmp_path / "venv/bin/python", 'echo "$@" >> "$HOME/python"; cat > /dev/null < /dev/stdin')
    script(bin_ / "sudo", 'echo "$@" >> "$HOME/sudo"')
    home.mkdir()
    r = subprocess.run(["bash", str(tmp_path / "run_suite.sh"), suite, "--run"], capture_output=True, text=True,
                       timeout=60, stdin=subprocess.DEVNULL,
                       env={"PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(home), "MIN_UPTIME_S": "0",
                            "VENV": str(tmp_path / "venv"), **env})
    seen = dict(line.split("=", 1) for line in (home / "env").read_text().splitlines())
    calls = {n: (home / n).read_text() if (home / n).exists() else "" for n in ("python", "sudo")}
    return r, seen, calls, home


@pytest.mark.parametrize("suite,mu,policies,scaling", [
    ("vm", "3.5", "rl threshold static", ""),
    ("k8s", "3.9", "rl hpa static", ""),
    ("resize", "7.2", "rl threshold50 static5 static6", "resize"),
])
def test_suite_defaults(tmp_path, suite, mu, policies, scaling):
    r, seen, calls, _ = run_suite(tmp_path, suite)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (seen["MU_PER_UNIT"], seen["POLICIES"], seen["SCALING"]) == (mu, policies, scaling)
    assert (seen["REPEATS"], seen["SCENARIOS"], seen["SHADOW"]) == ("5", "paper5min azure_typical", "0")
    assert "shutdown" not in calls["sudo"] and calls["python"] == ""      # nothing uploaded or stopped unasked


@pytest.mark.parametrize("tests_exit", [0, 1])
def test_results_are_saved_and_both_machines_stopped(tmp_path, tests_exit):
    r, seen, calls, home = run_suite(tmp_path, "resize", tests_exit, RESULTS_BUCKET="b", STOP_WHEN_DONE="1",
                                     LOADGEN_ID="i-load", REPEATS="1")
    assert r.returncode == tests_exit and seen["REPEATS"] == "1"
    assert "resize-" in calls["python"] and "i-load" in calls["python"]
    assert "shutdown -h" in calls["sudo"]
    with tarfile.open(next(home.glob("resize-*.tar.gz"))) as t:
        assert {"results-resize/summary.csv", "results-resize/suite.log"} <= set(t.getnames())


def test_unknown_suite_is_refused():
    assert subprocess.run(["bash", str(ROOT / "agent/scripts/run_suite.sh"), "lambda"], capture_output=True).returncode == 2


# ------------------------------------------------------------------ testbed.sh (in CloudShell)
IDS = {"loadgen": "i-load", "vm": "i-vm", "k8s": "i-k8s"}
AWS = r'''
printf '%s\n' "$*" >> "$LOG"
case "$1 $2" in
  "ec2 describe-instances") echo running ;;
  "ssm send-command") case "$*" in *is-active*) echo "active-$5" ;; *) echo cmd ;; esac ;;
  "ssm get-command-invocation")
    case "$*" in *"--query Status "*) echo Success ;; *active-*"$BUSY"*) echo active ;; *) echo inactive ;; esac ;;
  "s3 sync") [ -z "${SYNC_FAILS:-}" ] || exit 1; echo run,violations > "$4/resize-1.csv" ;;
esac
'''


def run_testbed(tmp_path, *args, ids=IDS, **env):
    work = tmp_path / "infra"
    shutil.copytree(ROOT / "infra/aws", work, dirs_exist_ok=True, ignore=shutil.ignore_patterns("results", ".terraform*"))
    bin_ = tmp_path / "bin"
    script(bin_ / "aws", AWS)
    script(bin_ / "terraform", 'echo "terraform $*" >> "$LOG"\ncase "$*" in "output -json"*) echo \'' +
           json.dumps(ids) + "' ;; \"output -raw\"*) echo bucket ;; esac")
    script(bin_ / "sleep", "")
    log = tmp_path / "log"
    log.write_text("")
    r = subprocess.run(["bash", str(work / "testbed.sh"), *args], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "LOG": str(log), "BUSY": "nobody",
                            "TF_DATA_DIR": str(tmp_path / "tf"), **env})
    return r, log.read_text()


def test_starts_the_suite_on_the_right_box(tmp_path):
    r, log = run_testbed(tmp_path, "test", "resize", REPEATS="3")
    assert r.returncode == 0, r.stdout + r.stderr
    start = next(line for line in log.split("ssm send-command") if "run_suite.sh resize" in line)
    assert "--instance-ids i-k8s" in start and "REPEATS='3'" in start and "STOP_WHEN_DONE=1" in start
    assert "RESULTS_BUCKET='bucket' LOADGEN_ID='i-load'" in start


def test_smoke_is_one_rl_run(tmp_path):
    r, log = run_testbed(tmp_path, "smoke", "vm")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "REPEATS='1' SCENARIOS='paper5min' POLICIES='rl'" in log and "run_suite.sh vm" in log


def test_only_one_suite_at_a_time(tmp_path):
    r, log = run_testbed(tmp_path, "test", "vm", BUSY="i-k8s")
    assert r.returncode != 0 and "already running on i-k8s" in r.stderr and "run_suite.sh" not in log


def test_missing_box_and_odd_values_are_refused(tmp_path):
    r, log = run_testbed(tmp_path, "test", "vm", ids={"loadgen": "i-load", "k8s": "i-k8s"})
    assert r.returncode != 0 and "no vm box" in r.stderr
    r, log = run_testbed(tmp_path, "test", "vm", POLICIES="rl'; reboot")
    assert r.returncode != 0 and "unexpected character" in r.stderr and "start-instances" not in log


def test_down_keeps_everything_when_the_download_fails(tmp_path):
    r, log = run_testbed(tmp_path, "down", SYNC_FAILS="1")
    assert r.returncode != 0 and "terraform destroy" not in log
    r, log = run_testbed(tmp_path, "down")
    assert r.returncode == 0, r.stdout + r.stderr
    assert log.index("s3 sync") < log.index("terraform destroy")
