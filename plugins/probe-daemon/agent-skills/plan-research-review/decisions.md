# Every decision the work must make

- **Data**: version, source, filtering, how train, val and test are split (random, by family or cluster, by time), leakage, preprocessing, normalization, features, what is dropped and why.
- **Method**: every term of every equation, defaults the paper never states, constants in the code that disagree with the paper, initialization, which checkpoint or weights, edges (end of epoch, empty or partial batch, padding).
- **Training**: optimizer, schedule, global or per-device batch size, steps, precision, clipping, seeds, early stopping, how often to save checkpoints.
- **Evaluation**: the exact metric and its code, which split, how scores are combined, seeds or samples, intervals, and what counts as reproduced: the target number (its table) and the tolerance.
- **Baselines and controls**: which, at what budget, on the same data and eval. The ablations the claim needs.
- **Compute**: hardware, node and GPU counts, and anything in the code that assumes one (world size, per-node batch math, fixed device counts). Library, CUDA and container versions.
- **Recording**: always Probe. What each run logs so its result can be found later (`instrument-code`). Register each GPU machine the work sets up (`compute-setup`).

## How to ask

```
D<N> - <short title>

<what has to be decided, in plain words, and where it comes from: paper §, repo:path:line>

Why it matters: <what a wrong pick costs: a wrong number, an unfair comparison, wasted GPU-hours>

Recommendation: A - <one-line reason, with its source>

A) <option> (recommended) - <what it means concretely>
B) <option> - <what it means concretely>
```
