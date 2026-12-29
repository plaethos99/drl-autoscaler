#!/usr/bin/env bash
# One complete, unattended test set on an application box: run it, upload the results, stop the machines.
# Started by infra/aws/testbed.sh; by hand: sudo bash run_suite.sh vm|k8s|resize
#
#   vm      CPU quota of a Docker container: RL, threshold autoscaler, fixed 4 units
#   k8s     number of pods on k3s:           RL, the cluster's own HPA, fixed 4 pods
#   resize  CPU of one running pod on k3s:   RL, threshold autoscaler (50 % CPU target), fixed 5 and 6 units
#
# Env: REPEATS (5), SCENARIOS ("paper5min azure_typical"), POLICIES, MU_PER_UNIT (measured on m7i-flex.large; for
#      another type measure it with run_test.sh calibrate), RESULTS_BUCKET (upload there), STOP_WHEN_DONE (1 = shut
#      this box down at the end), LOADGEN_ID (instance to stop as well), AWS_DEFAULT_REGION.
# Log: ~ubuntu/suite.log. State: systemctl status drl-suite. A run takes 5 min 40 s.
set -uo pipefail
SUITE="${1:-}"
case "$SUITE" in
  vm)     MU=3.5; P="rl threshold static";              DIR=results;        SCALING="" ;;
  k8s)    MU=3.9; P="rl hpa static";                    DIR=results;        SCALING="" ;;
  resize) MU=7.2; P="rl threshold50 static5 static6";   DIR=results-resize; SCALING=resize ;;
  *) echo "usage: run_suite.sh vm|k8s|resize"; exit 2 ;;
esac
export SCALING MU_PER_UNIT="${MU_PER_UNIT:-$MU}" POLICIES="${POLICIES:-$P}" REPEATS="${REPEATS:-5}"
export SCENARIOS="${SCENARIOS:-paper5min azure_typical}" SHADOW=0
VENV="${VENV:-/opt/venv}"
SCRIPTS="$(cd "$(dirname "$0")" && pwd)"

if [ "${2:-}" != --run ]; then
  # A systemd unit instead of tmux: it doesn't depend on the session that starts it, and a second one is refused.
  export RESULTS_BUCKET="${RESULTS_BUCKET:-}" STOP_WHEN_DONE="${STOP_WHEN_DONE:-0}" LOADGEN_ID="${LOADGEN_ID:-}" \
    AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-}"
  exec systemd-run --quiet --collect --unit=drl-suite --uid=ubuntu --setenv=HOME=/home/ubuntu \
    --setenv=REPEATS --setenv=SCENARIOS --setenv=POLICIES --setenv=MU_PER_UNIT \
    --setenv=RESULTS_BUCKET --setenv=STOP_WHEN_DONE --setenv=LOADGEN_ID --setenv=AWS_DEFAULT_REGION \
    bash "$SCRIPTS/run_suite.sh" "$SUITE" --run
fi

exec > >(tee "$HOME/suite.log") 2>&1
echo "== $(date -u +%T) UTC: suite $SUITE: $REPEATS x ($SCENARIOS) x ($POLICIES), MU_PER_UNIT $MU_PER_UNIT"
# Right after a boot the cluster still reports the pods of before the shutdown as ready.
up=$(cut -d. -f1 /proc/uptime)
[ "$up" -ge "${MIN_UPTIME_S:-180}" ] || sleep $((${MIN_UPTIME_S:-180} - up))
cp "$SCRIPTS/run_all.sh" "$HOME/run_all.sh"
timeout 24h bash "$HOME/run_all.sh" --wait
code=$?
echo "== $(date -u +%T) UTC: tests ended (exit code $code)"

if [ -n "${RESULTS_BUCKET:-}" ]; then
  name="$SUITE-$(date -u +%Y%m%d-%H%M%S)"
  cp "$HOME/suite.log" "$HOME/$DIR/suite.log"
  tar -czf "$HOME/$name.tar.gz" -C "$HOME" "$DIR"
  "$VENV"/bin/python -c 'import boto3' 2>/dev/null || "$VENV"/bin/pip install -q boto3
  "$VENV"/bin/python - "$HOME/$name.tar.gz" "$HOME/$DIR/summary.csv" "$name" <<'PY' || echo "== UPLOAD FAILED, the results are still in ~/$DIR"
import os, sys
import boto3
archive, summary, name = sys.argv[1:]
s3 = boto3.client("s3")
s3.upload_file(archive, os.environ["RESULTS_BUCKET"], f"{name}.tar.gz")
if os.path.exists(summary):
    s3.upload_file(summary, os.environ["RESULTS_BUCKET"], f"{name}.csv")
print(f"== uploaded {name}")
PY
fi

if [ "${STOP_WHEN_DONE:-0}" = 1 ]; then
  if [ -n "${LOADGEN_ID:-}" ]; then
    "$VENV"/bin/python -c "import boto3; boto3.client('ec2').stop_instances(InstanceIds=['$LOADGEN_ID'])" \
      || echo "== could not stop the load generator $LOADGEN_ID"
  fi
  echo "== $(date -u +%T) UTC: shutting down"
  sudo shutdown -h +1
fi
exit "$code"
