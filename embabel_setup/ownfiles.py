"""The names this CLI gives the files it makes beside an appliance's own, kept in one place.

WHY. Each of them sits where something real is read: a set-aside journal beside the graph, a
marker in the graph's directory, a kept .env beside the instances' .env files, the lock beside
those. Every reader that did not know one of them misread it — a journal a failed move set aside
counted as a store and pinned the engine over an empty graph, a copy nobody verified counted as
the graph, the .env a move kept read as a second appliance. So the writers build these names here
and the readers ask here: the store probe (graphview), installed_instances (settings) and
uninstall. scripts/check-own-files.py holds every writer to this module.

Nothing here imports the rest of the package: settings reads it, and settings is imported by
everything.
"""

from __future__ import annotations
import os
import re

# SET ASIDE, never deleted, on the data volume: `<name>.<mark>-<stamp>`, stamp `%Y%m%d-%H%M%S`.
# What `graph migrate` moved out of the target's way, and the copy a failed one left (graphmigrate).
BEFORE_MIGRATE = "before-migrate"
FAILED_MIGRATE = "failed-migrate"
# The same two for `embabel import`, on the graph's files and on the worlds (bundleimport).
BEFORE_IMPORT = "before-import"
FAILED_IMPORT = "failed-import"
SET_ASIDE_MARKS = (BEFORE_MIGRATE, FAILED_MIGRATE, BEFORE_IMPORT, FAILED_IMPORT)

# In /data/graph from before a `graph migrate` or `embabel import` boot can write a byte there until
# the copy verified, or until a rollback has set the copy aside: while it is there the files beside it
# are a half copy, never a graph. One name a line: the run's set-aside suffix (`before-migrate-<stamp>` or
# `before-import-<stamp>`), then each SQLite file, and for an import each world directory, that was in
# place (graphmigrate._mark_copy). Written whole as UNVERIFIED_COPY_TEMP, then renamed: a stop before the
# rename leaves that, which marks nothing, and nothing has moved yet.
UNVERIFIED_COPY = "migrate-unverified"
UNVERIFIED_COPY_TEMP = f"{UNVERIFIED_COPY}.tmp"

# KEPT beside the settings, as the way back. `graph migrate` and `embabel import` keep the old .env
# and secrets.env as `<file>.before-graph-migrate-<stamp>`; a restore keeps what it replaced as
# `<file>.before-restore`. Both start `.env.`, which is how an instance's settings file is named.
KEPT_ENV_MARK = "before-graph-migrate"
BEFORE_RESTORE = "before-restore"

# The graph lock (graphlock.py): `.graph-lock` for the default instance, `.graph-lock.<name>` for
# another. Not `.env.<name>`, which would read as an instance.
LOCK_FILE = ".graph-lock"

# The stamp in a set-aside name, `%Y%m%d-%H%M%S`.
STAMP_PATTERN = r"\d{8}-\d{6}"
_SET_ASIDE = re.compile(r"\.(" + "|".join(map(re.escape, SET_ASIDE_MARKS)) + r")-" + STAMP_PATTERN + "$")


def set_aside_suffix(mark: str, stamp: str) -> str:
    """What follows `<name>.` in a set-aside name."""
    assert mark in SET_ASIDE_MARKS, mark
    return f"{mark}-{stamp}"


def is_set_aside(name: str) -> bool:
    """A file this CLI moved out of the way: not the thing whose name it starts with."""
    return _SET_ASIDE.search(name) is not None


def kept_settings_path(path: str, stamp: str) -> str:
    """Where a move or an import keeps the settings file at [path] as its way back."""
    return f"{path}.{KEPT_ENV_MARK}-{stamp}"


def restored_over_path(path: str) -> str:
    """Where a restore keeps the file at [path] that it replaced."""
    return f"{path}.{BEFORE_RESTORE}"


def is_kept_settings(entry: str) -> bool:
    """A settings file kept as a way back, by any instance: never an instance's own settings."""
    return f".{KEPT_ENV_MARK}-" in entry or entry.endswith(f".{BEFORE_RESTORE}")


def kept_settings_of(directory: str, settings_file: str) -> list[str]:
    """The kept copies of ONE instance's settings file in [directory]: `<file>.<kept mark>…` exactly, so the
    default instance's `.env` never claims `.env.second.before-restore`, which is the second instance's."""
    try:
        entries = os.listdir(directory)
    except OSError:
        return []
    prefix = f"{settings_file}."
    return sorted(os.path.join(directory, entry) for entry in entries
                  if entry.startswith(prefix) and (entry[len(prefix):] == BEFORE_RESTORE
                                                   or entry[len(prefix):].startswith(f"{KEPT_ENV_MARK}-")))


def lock_file_name(instance: str, default_instance: str) -> str:
    return LOCK_FILE if instance == default_instance else f"{LOCK_FILE}.{instance}"
