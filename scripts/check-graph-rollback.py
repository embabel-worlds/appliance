#!/usr/bin/env python3
"""A failed `embabel import` or `graph migrate` into SQLite leaves the graph that was there, and never a half copy
that reads as one.

WHY THIS EXISTS. Both verbs set /data/graph's SQLite files aside and boot the server once to write a copy there.
An import that failed used to set its copy aside and never put back the graph it had moved out of the way: the
appliance restarted on an empty store under a message saying it was back as it was (#224). And a rollback cut
short — Docker gone, a second Ctrl-C — left the half copy beside a .env that may not have been put back, for the
next look to read as this install's graph. So the copy is marked unverified before the boot can write a byte, the
mark comes off only once it verified or was set aside, and the store probe reads a marked directory, or a file
this CLI set aside, as no store at all.

What is real here: the shell scripts that set aside, mark and put back, run by `sh` against a scratch tree that
stands in for the data volume, and the probe that reads it. What is patched: Docker, compose, and the import boot
itself, which check-store-rollback.py and the server's tests cover.

    python3 scripts/check-graph-rollback.py
"""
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

from embabel_setup import bundleimport, dockerlib, graphmigrate, pins, settings  # noqa: E402
from embabel_setup.core import SetupError  # noqa: E402

failures = []
# The marker's name, read from the code that writes it; the literal only so this runs against a tree without one.
MARKER = getattr(graphmigrate, "UNVERIFIED_COPY", "migrate-unverified")
STAMP = "20261215-000000"
NEO4J_ENV = "EMBABEL_PORT_BASE=11042\nGRAPH_TYPE=NEO4J\n"
SQLITE_ENV = "EMBABEL_PORT_BASE=11042\nGRAPH_TYPE=EMBABEL\nVC_EMBABEL_STORE=sqlite\n"
POSTGRES_ENV = "EMBABEL_PORT_BASE=11042\nGRAPH_TYPE=EMBABEL\nVC_EMBABEL_STORE=postgres\n"
# What an import's worlds swap left in /data/embabel/assistant/users, filled by on_volume: "original" is this
# appliance's, "bundle" the bundle's.
worlds = {}


def check(ok: bool, message: str) -> None:
    if not ok:
        failures.append(message)


def env_of(text):
    found = {}
    for line in (text or "").splitlines():
        parsed = settings._dotenv_assignment(line)
        if parsed:
            found[parsed[0]] = parsed[1]
    return found


def run_in(root):
    """`docker run … -v <volume>:/data <helper> sh -c <script>`, run here with /data moved to [root]."""
    def run(argv):
        script = re.sub(r"(?<![\w.])/data\b", root, argv[-1])  # not the data in /data/staging/data
        done = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
        return subprocess.CompletedProcess(argv, done.returncode, done.stdout.replace(root, "/data"), done.stderr)
    return run


def probe(root, files=None):
    """What pins' store probe reads in /data/graph under [root], after [files] are created there."""
    for name in files or ():
        os.makedirs(os.path.join(root, "graph"), exist_ok=True)
        open(os.path.join(root, "graph", name), "w").close()
    with patch.object(pins, "volume_exists", return_value=True), \
            patch.object(dockerlib, "_docker", side_effect=lambda *argv, **_k: run_in(root)(argv)):
        return pins._embabel_store_on_disk()


def on_volume(verb, *, fail=None, docker_dies=False, interrupt_rollback=False, prepare_fails=False, blip=False,
              env_text=NEO4J_ENV, original=None, volume=None, worlds_fail=False):
    """One `embabel import` or `graph migrate --to embabel` (from Neo4j) against a scratch data volume. [original] is a
    graph.sqlite already in /data/graph; [blip], Docker gone only for the first look at the volume; [volume], a scratch
    data volume to leave behind for a second run; [worlds_fail], the import rollback's worlds move failing. Returns (what was raised, the files left in /data/graph, what the
    probe read there, .env after, graph.sqlite's contents after)."""
    with tempfile.TemporaryDirectory() as checkout, \
            (contextlib.nullcontext(volume) if volume else tempfile.TemporaryDirectory()) as data:
        with open(os.path.join(checkout, ".env"), "w") as f:
            f.write(env_text)
        graph = os.path.join(data, "graph")
        if original is not None:
            os.makedirs(graph)
            with open(os.path.join(graph, "graph.sqlite"), "w") as f:
                f.write(original)
        docker = {"up": not (prepare_fails or blip)}
        calls = {"stops": 0}
        for where, held in (("embabel/assistant/users", "original"), ("staging/data/users", "bundle"),
                            ("embabel/assistant/admin/themes", "original"), ("staging/data/admin/themes", "bundle")):
            os.makedirs(os.path.join(data, where))
            open(os.path.join(data, where, held), "w").close()

        def in_volume(script, timeout=300):
            if not docker["up"]:
                docker["up"] = blip
                return None
            return run_in(data)(["sh", "-c", script])

        def helper(_image, script, **_kwargs):
            if not docker["up"] or (worlds_fail and "failed-import" in script):
                return subprocess.CompletedProcess([], 125, b"", b"Cannot connect to the Docker daemon")
            done = run_in(data)(["sh", "-c", script])
            return subprocess.CompletedProcess([], done.returncode, done.stdout.encode(), done.stderr.encode())

        def boot(*_args):
            if settings.env_file_value("VC_EMBABEL_STORE") != "postgres":   # a server's store is written over there
                os.makedirs(graph, exist_ok=True)
                with open(os.path.join(graph, "graph.sqlite"), "w") as f:
                    f.write("half")   # the copy, half written
            if docker_dies:
                docker["up"] = False
            if fail is KeyboardInterrupt:
                raise KeyboardInterrupt
            if fail:
                raise SetupError(fail)
            return {"status": "verified"}

        def compose(mode, *argv, **_kwargs):
            if interrupt_rollback and argv[:1] == ("stop",) and calls["stops"]:
                raise KeyboardInterrupt  # the second Ctrl-C, as the rollback stops the app
            calls["stops"] += argv[:1] == ("stop",)
            return subprocess.CompletedProcess(argv, 0, "", "")

        raised = None
        common = [patch.object(settings, "APPLIANCE_DIR", checkout),
                  patch.dict(os.environ, {k: v for k, v in os.environ.items() if k != "GRAPH_TYPE"}, clear=True),
                  patch.object(graphmigrate, "_in_data_volume", side_effect=in_volume),
                  patch.object(graphmigrate.stores, "configure", return_value=False),
                  contextlib.redirect_stdout(io.StringIO())]
        if verb == "import":
            own = [patch.object(bundleimport, "_helper", side_effect=helper),
                   patch.object(bundleimport.stores, "bundled_service", return_value=None),
                   patch.object(bundleimport.storetables, "tables_under", return_value=[]),
                   patch.object(bundleimport.storetables, "after_rollback", return_value=""),
                   patch.object(bundleimport, "_follow", side_effect=boot), patch.object(bundleimport, "_check"),
                   patch.object(bundleimport, "_stop_neo4j"), patch.object(bundleimport, "_compose", side_effect=compose)]
        else:
            own = [patch.object(graphmigrate, "_import", side_effect=boot), patch.object(graphmigrate, "_check"),
                   patch.object(graphmigrate, "_stop_source"), patch.object(graphmigrate, "_compose", side_effect=compose)]
        with contextlib.ExitStack() as stack:
            for p in common + own:
                stack.enter_context(p)
            settings.use_instance(settings.DEFAULT_INSTANCE)
            try:
                if verb == "import":
                    bundleimport._take("worlds", "image", "/data/staging", STAMP, {}, lambda: None)
                else:
                    graphmigrate.migrate(graphmigrate.Move("worlds", "sqlite", "neo4j"))
            except (SetupError, KeyboardInterrupt) as e:
                raised = e
            env = env_of(open(os.path.join(checkout, ".env")).read())
        users = os.path.join(data, "embabel", "assistant", "users")
        worlds.clear()
        worlds.update(users=sorted(os.listdir(users)) if os.path.isdir(users) else None,
                      aside=sorted(n for n in os.listdir(os.path.dirname(users)) if n not in ("users", "admin")))
        seen = probe(data)
        left = sorted(os.listdir(graph)) if os.path.isdir(graph) else []
        sqlite = os.path.join(graph, "graph.sqlite")
        held = open(sqlite).read() if os.path.exists(sqlite) else None
        return raised, left, seen, env, held


for verb in ("import", "migrate"):
    # Verified: the marker is gone and the copy is the install's graph.
    raised, left, seen, env, _ = on_volume(verb)
    check(raised is None and MARKER not in left and seen == "sqlite",
          f"{verb}: a verified copy was not read as the graph: {raised!r} {left} {seen!r}")
    # Failed, rolled back: the copy set aside and the marker with it; .env back on Neo4j.
    raised, left, seen, env, _ = on_volume(verb, fail="The import did not verify")
    check(isinstance(raised, SetupError) and "graph.sqlite" not in left and MARKER not in left
          and env.get("GRAPH_TYPE") == "NEO4J",
          f"{verb}: a clean rollback left {left}, .env on {env.get('GRAPH_TYPE')!r}")
    # The rollback cannot reach Docker: the copy stays, marked, and is no store; .env is back.
    raised, left, seen, env, _ = on_volume(verb, fail="The app stopped during the import", docker_dies=True)
    check("graph.sqlite" in left and MARKER in left and seen is False,
          f"{verb}: a half copy whose rollback could not reach Docker read as {seen!r}: {left}")
    check(env.get("GRAPH_TYPE") == "NEO4J", f"{verb}: Docker gone mid-rollback left .env on {env.get('GRAPH_TYPE')!r}")
    # Ctrl-C, then a second one during the rollback: the run stops, .env is still put back, the copy stays unverified.
    raised, left, seen, env, _ = on_volume(verb, fail=KeyboardInterrupt, interrupt_rollback=True)
    check(isinstance(raised, KeyboardInterrupt), f"{verb}: a second Ctrl-C did not stop the run: {raised!r}")
    check(env.get("GRAPH_TYPE") == "NEO4J", f"{verb}: a second Ctrl-C mid-rollback left .env on {env.get('GRAPH_TYPE')!r}")
    check("graph.sqlite" in left and seen is False,
          f"{verb}: a second Ctrl-C mid-rollback left a half copy that reads as {seen!r}: {left}")
    # A single Ctrl-C mid-copy rolls back as a failure does, then stops the run.
    raised, left, seen, env, _ = on_volume(verb, fail=KeyboardInterrupt)
    check(isinstance(raised, KeyboardInterrupt) and env.get("GRAPH_TYPE") == "NEO4J" and "graph.sqlite" not in left
          and MARKER not in left,
          f"{verb}: Ctrl-C mid-copy did not roll back: {raised!r} {left} .env on {env.get('GRAPH_TYPE')!r}")
    # The copy verified, but Docker went before the marker could be removed: not switched over, and still no store.
    raised, left, seen, env, _ = on_volume(verb, docker_dies=True)
    check(isinstance(raised, SetupError) and "could not be written" in str(raised),
          f"{verb}: a verified copy whose marker stayed was switched over: {raised!r}")
    check(MARKER in left and seen is False and env.get("GRAPH_TYPE") == "NEO4J",
          f"{verb}: a verified copy still marked unverified read as {seen!r}: {left}, .env on {env.get('GRAPH_TYPE')!r}")
    # The marker cannot be written: nothing is copied at all.
    raised, left, seen, env, _ = on_volume(verb, prepare_fails=True)
    check(isinstance(raised, SetupError) and "graph.sqlite" not in left and env.get("GRAPH_TYPE") == "NEO4J",
          f"{verb}: a copy ran with no marker written: {raised!r} {left}")

# #224: an Embabel appliance on SQLite in /data/graph. Its graph is set aside for the bundle, and a failed import puts
# it back — then sets the failed copy aside, and says it is back as it was, which is now true.
raised, left, seen, env, held = on_volume("import", fail="The import did not verify", env_text=SQLITE_ENV,
                                          original="original")
check(isinstance(raised, SetupError) and "back as it was" in str(raised), f"a failed import said: {raised!r}")
check(held == "original" and seen == "sqlite" and MARKER not in left,
      f"a failed import did not put back the SQLite graph it set aside: {held!r} {left}")
check(f"graph.sqlite.failed-import-{STAMP}" in left, f"a failed import's copy was not set aside: {left}")
# ...and the same when Ctrl-C stops the import.
raised, left, seen, env, held = on_volume("import", fail=KeyboardInterrupt, env_text=SQLITE_ENV, original="original")
check(isinstance(raised, KeyboardInterrupt) and held == "original" and seen == "sqlite",
      f"Ctrl-C mid-import did not put back the SQLite graph it set aside: {raised!r} {held!r} {left}")
# ...and when the rollback cannot reach Docker: the original is still set aside, and the half copy is no store.
raised, left, seen, env, held = on_volume("import", fail="The app stopped", docker_dies=True, env_text=SQLITE_ENV,
                                          original="original")
check(held == "half" and f"graph.sqlite.before-import-{STAMP}" in left and seen is False,
      f"a cut-short import rollback left {left} reading as {seen!r}")
check(env.get("GRAPH_TYPE") == "EMBABEL", f"a cut-short import rollback left .env on {env.get('GRAPH_TYPE')!r}")
check(isinstance(raised, SetupError) and "back as it was" not in str(raised) and f"before-import-{STAMP}" in str(raised),
      f"a cut-short import rollback said: {raised!r}")

# A failed migration puts back what it set aside in /data/graph too: a journal or SQLite file that was there (the
# graph a snapshot appliance runs on is its memory.journal, set aside as the target is readied).
raised, left, seen, env, held = on_volume("migrate", fail="The import did not verify", original="original")
check(isinstance(raised, SetupError) and held == "original" and MARKER not in left
      and not any(".before-migrate-" in n for n in left),
      f"a failed migration did not put back the SQLite file it set aside: {held!r} {left}")

# The worlds go back with the graph: the bundle's set aside as failed-import, this appliance's in place again.
raised, left, seen, env, held = on_volume("import", fail="The import did not verify", env_text=SQLITE_ENV,
                                          original="original")
check(worlds["users"] == ["original"] and f"users.failed-import-{STAMP}" in worlds["aside"]
      and f"users.before-import-{STAMP}" not in worlds["aside"],
      f"a failed import did not put this appliance's worlds back: {worlds}")
# A verified import keeps the bundle's worlds, this appliance's set aside.
on_volume("import", env_text=SQLITE_ENV, original="original")
check(worlds["users"] == ["bundle"] and f"users.before-import-{STAMP}" in worlds["aside"],
      f"a verified import did not keep the bundle's worlds: {worlds}")
# Docker gone for a moment as the store is readied, back for the rollback: nothing had been set aside, so nothing is
# set aside as the failed copy either — not the graph, not the worlds, still in place.
raised, left, seen, env, held = on_volume("import", blip=True, env_text=SQLITE_ENV, original="original")
check(isinstance(raised, SetupError) and "back as it was" in str(raised), f"an import that never began said: {raised!r}")
check(held == "original" and seen == "sqlite" and not any("failed-import" in n for n in left),
      f"an import that never began set this appliance's graph aside: {held!r} {left} read as {seen!r}")
check(worlds["users"] == ["original"] and not worlds["aside"],
      f"an import that never began set this appliance's worlds aside: {worlds}")
# Docker gone for good: the message does not say the graph was set aside when it may not have been.
raised, left, seen, env, held = on_volume("import", prepare_fails=True, env_text=SQLITE_ENV, original="original")
check(held == "original" and isinstance(raised, SetupError) and "may not be" in str(raised),
      f"an import whose rollback could not reach Docker said: {raised!r}, graph.sqlite {held!r}")
# Into a server's store (Postgres): no SQLite file is set aside, marked or put back, and the worlds still are.
raised, left, seen, env, held = on_volume("import", fail="The import did not verify", env_text=POSTGRES_ENV,
                                          original="other")
check(isinstance(raised, SetupError) and "back as it was" in str(raised), f"a failed Postgres import said: {raised!r}")
check(left == ["graph.sqlite"] and held == "other" and env.get("VC_EMBABEL_STORE") == "postgres"
      and not env.get("GRAPH_EMBABEL_POSTGRES_PREFIX"),
      f"a failed Postgres import touched SQLite or kept its settings: {left} {env}")
check(worlds["users"] == ["original"], f"a failed Postgres import did not put the worlds back: {worlds}")
raised, left, seen, env, held = on_volume("import", env_text=POSTGRES_ENV, original="other")
check(raised is None and left == ["graph.sqlite"] and env.get("GRAPH_EMBABEL_POSTGRES_PREFIX", "").endswith(STAMP.replace("-", "_")),
      f"a verified Postgres import: {raised!r} {left} {env}")

# ── a run on top of one whose rollback was cut short ──
# The half copy is still marked. A second run used to set it aside as this appliance's graph and, failing too, put it
# back and take the mark off, so the half copy then read as the store. Both verbs refuse before anything stops or
# moves, and the refusal's own recovery command puts the volume right.
def tree(root):
    return sorted(os.path.relpath(os.path.join(d, n), root) for d, dirs, files in os.walk(root) for n in dirs + files)


def again(verb, data, env_text, docker_up=True, instance=None):
    """[verb] run again on [data], after a first run's rollback was cut short; [docker_up] False, Docker not answering
    the look at the volume; [instance], a named one. Returns (what it raised, what it asked
    Docker or compose to do, whether the volume changed)."""
    asked = []
    record = lambda *argv, **_k: asked.append(argv) or subprocess.CompletedProcess(argv, 0, "", "")  # noqa: E731
    before = tree(data)
    with tempfile.TemporaryDirectory() as checkout, contextlib.ExitStack() as stack:
        with open(os.path.join(checkout, ".env"), "w") as f:
            f.write(env_text)
        for p in (patch.object(settings, "APPLIANCE_DIR", checkout),
                  patch.dict(os.environ, {k: v for k, v in os.environ.items() if k != "GRAPH_TYPE"}, clear=True),
                  patch.object(graphmigrate, "_in_data_volume",
                               side_effect=lambda script, **_k: run_in(data)(["sh", "-c", script]) if docker_up else None),
                  patch.object(graphmigrate, "_compose", side_effect=record), patch.object(graphmigrate, "_docker", side_effect=record),
                  patch.object(bundleimport, "_compose", side_effect=record), patch.object(bundleimport, "_helper", side_effect=record),
                  patch.object(bundleimport, "_unpack", side_effect=record), patch.object(bundleimport, "_bundle_tool", side_effect=record),
                  patch.object(graphmigrate, "service_container", side_effect=record),
                  patch.object(bundleimport, "read_manifest", return_value={"format": bundleimport.FORMAT}),
                  patch.object(bundleimport, "mode_image", return_value="image"), contextlib.redirect_stdout(io.StringIO())):
            stack.enter_context(p)
        settings.use_instance(instance or settings.DEFAULT_INSTANCE)
        try:
            if verb == "import":
                bundleimport.import_bundle("bundle.tar.zst", "worlds")
            else:
                graphmigrate.plan("worlds", "embabel", None, None)
            raised = None
        except Exception as e:  # past the refusal, the patches above are no Docker to run on
            raised = e
        finally:
            settings.use_instance(settings.DEFAULT_INSTANCE)
    return raised, asked, tree(data) != before


def recover(data, refusal):
    """The data-volume command the refusal gives, run against [data]."""
    script = re.search(r'sh -c "([^"]*)"', str(refusal))
    if script:
        run_in(data)(["sh", "-c", script.group(1)])
    return script is not None


for verb, env_text, original in (("import", SQLITE_ENV, "original"), ("migrate", NEO4J_ENV, None)):
    mark = "before-import" if verb == "import" else "before-migrate"
    with tempfile.TemporaryDirectory() as data:
        on_volume(verb, fail="The app stopped", docker_dies=True, env_text=env_text, original=original, volume=data)
        raised, asked, moved = again(verb, data, env_text)
        check(isinstance(raised, SetupError) and "Nothing was changed" in str(raised) and MARKER in str(raised),
              f"{verb} on top of a cut-short one was not refused: {raised!r}")
        check(not asked and not moved, f"{verb} refused on top of a cut-short one still did {asked}, volume changed: {moved}")
        if original:
            check(f"graph.sqlite.{mark}-{STAMP}" in str(raised),
                  f"{verb}'s refusal did not name what the earlier run set aside: {raised!r}")
        check(recover(data, raised), f"{verb}'s refusal gave no command to recover: {raised!r}")
        graph = os.listdir(os.path.join(data, "graph"))
        sqlite = os.path.join(data, "graph", "graph.sqlite")
        held = open(sqlite).read() if os.path.exists(sqlite) else None
        check(MARKER not in graph and held == original and probe(data) == ("sqlite" if original else False)
              and any(n.startswith(f"graph.sqlite.failed-{verb}-") for n in graph),
              f"{verb}'s recovery left {sorted(graph)}, graph.sqlite {held!r}")
        if verb == "import":
            users = os.path.join(data, "embabel", "assistant", "users")
            themes = os.path.join(data, "embabel", "assistant", "admin", "themes")
            check(os.listdir(users) == ["original"] and os.listdir(themes) == ["original"],
                  f"the import's recovery did not put the worlds and shared setup back: {os.listdir(users)} {os.listdir(themes)}")
        # Run twice, the recovery changes nothing more: the graph it put back is not set aside again, nor the half
        # copy it set aside written over.
        recover(data, raised)
        held = open(sqlite).read() if os.path.exists(sqlite) else None
        aside = [n for n in os.listdir(os.path.join(data, "graph")) if n.startswith(f"graph.sqlite.failed-{verb}-")]
        check(held == original and len(aside) == 1 and open(os.path.join(data, "graph", aside[0])).read() == "half",
              f"{verb}'s recovery run twice left graph.sqlite {held!r}, {sorted(os.listdir(os.path.join(data, 'graph')))}")
        if verb == "import":
            check(os.listdir(users) == ["original"], f"the import's recovery run twice moved the worlds: {os.listdir(users)}")
        raised, asked, moved = again(verb, data, env_text)
        check(not (isinstance(raised, SetupError) and MARKER in str(raised)),
              f"{verb} was still refused after the recovery: {raised!r}")


def marked(data, files):
    os.makedirs(os.path.join(data, "graph"))
    for name, held in files:
        with open(os.path.join(data, "graph", name), "w") as f:
            f.write(held)


# A marker that names no run (emptied, garbled, edited by hand): runs after the unfinished one are refused, so the
# newest graph set aside is the one it moved; an older one is what an earlier, verified import left behind.
for content in ("", "garbled\ngraph.sqlite.before-migrate-20991231-000000\n"):
    with tempfile.TemporaryDirectory() as data:
        marked(data, (("graph.sqlite", "half"), (MARKER, content), ("graph.sqlite.before-import-20261201-000000", "months old"),
                      ("graph.sqlite.before-import-20261210-000000", "original")))
        raised, asked, moved = again("migrate", data, SQLITE_ENV)
        check(isinstance(raised, SetupError) and "before-import-20261210-000000" in str(raised) and not asked and not moved,
              f"a refusal on the marker {content!r} did not name the newest set-aside graph: {raised!r}")
        recover(data, raised)
        with open(os.path.join(data, "graph", "graph.sqlite")) as f:
            held = f.read()
        check(held == "original" and MARKER not in os.listdir(os.path.join(data, "graph")),
              f"the recovery from the marker {content!r} put back {held!r}")

# Docker not answering the look for a marker: refused, not taken for a volume with none.
with tempfile.TemporaryDirectory() as data:
    marked(data, (("graph.sqlite", "half"), (MARKER, f"before-import-{STAMP}"), (f"graph.sqlite.before-import-{STAMP}", "original")))
    for verb in ("import", "migrate"):
        raised, asked, moved = again(verb, data, SQLITE_ENV, docker_up=False)
        check(isinstance(raised, SetupError) and "Nothing was changed" in str(raised) and not asked and not moved,
              f"{verb} went on when Docker did not answer the look for a marker: {raised!r}, did {asked}")

# The printed recovery: for a named instance, on its own volume; and one command line that bash, zsh, PowerShell and
# cmd all hand to docker whole — double quotes outside, none inside, nothing any of them expands.
with tempfile.TemporaryDirectory() as data:
    marked(data, (("graph.sqlite", "half"), (MARKER, f"before-import-{STAMP}"), (f"graph.sqlite.before-import-{STAMP}", "original")))
    raised, _asked, _moved = again("import", data, SQLITE_ENV, instance="work")
    line = next((ln.strip() for ln in str(raised).splitlines() if ln.strip().startswith("docker run")), "")
    check("-v embabel-work_embabel_assistant_data:/data " in line and "--instance work down" in str(raised),
          f"a named instance's refusal printed: {raised!r}")
    script = re.fullmatch(r'docker run --rm -v \S+ \S+ sh -c "([^"]*)"', line)
    check(script is not None and not re.search(r"['$`\\%]", script.group(1)),
          f"the printed recovery does not survive every shell: {line!r}")

# The import's rollback cannot move the worlds back: the half copy stays marked, so the next run is refused and
# says how to put the worlds back, rather than taking the bundle's worlds for this appliance's.
raised, left, seen, env, held = on_volume("import", fail="The import did not verify", env_text=SQLITE_ENV,
                                          original="original", worlds_fail=True)
check(MARKER in left and seen is False and "back as it was" not in str(raised),
      f"an import rollback that could not move the worlds back took the mark off: {left}, {raised!r}")

# ── the probe: a marked directory, and what this CLI set aside, are not stores ──
with tempfile.TemporaryDirectory() as data:
    seen = probe(data, ["graph.sqlite", MARKER])
    check(seen is False, f"a SQLite copy marked unverified read as {seen!r}")
with tempfile.TemporaryDirectory() as data:
    seen = probe(data, ["memory.journal", MARKER])
    check(seen is False, f"a journal marked unverified read as {seen!r}")
for mark in ("before-import", "failed-import", "before-migrate", "failed-migrate"):
    with tempfile.TemporaryDirectory() as data:
        seen = probe(data, [f"memory.journal.{mark}-{STAMP}", f"graph.sqlite.{mark}-{STAMP}"])
        check(seen is False, f"files set aside as {mark} read as a store: {seen!r}")
# ...while a real store beside them still is one.
with tempfile.TemporaryDirectory() as data:
    seen = probe(data, ["memory.journal", f"memory.journal.failed-import-{STAMP}"])
    check(seen == "snapshot", f"a journal beside a set-aside one read as {seen!r}")
with tempfile.TemporaryDirectory() as data:
    seen = probe(data, ["graph.sqlite", f"memory.journal.before-migrate-{STAMP}"])
    check(seen == "sqlite", f"a SQLite store beside a set-aside journal read as {seen!r}")

if failures:
    for f in failures:
        print(f"  FAIL {f}")
    sys.exit(1)
print("  ok: a failed import or migration puts back what it set aside, and a half copy is never a store")
