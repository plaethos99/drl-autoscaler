# AWS results, scaling one pod's CPU in place, model-v0.5 (2026-12-29)

Model [`model-v0.5`](https://github.com/plaethos99/drl-autoscaler/releases/tag/model-v0.5) (PPO seed 3, tier
`k8s_resize`) on a k3s cluster on AWS, against a threshold autoscaler and two fixed allocations of about the same cost.
Simulation of the same model: [`../sim-results-v0.5`](../sim-results-v0.5/README.md).

**Summary**

* **RL has fewer SLA violations than a fixed allocation of the same cost.** Real traffic: 26.7 against 31.3 % (−15 %,
  p = 0.012 / 0.032). Generated pattern: 8.0 % against about 18 % interpolated between 5 and 6 units. With separate pods
  ([v0.3](../aws-results-k8s-v0.3/README.md)) RL lost this comparison.
* **RL does not beat a tuned threshold rule on violations.** 8.0 against 8.0 % and 26.7 against 23.7 %: no significant
  difference, at nearly the same cost. The advantage that the simulator predicted on real traffic did not appear.
* **RL avoids the threshold rule's long delays.** Worst p95 on real traffic is 1.6 s against 4.7 s, and mean p95 is
  25 % lower (both p < 0.001).
* **No method meets the 500 ms SLA on real traffic.** Violations are 24–42 %, far above the simulator's 2–10 %.

## Setup

| | |
|---|---|
| Cluster | `drl-k8s-test`, m7i-flex.large (2 vCPU, 8 GiB), ap-southeast-2, single-node k3s v1.37.2 |
| Load box | `drl-loadgen`, t3.small, Locust, 58 peak users |
| Scaled part | one `classifier` pod, 1–8 units of 0.1 vCPU, changed with `pods/resize` (no restart, 0.11 s) |
| Methods | `rl`; `threshold50` = threshold rule with a 50 % CPU target, the best of 50 / 60 / 70 % in simulation; fixed 5 and 6 units |
| Scenarios | `paper5min` (generated) and `azure_typical` (Azure Functions 2021 trace, days 11–14, not used in training) |
| Runs | 5 rounds × 2 scenarios × 4 methods = 40 runs of 5 minutes, interleaved, 13:24–17:07 UTC; `MU_PER_UNIT=7.2`; no failed runs or missing readings |

## Results (mean ± SD, 5 runs)

![SLA violations, worst p95 and CPU units per method](figures/aws_resize_metrics.png)

| Scenario | Method | SLA violations % | Mean p95 ms | Worst p95 ms | Avg units | Scaling actions |
|---|---|---|---|---|---|---|
| `paper5min` | **RL (PPO v0.5)** | 8.0 ± 0.7 | 181 ± 11 | 1076 ± 188 | 5.66 ± 0.16 | 14.4 ± 1.1 |
| | Threshold, 50 % | 8.0 ± 2.2 | 194 ± 13 | 1351 ± 63 | 5.86 ± 0.09 | 9.4 ± 1.5 |
| | Fixed 5 units | 23.3 ± 0.0 | 294 ± 11 | 1139 ± 110 | 5.00 | 0 |
| | Fixed 6 units | 15.3 ± 7.1 | 206 ± 21 | 835 ± 50 | 6.00 | 0 |
| `azure_typical` | **RL (PPO v0.5)** | 26.7 ± 2.4 | 332 ± 10 | 1639 ± 164 | 6.08 ± 0.12 | 23.6 ± 2.5 |
| | Threshold, 50 % | 23.7 ± 5.8 | 446 ± 14 | 4702 ± 94 | 6.02 ± 0.03 | 11.4 ± 0.5 |
| | Fixed 5 units | 42.3 ± 3.0 | 447 ± 13 | 1252 ± 59 | 5.00 | 0 |
| | Fixed 6 units | 31.3 ± 2.2 | 328 ± 25 | 931 ± 85 | 6.00 | 0 |

RL against each baseline (change of the mean; two-sided Welch t-test / exact Mann-Whitney U, 5 vs 5 runs, not corrected
for multiple tests):

| Baseline | Metric | `paper5min` | `azure_typical` |
|---|---|---|---|
| Threshold, 50 % | SLA violations | 0 %, p = 0.997 / 0.524 | +13 %, p = 0.332 / 0.516 |
| | Mean p95 | −7 %, p = 0.119 / 0.095 | **−25 %, p < 0.001 / 0.008** |
| | Worst p95 | **−20 %, p = 0.028 / 0.016** | **−65 %, p < 0.001 / 0.008** |
| | Units (cost) | −3 %, p = 0.050 / 0.032 | +1 %, p = 0.335 / 0.603 |
| Fixed 5 units | SLA violations | −66 %, p < 0.001 / 0.008 | −37 %, p < 0.001 / 0.008 |
| | Units (cost) | +13 % | +22 % |
| Fixed 6 units | SLA violations | −48 %, p = 0.082 / 0.143 | **−15 %, p = 0.012 / 0.032** |
| | Worst p95 | +29 %, p = 0.044 / 0.016 | +76 %, p < 0.001 / 0.008 |
| | Units (cost) | −6 %, p = 0.010 / 0.008 | +1 %, p = 0.198 / 0.683 |

**Same cost on `paper5min`:** RL used 5.66 units. A straight line between fixed 5 and fixed 6 gives 18.1 % violations at
that cost, so RL has about 56 % fewer. This is an estimate: no run used 5.66 fixed units.

## Where the slow steps are

`steps.py` on the cluster box's `decisions.sqlite`; output in `steps.txt`. One character is one 5 s step, the digit is the
number of the 5 runs that were over 500 ms. Real traffic:

```
load       000000135566565543455655766667864577654443454442000000000000   (req/s / 5)
RL         ......45554...33....1211221.454.451.....143244..............
threshold  ......3555541.......1211.11.2522253......342321.............
```

* **The first burst after the idle start hurts both methods.** The threshold rule has gone down to 1 unit by then, which
  gives its 4.7 s peak; RL keeps about 3 units and peaks at 1.6 s.
* **About half of RL's slow steps (39 of 80) happen at the maximum of 8 units.** No policy can fix those within the
  0.8 vCPU limit.
* **The served load per unit was below the calibrated 7.2 req/s in every slow step.** That value was measured with a slowly
  rising load, so it probably overstates what a unit handles in bursts. This was not tested separately.
* On `paper5min`, 9 of RL's 24 slow steps are the first three of the run, which starts at 2 units.

## Simulator against AWS

![SLA violations in the simulator and on AWS](figures/sim_vs_aws.png)

On `paper5min` the simulator is within about 4 points for every method. On real traffic it is far too optimistic
(RL 4.8 against 26.7 %), and RL's lead over the threshold rule there did not appear on AWS. The two are not the same test: the
simulator averages 20 random held-out windows and AWS plays one. This one window cannot show how much of the gap comes from that.

## Limitations

* One pod has no redundancy: if it fails, the service is down until it restarts.
* 5 runs per cell, one window of real traffic, one single-node cluster, one session.
* The comparison is with the project's threshold rule, not with the Kubernetes HPA: the HPA changes the number of pods,
  not a pod's size.
* The standard 70 % target was run only once here (11.7 % violations at 5.08 units on `paper5min`, during calibration).

## Next steps suggested by these results

* Calibrate the simulator with bursts instead of a slow ramp, then retrain.
* Test more held-out windows of real traffic, and a fixed 8 units, to separate the limit of the hardware from the policy.
* Allow more than 8 units on a larger machine.

## Files and how to repeat it

* `summary.csv`: the 40 runs. `calibration.csv`: six earlier runs of the same day used to calibrate the simulator.
* On the cluster box: `SCALING=resize MU_PER_UNIT=7.2 SHADOW=0 REPEATS=5 SCENARIOS="paper5min azure_typical"
  POLICIES="rl threshold50 static5 static6" bash run_all.sh`, or from CloudShell `./testbed.sh test resize`
  ([guide](../../infra/aws/README.md)).

```
python docs/aws-results-v0.2/analyze.py docs/aws-results-k8s-resize-v0.5/summary.csv
python docs/aws-results-k8s-resize-v0.5/make_figures.py      # needs matplotlib
```
