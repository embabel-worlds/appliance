#!/usr/bin/env python3
"""Every name the CLI gives a file of its own is in the registry (embabel_setup/ownfiles.py), and every reader asks it.

WHY THIS EXISTS. The CLI leaves files beside an appliance's real ones: journals and SQLite files set aside by a
move or an import, a marker beside a copy nobody verified, the .env it kept as a way back, the graph lock. Each
reader that did not know one of them misread it — a set-aside journal counted as a store and pinned the engine
over an empty graph, the kept .env read as a second appliance — and each time the fix was one more string in one
more reader. Now the writers build those names through ownfiles and the readers ask it, and this holds both ends:

  - GREPPING THE WRITERS: no string in the package spells one of those names itself; it comes from ownfiles.
  - RUNNING THE WRITERS: the names `graph migrate`, `embabel import`, a restore and the lock actually produce are
    each recognised by the registry, and by the readers that use it — the store probe, installed_instances and
    uninstall.

    python3 scripts/check-own-files.py
"""
import ast
import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from embabel_setup import (  # noqa: E402
    backup, bundleimport, dockerlib, graphdecide, graphlock, graphmigrate, graphview, ownfiles, settings,
)

failures = []


def check(ok: bool, message: str) -> None:
    if not ok:
        failures.append(message)


STAMP = "20261215-010203"

# ── grepping the writers ─────────────────────────────────────────────────────
# What a name of the CLI's own looks like when a writer spells it out: a set-aside or kept mark, the marker, the lock.
OWN_NAME = re.compile(r"(before|failed)-[a-z]|unverified|graph-lock")
check(all(OWN_NAME.search(n) for n in (*ownfiles.SET_ASIDE_MARKS, ownfiles.UNVERIFIED_COPY, ownfiles.UNVERIFIED_COPY_TEMP,
                                       ownfiles.KEPT_ENV_MARK, ownfiles.BEFORE_RESTORE, ownfiles.LOCK_FILE)),
      "the grep below would not find every name the registry holds")


def strings(path):
    """Every string literal in [path] that code uses — f-string parts included, docstrings not."""
    tree = ast.parse(open(path, encoding="utf-8").read(), path)
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docstrings.add(id(first.value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            yield node.lineno, node.value


writers = [os.path.join("embabel_setup", f) for f in sorted(os.listdir("embabel_setup")) if f.endswith(".py")]
writers += ["setup.py", "worlds.py"] if os.path.exists("worlds.py") else ["setup.py"]
for path in writers:
    if path.endswith("ownfiles.py"):
        continue
    for line, text in strings(path):
        found = OWN_NAME.search(text)
        # A sentence a person reads may say "before-migrate" in passing; a name has no space in it.
        if found and " " not in text.strip():
            check(False, f"{path}:{line} spells {text!r} itself — build it with embabel_setup/ownfiles.py")

# Each name in the registry has a writer that uses it, by its registry name.
source = {path: open(path, encoding="utf-8").read() for path in writers if not path.endswith("ownfiles.py")}
for name in ("BEFORE_MIGRATE", "FAILED_MIGRATE", "BEFORE_IMPORT", "FAILED_IMPORT", "UNVERIFIED_COPY", "UNVERIFIED_COPY_TEMP",
             "set_aside_suffix", "is_set_aside", "kept_settings_path", "restored_over_path", "lock_file_name"):
    check(any(re.search(rf"\b{name}\b", text) for text in source.values()), f"nothing writes ownfiles.{name}")
check(set(ownfiles.SET_ASIDE_MARKS) == {ownfiles.BEFORE_MIGRATE, ownfiles.FAILED_MIGRATE, ownfiles.BEFORE_IMPORT,
                                        ownfiles.FAILED_IMPORT}, "a set-aside mark has no name in the registry")
# One registry: the modules that write and read these names import them from ownfiles, and define none of their own.
for module in (graphmigrate, bundleimport, graphview):
    for name in ("SET_ASIDE_MARKS", "BEFORE_MIGRATE", "FAILED_MIGRATE", "BEFORE_IMPORT", "FAILED_IMPORT", "UNVERIFIED_COPY",
                 "UNVERIFIED_COPY_TEMP", "set_aside_suffix", "is_set_aside"):
        if hasattr(module, name):
            check(getattr(module, name) is getattr(ownfiles, name), f"{module.__name__}.{name} is not ownfiles.{name}")
    check(not re.search(r"^(SET_ASIDE_MARKS|_SET_ASIDE|UNVERIFIED_COPY\w*|(BEFORE|FAILED)_\w+)\s*=|^def (set_aside_suffix|is_set_aside)\b",
                        open(module.__file__, encoding="utf-8").read(), re.M),
          f"{module.__name__} defines a name of the CLI's own files itself, beside the registry")

# ── running the writers ──────────────────────────────────────────────────────
# What the data-volume writers move things to, read off the shell they actually run.
scripts = []


def capture(script, *args, **kwargs):
    scripts.append(script if isinstance(script, str) else " ".join(map(str, script)))
    return subprocess.CompletedProcess([], 0, b"", b"")


with tempfile.TemporaryDirectory() as checkout, patch.object(settings, "APPLIANCE_DIR", checkout), \
        patch.dict(os.environ, {}, clear=False), contextlib.redirect_stdout(io.StringIO()):
    settings.use_instance(settings.DEFAULT_INSTANCE)
    open(settings.env_path(), "w").close()
    with patch.object(graphmigrate, "_in_data_volume", side_effect=capture), \
            patch.object(graphmigrate.stores, "configure", return_value=False), \
            patch.object(graphmigrate, "_compose", side_effect=capture):
        move = graphmigrate.Move("worlds", "sqlite", "neo4j")
        kept = graphmigrate._keep(STAMP)
        graphmigrate._prepare_target(move, STAMP)
        check(any(ownfiles.UNVERIFIED_COPY_TEMP in s and f"mv {ownfiles.UNVERIFIED_COPY_TEMP} {ownfiles.UNVERIFIED_COPY}" in s
                  for s in scripts), "`graph migrate` no longer writes the marker whole before it moves anything")
        # The rollback reads the marker back (_look): here nothing answers, so it sets nothing aside.
        graphmigrate._roll_back(move, kept, False, None)
    with patch.object(graphmigrate, "_in_data_volume", side_effect=capture), \
            patch.object(bundleimport, "_helper", side_effect=lambda image, script: capture(script)), \
            patch.object(bundleimport, "_compose", side_effect=capture), \
            patch.object(bundleimport, "set_env_var"), patch.object(bundleimport.stores, "configure"):
        bundleimport._prepare_store("sqlite", STAMP, False)
        check(f"mv {ownfiles.UNVERIFIED_COPY_TEMP} {ownfiles.UNVERIFIED_COPY}" in scripts[-1],
              "`embabel import` no longer writes the marker")
        bundleimport._swap_worlds("img", "/staging", STAMP)
        # On a server's store, so the worlds' own undo runs here (on SQLite it is the recovery script, read below).
        bundleimport._roll_back("worlds", "app", "img", kept, STAMP, "postgres", True, False, None)
    # The recovery a refusal prints, and a SQLite rollback runs: what it moves things to, for both verbs.
    for before in (ownfiles.BEFORE_MIGRATE, ownfiles.BEFORE_IMPORT):
        suffix = ownfiles.set_aside_suffix(before, STAMP)
        scripts.append(graphmigrate._recovery([suffix, "graph.sqlite"], ["graph.sqlite", f"graph.sqlite.{suffix}"],
                                              ["users", f"users.{suffix}"]).script)
    moved_to = set()
    for script in scripts:
        moved_to |= set(re.findall(r'mv "?[^ ";]+"? "?([^ ";]+)"?', script))
    aside = {name for name in moved_to if STAMP in name}
    check(len(aside) >= 6, f"the writers' set-aside moves were not found in what they ran: {sorted(moved_to)}")
    for name in aside:
        check(ownfiles.is_set_aside(name), f"{name!r}, set aside by a writer, is not one the registry knows")
    marks = {m for name in aside for m in ownfiles.SET_ASIDE_MARKS if f".{m}-{STAMP}" in name}
    check(marks == set(ownfiles.SET_ASIDE_MARKS), f"a writer's mark is missing from what was found: {sorted(marks)}")

    # The settings kept as a way back: the move's and a restore's, for this instance and for another.
    restored = ownfiles.restored_over_path(settings.env_path())
    open(restored, "w").close()
    for path in (*filter(None, kept), restored):
        check(ownfiles.is_kept_settings(os.path.basename(path)), f"{path} is not a kept settings file to the registry")
    with patch.object(dockerlib, "_docker", return_value=None):
        check(settings.installed_instances() == [settings.DEFAULT_INSTANCE],
              f"a kept .env reads as an instance: {settings.installed_instances()}")
        settings.use_instance("second")
        open(settings.env_path(), "w").close()
        graphmigrate._keep(STAMP)
        open(ownfiles.restored_over_path(settings.env_path()), "w").close()
        second = ownfiles.kept_settings_of(checkout, settings.env_file())
        check(settings.installed_instances() == [settings.DEFAULT_INSTANCE, "second"],
              f"a second instance's kept .env reads as an instance: {settings.installed_instances()}")
    settings.use_instance(settings.DEFAULT_INSTANCE)
    default = ownfiles.kept_settings_of(checkout, settings.env_file())
    check(sorted(map(os.path.basename, default)) == sorted([f".env.before-graph-migrate-{STAMP}", ".env.before-restore"]),
          f"the default instance's kept settings are not exactly its own: {default}")
    check(sorted(map(os.path.basename, second)) == sorted([f".env.second.before-graph-migrate-{STAMP}",
                                                          ".env.second.before-restore"]),
          f"the second instance's kept settings are not exactly its own: {second}")

    # The lock, for each instance, is never an instance.
    for name in (settings.DEFAULT_INSTANCE, "second"):
        settings.use_instance(name)
        with graphlock.graph_lock("check"):
            pass
        check(os.path.basename(graphlock.lock_path()).startswith(ownfiles.LOCK_FILE), "the lock is not the registry's")
    settings.use_instance(settings.DEFAULT_INSTANCE)
    with patch.object(dockerlib, "_docker", return_value=None):
        check(settings.installed_instances() == [settings.DEFAULT_INSTANCE, "second"],
              f"a lock file reads as an instance: {settings.installed_instances()}")

# backup.restore keeps what it replaces through the registry.
check("restored_over_path(current)" in open(backup.__file__).read(), "restore names what it set aside itself")

# ── the store probe asks the registry ───────────────────────────────────────
# Each set-aside journal and SQLite file, the marker, and a real graph, through the real probe script.
with tempfile.TemporaryDirectory() as data:
    graph = os.path.join(data, "graph")
    os.makedirs(graph)

    def probe():
        def run(*argv, **_kwargs):
            done = subprocess.run(["sh", "-c", argv[-1].replace("/data", data)], capture_output=True, text=True)
            return subprocess.CompletedProcess(argv, done.returncode, done.stdout.replace(data, "/data"), "")
        with patch.object(dockerlib, "_docker", side_effect=run):
            return graphview._read_data_volume()

    for mark in ownfiles.SET_ASIDE_MARKS:
        for name in ("memory.journal", "graph.sqlite"):
            open(os.path.join(graph, f"{name}.{ownfiles.set_aside_suffix(mark, STAMP)}"), "w").close()
    seen = probe()
    check(seen is not graphdecide.UNKNOWN and seen[1] is None, f"a set-aside file read as a store: {seen}")
    open(os.path.join(graph, "memory.journal"), "w").close()
    seen = probe()
    check(seen[1] is not None and seen[1].verified and seen[1].kind == "snapshot", f"a journal was not read: {seen}")
    open(os.path.join(graph, ownfiles.UNVERIFIED_COPY), "w").close()
    seen = probe()
    check(seen[1] is not None and not seen[1].verified, f"a copy marked unverified read as verified: {seen}")

if failures:
    print("\n".join("FAIL " + f for f in failures))
    sys.exit(1)
print("ok — every name the CLI writes beside an appliance is the registry's, and every reader knows it")
