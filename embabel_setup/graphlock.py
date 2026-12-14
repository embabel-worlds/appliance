"""One command at a time on an appliance's graph: the move, the decision to move, a backup, a restore, an import.

WHY. Two terminals, or a cron backup during an upgrade, can both find an undeclared Neo4j install and
both run the move. The second one's copy of .env then holds the first one's GRAPH_TYPE=EMBABEL, its
`stop` kills the first one's import, and its rollback puts EMBABEL back over a store that has just been
set aside empty: the graph is stranded in Neo4j behind an engine that holds nothing. A backup taken in
the middle carries that half state into the folder somebody restores from.

A KERNEL LOCK, NOT A FILE THAT EXISTS. flock on POSIX, msvcrt.locking on Windows: both belong to the
open file, so a holder that dies — killed, crashed, the machine's power — releases it with its last
handle, and no stale file can ever block the next run. The file is left in place; only the lock on it
means anything. It holds a line naming its holder, which is what a waiting run prints.

A SECOND RUN WAITS, FOR A WHILE, rather than refusing at once. What it wanted is almost always still
right afterwards, and usually already done: the first run moved the graph, and the second, re-reading
once it has the lock, finds GRAPH_TYPE=EMBABEL and starts. Refusing would hand that to the person (or
fail the cron job) for nothing. Bounded, so a cron job never hangs on a lock held by something stuck:
past WAIT_SECONDS it stops, having changed nothing, and says what was holding the graph.

Re-entrant within one process. Nothing nests a hold today (`upgrade` decides and moves under the one hold
pin_before_start takes), but a hold nested later would otherwise wait out WAIT_SECONDS on itself.
"""

from __future__ import annotations
import contextlib
import os
import time

from .core import SetupError
from .ownfiles import lock_file_name
from .settings import DEFAULT_INSTANCE, env_path, instance

WAIT_SECONDS = 30 * 60
POLL_SECONDS = 2
# Windows locks byte ranges, and a locked range cannot be read by anyone else: the lock sits well past the
# holder's line so a waiting run can still read who it is waiting for.
_WINDOWS_LOCK_OFFSET = 1 << 20

_depth = 0


def lock_path() -> str:
    return os.path.join(os.path.dirname(env_path()), lock_file_name(instance(), DEFAULT_INSTANCE))


@contextlib.contextmanager
def graph_lock(doing: str):
    """Held for [doing]; waits up to WAIT_SECONDS for another holder, then raises SetupError naming it."""
    global _depth
    if _depth:
        _depth += 1
        try:
            yield
        finally:
            _depth -= 1
        return
    fd, writable = _open()
    try:
        _acquire(fd)
        if writable:
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, f"process {os.getpid()}, since {time.strftime('%H:%M')}: {doing}\n".encode())
            os.ftruncate(fd, os.lseek(fd, 0, os.SEEK_CUR))
        _depth = 1
        try:
            yield
        finally:
            _depth = 0
            _unlock(fd)
    finally:
        os.close(fd)


def _open() -> tuple[int, bool]:
    """The lock file, and whether this run may write its line into it. Readable by anybody, and locked read-only
    when it is another user's — a root cron backup made it — because the lock needs only an open file, and a
    run that could not open one stopped with a permission error at every start after."""
    path = lock_path()
    try:
        return os.open(path, os.O_RDWR | os.O_CREAT, 0o644), True
    except PermissionError:
        pass
    try:
        return os.open(path, os.O_RDONLY), False
    except OSError as e:
        raise SetupError(f"{path} could not be opened ({e.strerror}), so nothing could be sure no other embabel "
                         "command is working on this appliance's graph. Nothing was changed.") from e


def _acquire(fd: int) -> None:
    if _try_lock(fd):
        return
    holder = _holder(fd)
    print(f"  Another embabel command is working on this appliance's graph ({holder}). Waiting for it to "
          f"finish, up to {WAIT_SECONDS // 60} minutes; Ctrl-C stops waiting and changes nothing.")
    deadline = time.monotonic() + WAIT_SECONDS
    while not _try_lock(fd):
        if time.monotonic() >= deadline:
            raise SetupError(f"Another embabel command was still working on this appliance's graph after "
                             f"{WAIT_SECONDS // 60} minutes ({_holder(fd) or holder}), so this one stopped "
                             "before touching it. Run it again once that one has finished.")
        time.sleep(POLL_SECONDS)


def _holder(fd: int) -> str:
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        line = os.read(fd, 512).decode(errors="replace").strip()
    except OSError:
        line = ""
    return line or "its process did not say what it is"


if os.name == "nt":
    import msvcrt

    def _try_lock(fd: int) -> bool:
        os.lseek(fd, _WINDOWS_LOCK_OFFSET, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _unlock(fd: int) -> None:
        os.lseek(fd, _WINDOWS_LOCK_OFFSET, os.SEEK_SET)
        with contextlib.suppress(OSError):
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)
