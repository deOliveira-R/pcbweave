"""One campaign at a time on this machine: campaigns share one machine and run from one queue.

A campaign holds an exclusive lock on one file (settings.LOCK_PATH) while it runs; a second campaign waits for it.
The operating system releases the lock when the holding process ends, however it ends, so a crashed campaign never
leaves the queue blocked. The file also says who holds it, for the message a waiting campaign prints.
"""
from __future__ import annotations

import contextlib
import datetime
import fcntl
import json
import os
import pathlib

from . import settings


class Busy(RuntimeError):
    """Another campaign holds the queue (raised only when not waiting)."""


@contextlib.contextmanager
def machine_queue(who, path=None, wait=True, say=print):
    """Hold the machine's campaign lock for the duration of the block. `who` names the campaign in the lock file."""
    path = pathlib.Path(path or settings.LOCK_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            f.seek(0)
            holder = f.read().strip() or "unknown"
            if not wait:
                raise Busy("the campaign queue %s is held by %s" % (path, holder))
            say("waiting for the campaign queue (%s), held by %s" % (path, holder))
            fcntl.flock(f, fcntl.LOCK_EX)
        try:
            f.seek(0)
            f.truncate()
            f.write(json.dumps({"campaign": who, "pid": os.getpid(),
                                "since": datetime.datetime.now(datetime.timezone.utc).isoformat()}) + "\n")
            f.flush()
            yield
        finally:
            f.seek(0)
            f.truncate()
            fcntl.flock(f, fcntl.LOCK_UN)
