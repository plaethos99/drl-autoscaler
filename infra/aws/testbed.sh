#!/usr/bin/env bash
# Create the AWS testbed, run the test sets, fetch the results, delete everything. Made for AWS CloudShell, where
# you are already signed in (no access keys needed). Guide: infra/aws/README.md
set -euo pipefail
cd "$(dirname "$0")"

usage() {
  cat <<'EOF'
./testbed.sh up                      create the machines and wait until they are ready (~15 min; asks first)
./testbed.sh test vm|k8s|resize      start a test set; it uploads its results and stops the machines when done
./testbed.sh smoke vm|k8s|resize     the same with a single RL run (~6 min), to check that everything works
./testbed.sh status                  what is running, and the last lines of the test log
./testbed.sh results                 download all results to infra/aws/results/ and show the latest summary
./testbed.sh stop | start            stop or start all machines (stopped ones cost only their disks)
./testbed.sh down                    download the results, then delete everything (asks first)

Options for test (environment): REPEATS=5  SCENARIOS="paper5min azure_typical"  POLICIES="rl threshold"
                                MU_PER_UNIT=...  KEEP_RUNNING=1 (don't stop the machines at the end)
Settings for up: terraform.tfvars, see variables.tf (e.g. boxes = ["k8s"] for the Kubernetes box only)
EOF
}

TF_VERSION=1.14.3
export AWS_PAGER="" TF_IN_AUTOMATION=1
export TF_VAR_region="${TF_VAR_region:-ap-southeast-2}"
export AWS_REGION="$TF_VAR_region" AWS_DEFAULT_REGION="$TF_VAR_region"
# The AWS provider is too big for CloudShell's 1 GB home directory. The state file stays here, in the home directory.
export TF_DATA_DIR="${TF_DATA_DIR:-/tmp/drl-testbed-terraform}"
PATH="/tmp/drl-testbed-bin:$PATH"

say() { echo "== $*"; }
die() { echo "ERROR: $*" >&2; exit 1; }

terraform_ready() {
  if ! command -v terraform >/dev/null; then
    say "downloading Terraform $TF_VERSION"
    local arch zip tmp; tmp=$(mktemp -d)
    case "$(uname -m)" in x86_64) arch=amd64 ;; aarch64|arm64) arch=arm64 ;; *) die "unsupported CPU $(uname -m)" ;; esac
    zip="terraform_${TF_VERSION}_linux_${arch}.zip"
    (cd "$tmp" && curl -fsSLO "https://releases.hashicorp.com/terraform/$TF_VERSION/$zip" &&
      curl -fsSLO "https://releases.hashicorp.com/terraform/$TF_VERSION/terraform_${TF_VERSION}_SHA256SUMS" &&
      grep " $zip\$" "terraform_${TF_VERSION}_SHA256SUMS" | sha256sum -c --quiet - && unzip -q "$zip" terraform) \
      || die "could not download Terraform"
    mkdir -p /tmp/drl-testbed-bin && mv "$tmp/terraform" /tmp/drl-testbed-bin/ && rm -rf "$tmp"
  fi
  [ -d "$TF_DATA_DIR/providers" ] || terraform init -input=false >/dev/null
}

load_ids() {
  terraform_ready
  IDS=$(terraform output -json instance_ids 2>/dev/null) && [ -n "$IDS" ] && [ "$IDS" != null ] \
    || die "no testbed yet: run ./testbed.sh up first"
  BUCKET=$(terraform output -raw results_bucket)
  LOADGEN=$(jq -r .loadgen <<<"$IDS")
  mapfile -t ALL < <(jq -r '.[]' <<<"$IDS")
}

state_of() { aws ec2 describe-instances --instance-ids "$1" --query 'Reservations[0].Instances[0].State.Name' --output text; }

# on <instance id> <command>: run it as root on the box through Systems Manager and print its output.
on() {
  local id cmd status
  cmd=$(aws ssm send-command --instance-ids "$1" --document-name AWS-RunShellScript \
    --parameters "$(jq -n --arg c "$2" '{commands: [$c]}')" --query Command.CommandId --output text) || return 1
  id="$1"
  for _ in $(seq 60); do
    sleep 2
    status=$(aws ssm get-command-invocation --command-id "$cmd" --instance-id "$id" --query Status --output text 2>/dev/null || echo Pending)
    case "$status" in
      Pending|InProgress|Delayed) ;;
      *) aws ssm get-command-invocation --command-id "$cmd" --instance-id "$id" \
           --query '[StandardOutputContent, StandardErrorContent]' --output text
         [ "$status" = Success ]; return ;;
    esac
  done
  return 1
}

# Wait until the box answers and its first-boot setup has finished.
wait_ready() {   # <name> <id> <marker file> <log file>
  say "waiting for $1 ($2)"
  for _ in $(seq 100); do
    if on "$2" "test -f $3" >/dev/null 2>&1; then say "$1 is ready"; return; fi
    sleep 15
  done
  on "$2" "tail -n 30 $4" || true
  die "$1 did not finish its setup (last log lines above)"
}

wait_all_ready() {
  local name id
  for name in $(jq -r 'keys[]' <<<"$IDS"); do
    id=$(jq -r --arg n "$name" '.[$n]' <<<"$IDS")
    if [ "$name" = loadgen ]; then wait_ready "$name" "$id" /opt/drl-loadgen-done /var/log/drl-loadgen-setup.log
    else wait_ready "$name" "$id" /opt/drl-setup-done /var/log/drl-setup.log; fi
  done
}

start_all() {
  local id
  for id in "${ALL[@]}"; do   # one that is still stopping can't be started yet
    [ "$(state_of "$id")" != stopping ] || aws ec2 wait instance-stopped --instance-ids "$id"
  done
  aws ec2 start-instances --instance-ids "${ALL[@]}" >/dev/null
  aws ec2 wait instance-running --instance-ids "${ALL[@]}"
}

suite_running() { [ "$(on "$1" 'systemctl is-active drl-suite || true' | head -n 1 | tr -d '[:space:]')" = active ]; }

start_suite() {   # <suite>
  local box id other
  case "${1:-}" in vm) box=vm ;; k8s|resize) box=k8s ;; *) usage; exit 2 ;; esac
  load_ids
  id=$(jq -r --arg n "$box" '.[$n] // empty' <<<"$IDS")
  [ -n "$id" ] || die "this testbed has no $box box (see boxes in variables.tf)"
  # Values go into a root shell on the box: allow only what the tests need.
  local v; for v in "${REPEATS:-}" "${SCENARIOS:-}" "${POLICIES:-}" "${MU_PER_UNIT:-}"; do
    [[ "$v" =~ ^[A-Za-z0-9_.\ -]*$ ]] || die "unexpected character in: $v"
  done
  start_all
  wait_all_ready
  for other in $(jq -r 'del(.loadgen) | .[]' <<<"$IDS"); do
    if suite_running "$other"; then die "a test set is already running on $other (./testbed.sh status)"; fi
  done
  on "$id" "sudo -u ubuntu git -C /opt/drl-autoscaler pull -q --ff-only || echo 'code not updated'
export REPEATS='${REPEATS:-}' SCENARIOS='${SCENARIOS:-}' POLICIES='${POLICIES:-}' MU_PER_UNIT='${MU_PER_UNIT:-}'
export RESULTS_BUCKET='$BUCKET' LOADGEN_ID='$LOADGEN' STOP_WHEN_DONE=$([ "${KEEP_RUNNING:-0}" = 1 ] && echo 0 || echo 1)
export AWS_DEFAULT_REGION='$AWS_REGION'
bash /opt/drl-autoscaler/agent/scripts/run_suite.sh $1 && sleep 5 && head -n 1 /home/ubuntu/suite.log" \
    || die "the test set did not start"
  say "started on $box. You can close this window; progress: ./testbed.sh status"
}

results() {
  mkdir -p results
  aws s3 sync "s3://$BUCKET" results || return 1   # "set -e" is off inside "results || die"
  local last; last=$(ls -t results/*.csv 2>/dev/null | head -n 1 || true)
  if [ -n "$last" ]; then say "$last"; column -s, -t < "$last" || cat "$last"; else say "no finished test set yet"; fi
}

case "${1:-}" in
  up)
    terraform_ready
    terraform apply
    load_ids
    wait_all_ready
    say "ready. Next: ./testbed.sh smoke k8s"
    ;;
  test)  start_suite "${2:-}" ;;
  smoke) REPEATS=1 SCENARIOS=paper5min POLICIES=rl
         start_suite "${2:-}" ;;
  status)
    load_ids
    for name in $(jq -r 'keys[]' <<<"$IDS"); do
      id=$(jq -r --arg n "$name" '.[$n]' <<<"$IDS"); st=$(state_of "$id")
      say "$name $id: $st"
      if [ "$st" = running ] && [ "$name" != loadgen ]; then
        on "$id" "echo test set: \$(systemctl is-active drl-suite); tail -n 12 /home/ubuntu/suite.log 2>/dev/null || true" || echo "(not answering yet)"
      fi
    done
    ;;
  results) load_ids; results ;;
  stop)  load_ids; aws ec2 stop-instances --instance-ids "${ALL[@]}" >/dev/null
         aws ec2 wait instance-stopped --instance-ids "${ALL[@]}"; say "all machines are stopped" ;;
  start) load_ids; start_all; wait_all_ready ;;
  down)
    load_ids
    results || die "could not download the results; nothing was deleted"
    say "results are in $(pwd)/results. Anything not uploaded yet (an unfinished test set) will be lost."
    terraform destroy
    ;;
  *) usage; [ -z "${1:-}" ] || exit 2 ;;
esac
