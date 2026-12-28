# AWS VM-tier results, model-v0.2 (2026-11-26)

Model [`model-v0.2`](https://github.com/plaethos99/drl-autoscaler/releases/tag/model-v0.2) (DDPG, VM tier, trained on
the AWS-calibrated simulator with generated patterns and real Azure Functions traffic) vs an HPA-like threshold
policy vs static allocation, on real AWS. An [equal-cost check](#equal-cost-check-rl-vs-a-fixed-6-or-7-units-2026-12-28)
against fixed 6 and 7 units followed on 2026-12-28. Simulator results for the same model: [`../sim-results-v0.2`](../sim-results-v0.2/README.md).

## Setup

Same testbed as the v0.1 runs ([`../aws-results-2026-11-26`](../aws-results-2026-11-26/README.md)):

| | |
|---|---|
| App box | `drl-vm-test`, m7i-flex.large (2 vCPU, 8 GiB), Ubuntu 24.04, ap-southeast-2 |
| Load box | `drl-loadgen`, t3.small, Locust in manual mode driven by `dashboard.drive` |
| Autoscaled tier | `imgsvc-classifier` CPU quota, 1 unit = 0.05 vCPU, 1–8 units (`docker update --cpus`) |
| Fixed shares | gateway 0.75, resizer 0.5, store 0.25 cores; small uploads (`IMAGE_SET=small`) |
| Calibration | `MU_PER_UNIT = 3.50` req/s per unit (measured at 4 units in the v0.1 session) |
| Scenarios | `paper5min` (generated, the paper's 5-minute pattern) and `azure_typical` (a held-out 5-minute window of the Azure Functions 2021 trace, day 11–14, never seen in training); 28 peak users |
| Runs | 5 rounds × 2 scenarios × {rl, threshold, static}, 5 min each, interleaved; start at 2 units (static: 4) |
| Code | `run_all.sh` at commit `4771c29`, 16:26–19:13 UTC |

## Figures

![SLA violations, mean p95 and CPU per method and scenario](figures/aws_v02_metrics.png)

*Bars: mean of 5 runs; dots: individual 5-minute runs. RL has the fewest SLA violations and the lowest p95 on
both scenarios and is the only method under the 500 ms line on real traffic with margin; it pays with more CPU.*

![CPU vs SLA violations per run](figures/aws_tradeoff.png)

*Each dot is one run; down-left is better. RL v0.2 trades about 0.85 extra units for far fewer violations.
Hollow markers are the earlier model-v0.1 session: v0.1 sat at the cheap end with HPA-like SLA.*

![Simulator vs AWS, same patterns](figures/sim_vs_aws.png)

*The released VM model and the baselines in the calibrated simulator and on AWS. The ranking (RL < HPA-like on
SLA violations) carries over; the gap is smaller on AWS. On real traffic the simulator averages 10 random
held-out windows, AWS plays one of them (`azure_typical`), so static allocation differs a lot.*

## Results (mean ± SD over 5 runs)

### `paper5min` (generated pattern)

| Method | SLA violations % | Mean p95 ms | Worst p95 ms | Avg units | Cost | Scaling actions |
|---|---|---|---|---|---|---|
| **RL (DDPG v0.2)** | **9.7 ± 3.2** | **266 ± 19** | **952 ± 251** | 6.38 ± 0.10 | 191.3 ± 3.1 | 26.0 ± 2.9 |
| Threshold (HPA-like) | 22.7 ± 5.7 | 376 ± 15 | 1626 ± 297 | 5.55 ± 0.18 | 166.3 ± 5.5 | 10.4 ± 1.7 |
| Static (4 units) | 41.3 ± 2.2 | 765 ± 28 | 2624 ± 119 | 4.00 | 120.0 | 0 |

### `azure_typical` (real traffic, held out)

| Method | SLA violations % | Mean p95 ms | Worst p95 ms | Avg units | Cost | Scaling actions |
|---|---|---|---|---|---|---|
| **RL (DDPG v0.2)** | **15.3 ± 3.0** | **295 ± 15** | **1025 ± 100** | 6.45 ± 0.04 | 193.6 ± 1.4 | 21.0 ± 3.5 |
| Threshold (HPA-like) | 23.7 ± 3.8 | 494 ± 22 | 2966 ± 220 | 5.53 ± 0.12 | 165.8 ± 3.5 | 14.8 ± 1.5 |
| Static (4 units) | 62.3 ± 3.0 | 839 ± 24 | 2273 ± 298 | 4.00 | 120.0 | 0 |

### Significance (two-sided; Welch t-test / exact Mann-Whitney U, n = 5 vs 5)

| Metric | RL vs threshold, `paper5min` | RL vs threshold, `azure_typical` | RL vs static (both) |
|---|---|---|---|
| SLA violations | p = 0.004 / 0.016 (RL −57 %) | p = 0.005 / 0.024 (RL −35 %) | p < 0.001 / 0.008 (RL −75 %) |
| Mean p95 | p < 0.001 / 0.008 (RL −29 %) | p < 0.001 / 0.008 (RL −40 %) | p < 0.001 / 0.008 (RL −65 %) |
| Worst p95 | p = 0.005 / 0.016 (RL −41 %) | p < 0.001 / 0.008 (RL −65 %) | p < 0.001 / 0.008 (RL −55 to −64 %) |
| Cost (avg units) | p < 0.001 / 0.008 (RL **+15 %**) | p < 0.001 / 0.008 (RL **+17 %**) | p < 0.001 / 0.008 (RL +59 to +61 %) |

0.008 is the smallest p-value an exact Mann-Whitney test can give with 5 vs 5 runs (all RL runs better than all
baseline runs).

## Equal-cost check: RL vs a fixed 6 or 7 units (2026-12-28)

RL uses about 6.4 units, so static 4 units is not a fair-cost baseline. On the Kubernetes tier a fixed allocation
at RL's own average cost [beat RL](../aws-results-k8s-v0.3/README.md). This session asks the same question on the
VM tier: RL (same model) against a fixed 6 units (slightly cheaper than RL) and a fixed 7 units (more expensive).

**Result: on the VM tier the scaling itself pays off.** RL has far fewer violations than static 6 for 4–7 % more CPU.
Against static 7 it uses 8–11 % less CPU and has fewer violations on `paper5min`; on `azure_typical` the
violations are about equal, and static 7 has the lower latency.

Same testbed and calibration as above; 5 rounds × 2 scenarios × {static6, static7, rl}, 5 min each, interleaved, one
session, 13:56–16:42 UTC, commit `3b659dc`. All 30 runs completed.

![Allocated CPU vs SLA violations and mean p95, RL vs fixed allocations](figures/aws_equal_cost.png)

*Each dot is one run; down-left is better. The green line joins the means of the fixed allocations. RL lies below the
line on SLA violations in both scenarios; on mean p95 it is below it on the generated pattern and close to it on real
traffic. The static 4 runs are from the November session, so compare them only roughly.*

| Scenario | Method | SLA violations % | Mean p95 ms | Worst p95 ms | Avg units | Cost | Scaling actions |
|---|---|---|---|---|---|---|---|
| `paper5min` | **RL (DDPG v0.2)** | **3.0 ± 2.5** | 211 ± 21 | 907 ± 449 | 6.24 ± 0.08 | 187.3 ± 2.5 | 20.0 ± 3.2 |
| | Static (6 units) | 19.7 ± 1.8 | 277 ± 8 | 1036 ± 167 | 6.00 | 180.0 | 0 |
| | Static (7 units) | 10.7 ± 3.8 | 208 ± 9 | 694 ± 61 | 7.00 | 210.0 | 0 |
| `azure_typical` | **RL (DDPG v0.2)** | **10.0 ± 3.9** | 272 ± 23 | 1039 ± 190 | 6.41 ± 0.08 | 192.3 ± 2.5 | 21.6 ± 3.8 |
| | Static (6 units) | 21.7 ± 6.0 | 307 ± 19 | 905 ± 141 | 6.00 | 180.0 | 0 |
| | Static (7 units) | 11.0 ± 3.3 | **237 ± 12** | **740 ± 93** | 7.00 | 210.0 | 0 |

Two-sided Welch t-test / exact Mann-Whitney U, n = 5 vs 5, not corrected for multiple comparisons:

| RL vs … | Metric | `paper5min` | `azure_typical` |
|---|---|---|---|
| Static 6 | SLA violations | p < 0.001 / 0.008 (RL −85 %) | p = 0.009 / 0.024 (RL −54 %) |
| | Mean p95 | p = 0.001 / 0.008 (RL −24 %) | p = 0.030 / 0.095 (RL −12 %) |
| | Worst p95 | p = 0.57 / 0.69 (no clear difference) | p = 0.25 / 0.22 (no clear difference) |
| | Cost | p = 0.003 / 0.008 (RL +4 %) | p < 0.001 / 0.008 (RL +7 %) |
| Static 7 | SLA violations | p = 0.007 / 0.024 (RL −72 %) | p = 0.67 / 0.46 (no clear difference) |
| | Mean p95 | p = 0.76 / 1.00 (no clear difference) | p = 0.025 / 0.032 (**RL +15 %**) |
| | Worst p95 | p = 0.35 / 0.84 (no clear difference) | p = 0.021 / 0.032 (**RL +40 %**) |
| | Cost | p < 0.001 / 0.008 (RL −11 %) | p < 0.001 / 0.008 (RL −8 %) |

### Where the difference comes from (step-level data, both scenarios, 600 steps of 5 s per method)

| Measured throughput | RL: avg units | RL | Static 6 | Static 7 |
|---|---|---|---|---|
| under 5 req/s | 4.5 | 7 of 184 (4 %) | 3 of 187 (2 %) | 3 of 184 (2 %) |
| 5–10 req/s | 5.9 | 7 of 123 (6 %) | 5 of 117 (4 %) | 4 of 115 (3 %) |
| 10–15 req/s | 7.3 | 13 of 171 (8 %) | 36 of 185 (19 %) | 13 of 179 (7 %) |
| 15 req/s and more | 8.0 | 12 of 122 (10 %) | 80 of 111 (72 %) | 45 of 122 (37 %) |
| **All steps** | | **39 (6.5 %)** | **124 (20.7 %)** | **65 (10.8 %)** |

(steps that violate the SLA, of all steps in that range)

RL gives up units when the load is low and uses all 8 at the peaks, which is where the fixed allocations fail. It pays
a small price for that at low load. Steps within 15 s of a change still violate the SLA more often than the others
(32 of 359, 9 %, vs 7 of 231, 3 %), as on Kubernetes (28 % vs 19 %), but changes also happen when the load is moving, so
this does not show that the change is the cause. A resize on this tier takes effect at once, with no pod start-up,
which probably explains why scaling pays off here and not on Kubernetes; this was not tested separately.

### Limits of this check

* The threshold policy was not run again. Levels shift between sessions (RL 9.7 / 15.3 % in November, 3.0 / 10.0 %
  here), so compare only within a session.
* An earlier attempt the same day was stopped after 10 runs (`summary-equal-cost.partial.csv`, not used above).
  Every method had more violations then, but in the same order: RL 11.7 / 15.0 %, static 7 20.0 / 20.0 %, static 6
  25.0 / 35.8 % (`paper5min`, 2 runs each / `azure_typical`, 1–2 runs each).
* 8 units, the maximum, was not tested as a fixed allocation. Both scenarios are 5-minute windows with clear quiet
  and busy phases; with a constant load there is nothing to gain from scaling.

## v0.2 vs v0.1 (RL, `paper5min`)

| | v0.1 (3 runs) | v0.2 (5 runs) | Welch / MWU |
|---|---|---|---|
| SLA violations % | 16.7 | 9.7 | p = 0.20 / 0.071 |
| Mean p95 ms | 360 | 266 | p < 0.001 / 0.036 |
| Worst p95 ms | 1307 | 952 | p = 0.28 / 0.34 |
| Cost | 145.0 | 191.3 | p < 0.001 / 0.036 (+32 %) |

The two sets ran in different sessions on the same box; the threshold baseline also moved between them
(14.4 % → 22.7 % SLA violations on `paper5min`), so this comparison is weaker than the within-session ones above.

## Reading

* **v0.2 meets the goal v0.1 missed:** it beats the HPA-like rule significantly on SLA violations, mean p95 and
  worst p95, on the generated scenario and on real traffic from days it never trained on.
* **The price is CPU:** RL allocates 15–17 % more units than the threshold rule. v0.1 was the other way round
  (12 % less CPU, same SLA). v0.2 learned a more cautious policy because the calibrated simulator punishes
  queueing hard; this matches what the simulator predicted (VM: +20 % units, far fewer violations).
* **Real traffic is harder:** every method violates the SLA more on `azure_typical` than on `paper5min`; RL's
  advantage holds (−35 % violations, worst p95 1.0 s vs 3.0 s).
* **Static allocation** at 4 units is the cheapest but violates the SLA 41–62 % of the time.
* **The gain is not only from using more CPU:** a fixed 6 units, close to RL's cost, has 2 to 7 times as many violations
  as RL. A fixed 7 units comes close or level on SLA, but costs 9–12 % more than RL.
* RL changes the allocation about twice as often as the threshold rule (21–26 vs 10–15 actions per 5 min).
* Simulator vs AWS: the simulator put HPA-like at 32 % violations and DDPG at 3.6 %; on AWS they are about 23 %
  and 10–15 %. The ranking is the same; the absolute numbers differ.

## Reproduce

```
python docs/aws-results-v0.2/analyze.py docs/aws-results-v0.2/summary.csv
python docs/aws-results-v0.2/analyze.py docs/aws-results-v0.2/summary-equal-cost.csv
python docs/aws-results-v0.2/make_figures.py      # needs matplotlib
```

`summary.csv` is the per-run table from `python -m autoscaler report` on the instance; `analyze.py` computes
the tables above (pure Python); `make_figures.py` draws `figures/` from it, the v0.1 runs and the simulator's
per-episode results (`../sim-results-v0.2/sim_eval_results.csv`). The equal-cost runs were started with
`POLICIES='static6 static7 rl' SCENARIOS='paper5min azure_typical' REPEATS=5 SHADOW=0 MU_PER_UNIT=3.50 run_all.sh`. The step-level data is in `~/results/decisions.sqlite` on `drl-vm-test`
(dashboard → Download data). How to set up and run the test: [`../DEPLOY.md`](../DEPLOY.md).
