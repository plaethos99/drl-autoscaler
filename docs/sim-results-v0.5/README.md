# v0.5: scaling one pod's CPU in place (Kubernetes tier `k8s_resize`, simulation, 2026-12-29)

**Result: with in-place resizing, scaling beats a fixed allocation of the same cost** (3.5 % against 9.1 % SLA
violations in simulation). With separate pods it did not ([v0.4](../sim-results-v0.4/README.md)). Released as
[`model-v0.5`](https://github.com/plaethos99/drl-autoscaler/releases/tag/model-v0.5) (**PPO seed 3**), for this tier only.

**On AWS** ([results](../aws-results-k8s-resize-v0.5/README.md)) it also beats a fixed allocation of the same cost, but has no
fewer violations than the 50 % threshold rule, and real traffic is much harder than simulated here.

## What is different from the `k8s` tier

One classifier pod keeps running and its CPU limit is changed (0.1 to 0.8 vCPU, `pods/resize`,
[stable since Kubernetes 1.35](https://kubernetes.io/blog/2025/12/19/kubernetes-v1-35-in-place-pod-resize-ga/)) instead
of adding pods. A unit costs the same in both tiers. Measured on AWS (k3s, m7i-flex.large):

| | Pods (`k8s`) | One resized pod (`k8s_resize`) |
|---|---|---|
| New capacity active after | 11.7 s | 0.11 s (median of 20 changes, max 0.16 s, no container restart) |
| Extra p95 after scaling up | × 2.1 for 5 s | none measurable |
| Load per 0.1 vCPU within the 500 ms SLA | 3.9 req/s | about 7.2 req/s |

**Limitation:** a single pod has no redundancy. If it fails, the service is down until it restarts.

## Training result

Kaggle Version #6, commit `b94331c`, PPO / DQN / DDPG × 5 seeds, 300 000 steps, 20 episodes per pattern. All patterns,
mean over the 5 seeds of each algorithm (`sim_eval_summary.csv`):

| Method | SLA violations % | Avg units | Mean reward |
|---|---|---|---|
| **PPO** | **4.0** | 5.32 | **−24.95** |
| DDPG | 4.9 | 5.07 | −25.11 |
| DQN | 14.8 | 4.00 | −34.72 |
| Threshold, 50 % CPU target | 5.6 | 5.73 | −30.22 |
| Threshold, 60 % | 9.4 | 5.17 | −32.87 |
| Threshold, 70 % | 13.1 | 4.64 | −35.73 |
| Static 5 / 6 / 7 units | 12.8 / 4.6 / 1.3 | 5 / 6 / 7 | −37.58 / −27.76 / −27.29 |

Released model against the fixed allocation of the same average cost (`equal_cost.csv`):

| Pattern | RL units | RL violations % | Fixed, same cost % |
|---|---|---|---|
| all patterns | 5.45 | **3.5** | 9.1 |
| `paper5min` | 5.53 | **4.1** | 19.1 |
| real traffic (training days) | 5.21 | **5.0** | 7.9 |
| real traffic, held out | 5.01 | **4.8** | 5.8 |

It has fewer violations on all 10 patterns.

## How far to trust this

* The released seed was picked from 15 models on the same episodes that are reported, so its 3.5 % is slightly
  optimistic. The mean over all PPO seeds is 4.0 %.
* On held-out real traffic the gain is small (18 %), and a fixed 6 units has a slightly better reward (−24.2 against −24.9).
* The simulator is rough: against three AWS runs its violation rates were off by 8.5 points on average.
* The profile comes from few AWS runs (one per setting).
