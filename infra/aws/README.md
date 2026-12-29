# AWS testbed with one command

Creates the machines that the AWS results were measured on, runs the test sets on them, collects the results and
deletes everything again. It replaces the manual console steps in [`docs/DEPLOY.md`](../../docs/DEPLOY.md), which
still explains the sizes, the calibration and the demo dashboard.

| Created | What for | Price while running (Sydney) |
|---|---|---|
| `drl-testbed-vm`, m7i-flex.large | app in Docker, controller scales a CPU quota | ~$0.12/h |
| `drl-testbed-k8s`, m7i-flex.large | app on k3s, controller scales pods or resizes one pod | ~$0.12/h |
| `drl-testbed-loadgen`, t3.small | Locust, the simulated users | ~$0.03/h |
| S3 bucket, security group, IAM role | results; traffic between the boxes; permission to upload results and stop the boxes | (almost) nothing |

Stopped machines cost only their disks, a few cents a day. No access from the internet: commands go through AWS
Systems Manager.

## Use

Sign in to the AWS console, open **CloudShell** (the terminal icon in the top bar) and type:

```bash
git clone https://github.com/plaethos99/drl-autoscaler.git && cd drl-autoscaler/infra/aws
./testbed.sh up             # shows what will be created and asks; then ~15 min
./testbed.sh smoke resize   # one 6-minute RL run, to check that everything works
```

CloudShell already has your sign-in, so no access keys are needed. Then a full test set, one at a time because they
share the load generator:

| Command | Methods | Time (5 rounds, 2 scenarios) |
|---|---|---|
| `./testbed.sh test vm` | RL, threshold autoscaler, fixed 4 units | ~3 h |
| `./testbed.sh test k8s` | RL, Kubernetes HPA, fixed 4 pods | ~3 h |
| `./testbed.sh test resize` | RL, threshold autoscaler (50 % CPU), fixed 5 and 6 units | ~3 h 50 min |

The test set runs on the box itself, so CloudShell can be closed. At the end it uploads its results and **stops the
machines**. Later, in the same folder:

```bash
./testbed.sh status         # progress
./testbed.sh results        # download, print the latest summary
./testbed.sh down           # download, then delete everything (asks first)
```

Shorter or different sets: `REPEATS=1 SCENARIOS="spike" POLICIES="rl threshold" ./testbed.sh test vm`.

## Good to know

* **Keep this folder until `down` is done.** `terraform.tfstate` in it is the only record of what was created. AWS
  deletes a CloudShell home directory after 120 days without use.
* If a test set breaks off, the machines may keep running: check `./testbed.sh status`, then `./testbed.sh stop`.
* Only one box: put `boxes = ["k8s"]` in `terraform.tfvars` before `up`. Changing it later deletes the other box.
* The capacity values in [`run_suite.sh`](../../agent/scripts/run_suite.sh) were measured on m7i-flex.large. For another
  type run `run_test.sh calibrate` on the box (EC2 console → Connect → Session Manager) and pass `MU_PER_UNIT`.
* Dashboard: set `dashboard_cidr = "<your address>/32"` in `terraform.tfvars`, `up` again, then see DEPLOY.md, step 6.
* Checked on every push without an AWS account (`.github/workflows/infra.yml`): Terraform plan against a mock,
  shellcheck, and the scripts against stand-ins for AWS. **Not run against a real account yet.**

| File | Role |
|---|---|
| `testbed.sh` | the commands above |
| `*.tf` | the machines, network, bucket and permissions |
| [`agent/scripts/run_suite.sh`](../../agent/scripts/run_suite.sh) | on the box: run a test set, upload, stop the machines |
| `ec2-setup.sh`, `k8s-setup.sh`, `loadgen-setup.sh` in [`agent/scripts`](../../agent/scripts) | first-boot setup of each box |
