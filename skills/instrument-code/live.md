# Ask a running job to stop, pause or save

Tell the run what it can do. `probe run send RUN stop` asks it (or `checkpoint`, `pause`, `resume`, `config lr=0.0001`, `eval_now --args '{"split": "val"}'`), and it answers at its next `run.log()`.

```python
from enum import StrEnum
from probe import CommandKind

run.on(CommandKind.CHECKPOINT, lambda: save_checkpoint())        # return the file's id
run.on(CommandKind.CONFIG, lambda values: set_lr(values["lr"]))  # Probe records the new value
run.on(CommandKind.STOP, lambda: trainer.request_stop())
run.on(CommandKind.PAUSE)  # waits in run.log() until you resume or stop it

class TrainerCommand(StrEnum):
    EVAL_NOW = "eval_now"

run.on(TrainerCommand.EVAL_NOW, lambda payload: evaluate(**payload))  # payload: the JSON you sent
```

- Use an enum, as above, never a plain string.
- Log once per step, so a pause holds between steps.
- STOP lets the job end cleanly. A forced stop kills the process.
- `probe run commands RUN` lists what a run accepts and what was asked. It refuses anything else at once.
- Hugging Face Trainer already does save, new `lr`, stop and pause. verl, SkyRL, ART and Harbor do pause.
- Lightning: add `ProbeCommands()` from `probe.integrations.lightning_commands` beside `ProbeLogger`.
- A plain script on several processes: call `probe.commands.sync()` on every process at the same point, every few steps. Without it, asks are refused.
