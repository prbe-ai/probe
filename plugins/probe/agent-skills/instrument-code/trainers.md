# Lightning, Hugging Face and Ray Tune

## PyTorch Lightning

Install `probe-research[lightning]`.

```python
from probe.integrations.lightning import ProbeLogger

trainer = Trainer(logger=ProbeLogger(name="Higher learning rate"))
```

Pass it (or `probe.init()`) `total_steps=`, if known.

## Hugging Face

Install `probe-research[huggingface]`. Use one, not both:

```python
import probe.integrations.huggingface

args = TrainingArguments(output_dir="out", report_to="probe")
```

```python
from probe.integrations.huggingface import ProbeCallback

trainer = Trainer(model=model, args=args, callbacks=[ProbeCallback(name="Higher learning rate")])
```

## Both

- If `probe.init()` already opened a run, they use it. Otherwise each Trainer opens one.
- Only rank 0 logs.
- `probe.finish()` or the end of the script ends the run.
- The researcher named an experiment: add `experiment="SLUG"`.
- They record where each checkpoint is, not the file. To store the files too: `checkpoints="upload"`, or `PROBE_CHECKPOINTS=upload` with `report_to="probe"`. Parts of a checkpoint on other machines are not collected.
- Get one back: `probe artifact download --run RUN --checkpoint best -o FOLDER`. In Python: `row = client.checkpoint(RUN_ID, "best")`, then `client.download_checkpoint(row, FOLDER)`.

## Ray Tune

- Open one run per trial, inside the trainable.
- A function trainable's run ends by itself, as `completed`.
- A `tune.Trainable` class must call `probe.finish()` in `cleanup()`. Otherwise Tune kills it first, and the run stays `running` or says `failed`.

## A trainer that opens its own run

Miles, ART, SkyRL, verl, TRL, Harbor and Ray may ignore the run you gave them.

- Set what they read: `PROBE_PROJECT`, the experiment, the run's name, its `external_id`. `rl-frameworks.md` has each one, and what makes a relaunch find its run.
- Its Probe support records the config? Don't pass one yourself.
- Then check where it wrote. Each Ray worker has the `PROBE_RUN_ID` it joined. A default project name collects runs without telling you (Miles: `miles`).
- An empty run may mean you looked at the wrong one.
