"""What became of the messages a hook handed over, written into their chat's mailbox: shown, or waiting again (`settle`).
The Probe service settles an answer's receipt with it, a hook with no service its own output. STDLIB ONLY, Python 3.9:
the hooks copy it (`_message_handover.py`)."""

from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import json
import os
import stat
from pathlib import Path
from time import time
from typing import BinaryIO

#: `mailbox.ORIGIN_PROBE_TEAM`: shown only by a line that names it (`mailbox.InboxClaims`).
ORIGIN_PROBE_TEAM = "probe_team"
#: How much of a mailbox log is read, from its end.
LOG_TAIL_BYTES = 256 * 1024


def make_digest(text: "str | None", allow_all_text: "str | None") -> str:
    """Which version of a message this is, by its words: in a hook's claim line, its receipt and its `shown` line."""
    return hashlib.sha256(f"{text or ''}\0{allow_all_text or ''}".encode("utf-8", "replace")).hexdigest()[:16]


class NotRegularFile(OSError):
    """A FIFO or a folder at a file's place."""


def open_log(path: Path, flags: int) -> BinaryIO:
    """A regular file, opened without blocking: a FIFO planted at a log's place is an OSError, never a wait that holds
    up every chat the Probe service looks after."""
    fd = os.open(path, flags | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0) | getattr(os, "O_CLOEXEC", 0),
                 0o600)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise NotRegularFile(f"{path} is no regular file")
    return os.fdopen(fd, "rb" if flags & os.O_ACCMODE == os.O_RDONLY else "ab")


def list_files(folder: Path, pattern: str) -> "list[Path]":
    """`folder.glob(pattern)`, but an OSError when the disk does not list it: `glob` takes that for an empty folder."""
    try:
        names = os.listdir(folder)
    except (FileNotFoundError, NotADirectoryError):
        return []
    return [folder / name for name in names if fnmatch.fnmatchcase(name, pattern)]


def read_log(path: Path) -> "list[dict]":
    """The lines at the end of a mailbox log that name a message; none of one that cannot be read."""
    try:
        return load_log(path)
    except OSError:
        return []


def load_log(path: Path) -> "list[dict]":
    """`read_log`, but an OSError when the disk does not say what is in it."""
    try:
        with open_log(path, os.O_RDONLY) as handle:
            handle.seek(max(0, os.fstat(handle.fileno()).st_size - LOG_TAIL_BYTES))
            tail = handle.read().decode("utf-8", "replace")
    except (FileNotFoundError, NotRegularFile):
        return []
    out = []
    for line in tail.splitlines():
        with contextlib.suppress(ValueError):
            entry = json.loads(line)
            if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                out.append(entry)
    return out


def is_shown(shown: "list[dict]", message: dict) -> bool:
    """Does one of the shown log's lines name this message in this version (`mailbox.InboxClaims.shown_here`)? The Probe
    team's: as theirs. A line from before versions names none."""
    digest = make_digest(message.get("text"), message.get("allow_all_text"))
    return any(line["id"] == message["id"] and line.get("digest") in (None, digest)
               and (message.get("origin") != ORIGIN_PROBE_TEAM or line.get("origin") == ORIGIN_PROBE_TEAM)
               for line in shown)


def find_claimed(folder: Path, message_id: str) -> "tuple[Path, dict] | None":
    """The claimed file (plain name: its receipt done) and data of message `message_id`; None: not there, or not readable."""
    try:
        return load_claimed(folder, message_id)
    except OSError:
        return None


def load_claimed(folder: Path, message_id: str) -> "tuple[Path, dict] | None":
    """`find_claimed`, but an OSError when the disk does not say what is in it: never taken for one that is gone."""
    for path in list_files(folder, f"*-{message_id}.json"):
        if path.name.count(".") != 1 or path.name[: -len(".json")].rsplit("-", 1)[-1] != message_id:
            continue
        with contextlib.suppress(FileNotFoundError, NotRegularFile, ValueError):
            with open_log(path, os.O_RDONLY) as handle:
                data = json.loads(handle.read())
            if isinstance(data, dict) and data.get("id") == message_id:
                return path, data
    return None


def settle(record: dict, has_gone_out: bool, ledger) -> "list[dict]":
    """Settle what a hook handed over (`reads_hook._hand_over`'s record), each message by itself and once: said in an
    answer that went out it counts as shown, else it waits again. One that is gone, was settled before, has other words
    by now or was claimed anew is left as it is. `ledger`: the seen ledger's module. The messages shown now. Raises
    OSError when the disk refuses, a read too: settling again then does the rest."""
    root, name = Path(record["state"]) / "probe" / "reads", _get_folder_name(record["sid"])
    claimed, waiting = root / "claimed" / name, root / "messages" / name
    has_gone_out = has_gone_out and record.get("is_put", True)
    said = get_said(record)
    found = {one["id"]: load_claimed(claimed, one["id"]) for one in said if "id" in one}
    # After the files: a hook writes its claim's line before the file is there.
    shown_before, claims = load_log(claimed / "shown.jsonl"), load_log(claimed / "log.jsonl")
    shown, given_back = [], []
    for one in said:
        is_out = has_gone_out and one.get("is_said") is True
        if "id" not in one:
            if not is_out:
                _restore_line(one)
            continue
        path, message = found[one["id"]] or (None, None)
        if message is None or is_shown(shown_before, message) or one.get("digest") not in (
                None, make_digest(message.get("text"), message.get("allow_all_text"))):
            continue
        if is_out:
            shown.append(message)
        elif one.get("claim") is None or _get_last_claim(claims, one["id"], one["claim"]) == one["claim"]:
            waiting.mkdir(parents=True, exist_ok=True)
            for banner in record["banners"]:
                if banner.get("id") == one["id"]:  # before it waits: whoever takes it next takes its line too
                    _settle_banner(banner, False, ledger)
                    given_back.append(one["id"])
            with contextlib.suppress(FileNotFoundError):  # withdrawn this instant
                os.rename(path, waiting / path.name)
    if shown:
        _mark_shown(claimed / "shown.jsonl", shown, record["event"])
    ids = {one["id"] for one in said if "id" in one and one.get("is_said")}
    for banner in record["banners"]:
        if banner.get("id") in given_back:
            continue
        _settle_banner(banner, has_gone_out and banner.get("id") in (None, *ids), ledger)
    return shown


def get_said(record: dict) -> "list[dict]":
    """What a receipt's answer carries. Until CLI 0.1096 a hook wrote the ids alone, each in the answer."""
    said = record.get("said")
    return [{"id": one, "is_said": True} for one in record.get("ids", ())] if said is None else said


def _get_folder_name(sid: str) -> str:
    """`mailbox.layout._safe`: a session's folder."""
    return "".join(c for c in sid if c.isalnum() or c in "-_") or "session"


def _get_last_claim(claims: "list[dict]", message_id: str, unless: str) -> "str | None":
    """The token of the latest claim of message `message_id` by whoever shows it (`shows`: the service's own line has
    none), None for the pi extension's; `unless` no line says. A token seen before is no new claim: a hook that lost it
    writes its line too, maybe late."""
    last, seen = unless, set()
    for line in claims:
        token = line.get("receipt")
        if line["id"] != message_id or line.get("shows") != 1 or not isinstance(token, (str, type(None))):
            continue
        if token not in seen:
            last = token
            seen.update({token} - {None})
    return last


def _mark_shown(log_path: Path, messages: "list[dict]", by: str) -> None:
    """`mailbox.mark_shown`: an answer carrying these messages went out, each in this version. One of the Probe team's
    names its origin: shown under its own label (`mailbox.InboxClaims`)."""
    at = time()
    lines = [{"id": message["id"], "by": by, "at": at,
              "digest": make_digest(message.get("text"), message.get("allow_all_text")),
              **({"origin": ORIGIN_PROBE_TEAM} if message.get("origin") == ORIGIN_PROBE_TEAM else {})} for message in messages]
    with open_log(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)) as log:
        log.write("".join(json.dumps(line) + "\n" for line in lines).encode("utf-8"))


def _restore_line(line: dict) -> None:
    """A line for the researcher that did not reach the agent: the next hook says it."""
    with contextlib.suppress(OSError):
        marker = Path(line["marker"])
        if "state" in line and marker.read_text(encoding="utf-8") != line["state"]:
            return  # another state was said since
        if line.get("before") is None:
            marker.unlink()
        else:
            marker.write_text(line["before"], encoding="utf-8")


def _settle_banner(banner: dict, has_gone_out: bool, ledger) -> None:
    """The person's line, or a line marked told: said for good, or given back while its marker is still this one's."""
    if not has_gone_out and not _owns_marker(banner):
        return
    if banner.get("claim") is not None:
        claim = ledger.Claim(Path(banner["claim"]))
        claim.commit() if has_gone_out else claim.release()
    if not has_gone_out:
        with contextlib.suppress(OSError):
            os.unlink(banner["marker"])


def _owns_marker(banner: dict) -> bool:
    """Is a receipt's banner still its marker's owner? One that names the claim its marker holds (`told_claim`: pi's
    told line, `hook_routes._save_told_receipt`, `_session_marker.claim_manual_line`) owns it only while the marker
    still holds that claim: a later claim rewrote it (a second compaction's, for the same switch change too), and
    giving this one back must not delete it. A receipt from before claim ids names the mtime instead (`mtime_ns`)."""
    claim, claimed = banner.get("told_claim"), banner.get("mtime_ns")
    try:
        if claim is not None:
            return Path(banner["marker"]).read_text(encoding="utf-8")[:64].strip() == claim
        return claimed is None or os.stat(banner["marker"]).st_mtime_ns == claimed
    except (OSError, ValueError):
        return False
