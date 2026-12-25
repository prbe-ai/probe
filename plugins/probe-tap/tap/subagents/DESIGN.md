# Sub-agents' chats

While a Claude chat is captured, the chats of the sub-agents it starts are captured too
(`<project>/<chat>/subagents/**/agent-*.jsonl`: nested ones and a workflow's as well). Each goes whole, under
the id an import of it uses (`get_subagent_session_id`), and every batch names the chat that started it
(`parent_session_id`). Claude Code writes the top chat's id in every one of them, a nested one's too, so the
parent is always the top chat: the one that is captured, and the one a person deletes.

| File | Job |
|---|---|
| `subagents.py` | one thread per server, team and agent; when the next pass runs |
| `sweep.py` | one pass: which files, in what order, how much |
| `parent_chat.py` | which chats are captured, and when Probe was on for each |
| `finder.py` | the files, without looking at finished ones again |

## What may go

- **Only while its parent is captured.** The parent has a live row in the chats' journal, is not deleted, Probe is on
  for it (`capture_gate.verdict`) and its folder (or the sub-agent's own) is not in `.disabled_paths`. Asked before
  every batch is built and again before it goes; one built while the switch moved is taken back. A chat that was only imported, or never captured, has no such row: its sub-agents are
  the import's, with its own consent.
- **Lines from an off time are left out, by their time** (`off_times`, as when a rewritten chat is sent again): the
  byte gaps of the parent's file say nothing about another file. A line with no time takes the latest one before it;
  before the first, it is left out. Left out the same way:
  - lines from before this computer kept off times;
  - lines from while transcripts were off for Claude Code (`probe capture off`). The lift seals the chats by byte
    and keeps the time of the off in `capture-off-times.json` (`capture_off_times`). Nothing says when an earlier off
    was, so lines from before that file began (this version's first run) are left out too: what sub-agents wrote
    before it is the import's, with its own consent;
  - lines from while another team had the parent and this one did not, read from every other team's journal on this
    computer. Until the parent writes a line for this team again, that time has no end.

  A folder taken out of `.disabled_paths` again has no off time: the chat's own lines of then go too, and so do its
  sub-agents'. A file with no line to send is never begun.
- **No daemon, title, notification or reader.** Values hidden in a sub-agent's lines are not told to the
  chat's agent.

## Never in the way of the chats

- **A journal of its own**, in `subagents/` beside the chats' journals. An older tap drains every row it finds in a
  journal it can see, and would send these through the main door without their parent. It is never pruned.
- **A thread of its own**, half of one core at most (it rests as long as it worked), and none while a chat's own
  pass runs in this process (up to 10 s a batch: they share one interpreter). A pass starts at most each 60 s
  and takes up to 50 files and 64 MB, newest first, at most 4 batches of one file; there is no age limit.
- **Finished files cost nothing.** Once a chat's sub-agents are all sent, only its own file and their folders are
  looked at (one `stat` each): Claude Code writes the start and the result of a sub-agent into its chat. A
  sub-agent is watched for an hour after its last line, since it can go on alone.
- **It outlives its recorder.** In the Probe service the thread goes on when the chat ends, and the service stays
  while bytes go (`is_sending`). A `tap watch` process ends with its chat: what is left goes with the next
  captured chat on this computer.

## The server's answers

- **An older server** has no `/sessions/<route>/subagents`: 404, nothing is stored or listed, and it is asked again
  in an hour. The main door is never used, since an old one drops the field and lists the chat.
- **410**: the parent (or the sub-agent) was deleted. It is marked, and never sent or asked about again.
- **Not reachable, or refusing the key**: nothing is lost; the next pass waits longer each time, up to 10 minutes.
  A file that fails alone, at the server or on this disk, waits by itself, up to an hour.
- **What was sent before** is read from the server first, so an import of the same sub-agent is gone on with in the
  same stream. A file that was rewritten is left as it is until it changes (one warning).
- **Finished** means nothing written for 10 minutes: its last batch says so. One that goes on is sent on.
