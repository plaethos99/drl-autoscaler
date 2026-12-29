# v0.4 experiment: can RL beat a fixed number of pods? (Kubernetes tier, simulation, 2026-12-29)

**Result: no, and on this tier hardly any autoscaler could.** After the simulator was given the scaling costs measured
on AWS, the retrained model learned to almost stop scaling (3 changes per 5 minutes) and ends up level with, or
slightly behind, a fixed allocation of the same cost. A scaler that knows the future load gains only 1.4 points. The
model was therefore **not released and not tested on AWS**; the controller stays on `model-v0.3` for this tier.

## What was wrong with the v0.3 simulator

`training/calibrate_transitions.py` replays the 50 AWS runs of [`aws-results-k8s-v0.3`](../aws-results-k8s-v0.3/README.md)
(3 000 steps) with the recorded load and pod counts and measures what the simulator misses:

| Effect on AWS | Measured | v0.3 simulator |
|---|---|---|
| New pod | p95 × 2.1 in its first 5 s (95 % interval × 1.6 to × 2.7), after 10–15 s of start-up | start-up delay only |
| Removed pod | no measurable extra p95 | none |
| p95 is read over 15 s | one busy 5 s burst counts for three steps | each 5 s step judged alone |
| Scatter of p95 around the model | SD 0.65 (log), step-to-step correlation 0.72 | none |

With these effects, played on the two AWS scenarios (SLA violations %):

| | AWS | v0.3 simulator | v0.4 simulator |
|---|---|---|---|
| RL v0.3, `paper5min` / `azure_typical` | 19.0 / 28.3 | 6.4 / 6.1 | 20.8 / 21.3 |
| Static 6 pods | 7.7 / 15.7 | 9.0 / 2.1 | 16.2 / 14.6 |
| Static 4 pods | 26.7 / 48.3 | 20.8 / 18.4 | 29.8 / 32.2 |
| Mean absolute error, all five methods | | 14.3 points | **6.9 points** |

It now reproduces that a fixed 6 pods beat RL v0.3, although by less than on AWS.

## Training result

Kaggle Version #5, commit `3fc6f5c`, PPO / DQN / DDPG × 5 seeds, 300 000 steps, 20 episodes per pattern. Best: DDPG seed 4
(mean reward per algorithm: DDPG −39.0, PPO −39.8, DQN −46.9). Against the fixed allocation of the same average cost:

| Pattern | RL pods | RL violations % | Fixed, same cost % | Changes per run |
|---|---|---|---|---|
| all patterns | 7.1 | 12.4 | **11.8** | 3.0 |
| `paper5min` | 7.4 | 14.3 | **12.9** | 3.6 |
| real traffic, held out | 6.6 | **10.2** | 10.4 | 3.7 |

RL wins on 2 of 10 patterns, by about 2 % each. Its mean reward (−38.2) is below that of a fixed 6 pods (−36.9).

## Is it the model or the tier?

`training/headroom.py` plays two rules without any training: *foresight* knows the future load, *reactive* sees the past
15 s like a real controller. Best of 18 settings each, against the fixed allocation of the same cost (all patterns):

| Pods | Foresight vs fixed | Reactive vs fixed |
|---|---|---|
| **As measured on AWS** | 16.8 vs 18.2 % | 16.9 vs **14.0 %** |
| Warmed up before they get traffic | 20.2 vs 24.4 % | 14.4 vs 13.6 % |
| **CPU of running pods changed in place** (no start-up) | **29.8 vs 37.1 %** | **29.3 vs 30.9 %** |

(The rows differ in the number of pods at the best setting, so compare within a cell only.)

The limit is the pod start-up, not the training: load changes within 5 s, a new pod helps after 10–15 s and is slow at
first. When capacity changes take effect at once, even a simple reactive rule beats the fixed allocation. That agrees with
the VM tier, where RL [beats fixed allocations on AWS](../aws-results-v0.2/README.md#equal-cost-check-rl-vs-a-fixed-6-or-7-units-2026-12-28).

## Limits

* Simulation only. The simulator still errs by about 7 points on average, and it treats the p95 scatter as equal at
  every load, which overstates the violations of well-provisioned allocations (static 6 on `paper5min`: 16 vs 8 %).
* The two rules are simple; "foresight" is a strong reference, not a proven upper bound.
* Loads are 5-minute windows that change within seconds. With slower daily patterns, start-up matters less.

## Reproduce

```
python training/calibrate_transitions.py ~/results/decisions.sqlite --fit --check    # on drl-k8s-test
python training/headroom.py                                                          # about 45 s on 4 cores
```
