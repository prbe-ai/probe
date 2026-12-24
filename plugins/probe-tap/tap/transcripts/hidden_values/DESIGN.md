# What a saved chat hides, and what a person keeps

A chat is saved with every value that looks like a key replaced by `<redacted:rule>`. When it was no key, the chat's
agent is told once and one command saves that part as typed (agent feedback D34, D46, D50).

1. **Recorded** (`staged_batch.py`, from `Journal.stage`): each event the scrub changed goes to `<sid>.hidden`: id,
   turn, rules, count and place, never the value. A value split over two events marks both.
2. **Told**: the prompt hook (`plugins/probe/hooks/hidden_values_hook.py`, words in `sdk/marker/hidden_values.py`) reads
   the file and tells each event once. An import tells nobody, so `historical_only` batches are not recorded.
3. **Asked**: `probe session keep-secrets k3f9c2 "<why>"` writes `<sid>.keeps`. The CLI never sends a chat. The
   first reason given for an event stands and the command says so, unless what it asked for failed.
4. **Sent** (`shown_lines.py`, in the tap's loop): the line is read again from the chat's own file, sanitized as it was,
   not scrubbed, and sent to `POST /ingest/v1/sessions/{source}/{sid}/shown-lines` with the reason. The server writes
   `secrets.kept`; the engine shows those lines alone. At most 100 lines or 512 KB a request: it checks each against
   its saved batch, and the server waits 15 s. One it refuses stays hidden for good; its reason is saved with the
   outcome, and the command says which ids and why. While the server is down a keep waits like a batch: `is_new_ask`
   starts one early pass for each ask, no more. A request that gets no answer ends the pass and its lines then go last,
   in halves when the server answered others in that pass: one line it cannot answer for ends up alone and holds back no
   other, and a server that is down makes no request smaller. After a pass with no answer at all the next starts with
   one line, the one that missed least. The time of a line's first missing answer is kept in `.hidden`; a day later it
   is given up (`unanswered`) if it is alone and unanswered again while the engine answers a read of the chat. While
   the chat's file is not there nothing is sent or settled.
5. **Failed later**: a line that stays hidden after the command stopped waiting (30 s) is said once by the prompt hook;
   what the command said itself it marks as said (`mark_failures_said`). A helper chat's outcomes also go into the
   record of the person's chat.

**Why not send the chat again as a new stream** (the plan's first idea): the engine's door takes one, and hides the
value again before storing it. Lines beside the stream also cannot lose what the chat writes meanwhile.

**An id** (`event_ids.py`) is made from the event itself: its line's digest (`line_identity`) and its place in the
line. It never names another event, so a chat sent again from its start keeps what was kept and tells nothing twice. A
turn number cannot do that: lose the first prompt, and "turn 2" is what was turn 3, maybe a real key. So the command
refuses a number. A line with no uuid or time says the same as its twin; its stream and place then go into the id, and
sent again in a new stream it is told again and its keep is not carried over. The command answers its old id with the
new one (`find_replaced`).

**A prompt Claude Code writes twice** (`queued_prompts.py`): a `queue-operation` row as it is typed, then its own turn,
or a second `queue-operation` row when it joins the turn that runs. Both have the key of the first, so it is told and
counted once and one keep shows both rows; the turn told is the last row's. The first row says "the next turn", which is
one too few while others wait before it, until its copy is saved. The same words typed again are another value. Two
rows share a key only when the values they hide are the same ones, all in the text a person reads: read again from the
chat's own file and compared in memory, never written, logged or hashed. In doubt they are two, told twice: one keep
must never show a value its person was not told of. Sent again, a row keeps the key on record for it, so a keep still
holds when the first row is gone from the file. A keep is done when every row with its key is shown (`get_all_settled`);
asked again, it sends the ones that failed.

**Turn** is a description only: the count of the person's prompts up to the line, from 1 (`turns.py`). It is counted only
in a chat that had something hidden, from where the last count stopped.

**A helper agent's chat** has nobody to tell. Where helpers have live chats of their own (Codex, Antigravity) the file
names the chat that started it, so what it hid also goes into the record of the person's chat (`root_chat.py`), under
the helper's session id; the keep is written to the helper's own `.keeps`.

**What this does not do**: the server's own scan knows more rules than the tap's. What it alone hides is neither told
nor kept by itself; it shows when its event also had a value the tap hid and that one is kept. A helper's parent
that this machine's uploader has never held is told, and nothing above it is looked for.

`turns.py`, `source_lines.py`, `root_chat.py` and `shown_lines.py` import the journal inside functions: the journal imports this folder.
