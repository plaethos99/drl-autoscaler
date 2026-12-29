#!/usr/bin/env bash
# Calibration of the k8s_resize tier on the Kubernetes box (~40 min, tmux session "cal"): times 20 resizes, finds
# MU_PER_UNIT, then runs fixed, random and threshold allocations for training/calibrate_vm.py and
# calibrate_transitions.py.   bash /opt/drl-autoscaler/agent/scripts/resize_calibration.sh   Log: ~/cal.log
set -uo pipefail
if [ "${1:-}" != --run ]; then
  tmux new -d -s cal "bash -l $0 --run 2>&1 | tee $HOME/cal.log; exec bash"
  echo "started; progress: tail -f ~/cal.log"
  exit 0
fi
export SCALING=resize KUBECONFIG=/etc/rancher/k3s/k3s.yaml
R="$HOME/results-resize"; mkdir -p "$R"
cd /opt/drl-autoscaler/agent/scripts || exit 1
kubectl version | tee "$R/version.txt"
kubectl -n imgsvc get pods
kubectl -n imgsvc wait --for=condition=Ready pod --all --timeout=300s >/dev/null
(cd .. && /opt/venv/bin/python -m autoscaler set 4 && /opt/venv/bin/python scripts/resize_probe.py 20) \
  | tee "$R/resize_probe.txt" || { echo "== resize does not work here, stopping"; exit 1; }
./run_test.sh calibrate | tee "$R/calibrate.out"
MU=$(grep -o 'MU_PER_UNIT=[0-9.]*' "$R/calibrate.out" | tail -1 | cut -d= -f2)
case "$MU" in ""|0|0.0|0.00) echo "== no usable MU_PER_UNIT, stopping"; exit 1 ;; esac
export MU_PER_UNIT="$MU"
for t in "random paper5min" "static4 azure_typical" "random azure_typical" "static5 paper5min" "threshold paper5min"; do
  echo "== $(date -u +%T) UTC: $t"
  ./run_test.sh $t || echo "== $t failed"
done
cd .. && /opt/venv/bin/python -m autoscaler report --db "$R/decisions.sqlite" --csv "$R/calibration.csv"
kubectl -n imgsvc get pods -l app=classifier
echo "== $(date -u +%T) UTC: CALIBRATION DONE"
