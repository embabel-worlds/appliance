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

Docker can stop after any single move, or answer a call that did its work with nothing, or Ctrl-C land as it
returns; the check walks every such point for three kinds of appliance, then the recovery the next run prints,
itself cut short after each of its moves and run again.

What is real here: the shell scripts that set aside, mark and put back, run by `sh` against a scratch tree that
stands in for the data volume, and the probe that reads it. What is patched: Docker, compose, and the import boot
itself, which check-store-rollback.py and the server's tests cover.

    python3 scripts/check-graph-rollback.py
"""
import contextlib
import io
import os
import itertools
import re
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from embabel_setup import bundleimport, dockerlib, graphdecide, graphmigrate, graphview, ownfiles, settings  # noqa: E402
from embabel_setup.core import SetupError  # noqa: E402

failures = []
# The marker's name, from the registry of the CLI's own file names.
MARKER = ownfiles.UNVERIFIED_COPY
STAMP = "20261215-000000"
NEO4J_ENV = "EMBABEL_PORT_BASE=11042\nGRAPH_TYPE=NEO4J\n"
SQLITE_ENV = "EMBABEL_PORT_BASE=11042\nGRAPH_TYPE=EMBABEL\nVC_EMBABEL_STORE=sqlite\n"
POSTGRES_ENV = "EMBABEL_PORT_BASE=11042\nGRAPH_TYPE=EMBABEL\nVC_EMBABEL_STORE=postgres\n"
# What an import's worlds swap left in /data/embabel/assistant/users, filled by on_volume: "original" is this
# appliance's, "bundle" the bundle's.
worlds = {}
# What the run printed (an interrupted run says how it ended there, not in what it raises).
said = []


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
    """What the store probe (graphview) reads in /data/graph under [root], after [files] are created there: the
    store's kind when it is a graph the engine decision would take, False when there is none or it is not one (a
    copy marked unverified), None when the probe could not look."""
    for name in files or ():
        os.makedirs(os.path.join(root, "graph"), exist_ok=True)
        open(os.path.join(root, "graph", name), "w").close()
    with patch.object(dockerlib, "_docker", side_effect=lambda *argv, **_k: run_in(root)(argv)):
        seen = graphview._read_data_volume()
    if seen is graphdecide.UNKNOWN:
        return None
    store = seen[1]
    return store.kind if store is not None and store.verified else False


def on_volume(verb, *, fail=None, docker_dies=False, interrupt_rollback=False, prepare_fails=False, blip=False,
              env_text=NEO4J_ENV, original=None, volume=None, worlds_fail=False, interrupt_verified=False,
              lose_verified=False, server_fails=False):
    """One `embabel import` or `graph migrate --to embabel` (from Neo4j) against a scratch data volume. [original] is a
    graph.sqlite already in /data/graph; [blip], Docker gone only for the first look at the volume; [volume], a scratch
    data volume to leave behind for a second run; [worlds_fail], the import rollback's moves failing;
    [interrupt_verified], Ctrl-C as the marker comes off a verified copy, after the volume did it; [lose_verified], Docker's
    answer to that lost; [server_fails], a server's store not answering before the worlds are swapped. Returns (what was raised, the files left in /data/graph, what the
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
            if worlds_fail and "failed-import" in script:
                return subprocess.CompletedProcess([], 1, "", "mv: can't rename")
            if not docker["up"]:
                docker["up"] = blip
                return None
            done = run_in(data)(["sh", "-c", script])
            if interrupt_verified and re.search(rf"rm -f \S*{MARKER}", script):
                raise KeyboardInterrupt
            if lose_verified and re.search(rf"rm -f \S*{MARKER}", script):
                return None
            return done

        def helper(_image, script, **_kwargs):
            if not docker["up"]:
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
                  contextlib.redirect_stdout(out := io.StringIO())]
        if verb == "import":
            own = [patch.object(bundleimport, "_helper", side_effect=helper),
                   patch.object(bundleimport.stores, "bundled_service", return_value=None),
                   patch.object(bundleimport.storetables, "tables_under", return_value=[],
                                side_effect=SetupError("Postgres did not answer") if server_fails else None),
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
        said[:] = [out.getvalue()]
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

# ...and when Ctrl-C lands as the marker comes off a copy that verified: the volume took the mark off, so the rollback
# marks it again and runs the same recovery: _mark_copy set aside all that was in place, so what is aside under the
# run's suffix is this appliance's. Its graph and worlds are back, and the bundle aside.
raised, left, seen, env, held = on_volume("import", env_text=SQLITE_ENV, original="original", interrupt_verified=True)
check(isinstance(raised, KeyboardInterrupt) and "back as it was" in said[0],
      f"an import interrupted as its verified copy was unmarked said: {said[0]!r}")
check(held == "original" and MARKER not in left and f"graph.sqlite.failed-import-{STAMP}" in left
      and worlds["users"] == ["original"], f"an import interrupted as its copy was unmarked lost its graph: {left} {worlds}")
# ...and when Docker's answer to that is lost: the same.
raised, left, seen, env, held = on_volume("import", env_text=SQLITE_ENV, original="original", lose_verified=True)
check(isinstance(raised, SetupError) and "back as it was" in str(raised) and held == "original" and MARKER not in left,
      f"an import whose unmarking went unanswered said: {raised!r} {left}")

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
# A server's store that does not answer before the worlds are swapped: the worlds in place are this appliance's own,
# and stay so — none set aside as the failed copy.
raised, left, seen, env, held = on_volume("import", env_text=POSTGRES_ENV, original="other", server_fails=True)
check(isinstance(raised, SetupError) and "back as it was" in str(raised) and worlds["users"] == ["original"]
      and not worlds["aside"], f"a Postgres import that never swapped moved the worlds: {raised!r} {worlds}")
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
                  # Past the refusal: plan's look at the install (graphview) asks Docker, here one that does not answer, and an
                  # import gets as far as its boot, which stops there; neither is this machine's Docker.
                  patch.object(dockerlib, "_docker", return_value=None),
                  patch.object(bundleimport, "_follow", side_effect=SetupError("past the refusal")),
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

# The refusal names only what its command puts back: not a report the run set aside with the graph.
with tempfile.TemporaryDirectory() as data:
    marked(data, (("graph.sqlite", "half"), (MARKER, f"before-import-{STAMP}\ngraph.sqlite"),
                  (f"graph.sqlite.before-import-{STAMP}", "original"), (f"store-import.json.before-import-{STAMP}", "{}")))
    raised, asked, moved = again("migrate", data, SQLITE_ENV)
    check(f"graph.sqlite.before-import-{STAMP}" in str(raised) and "store-import.json" not in str(raised),
          f"a refusal named what its command does not put back: {raised!r}")
# A run that set no graph aside: the refusal says the graph is where .env says, and names nothing to put back.
with tempfile.TemporaryDirectory() as data:
    marked(data, (("graph.sqlite", "half"), (MARKER, f"before-migrate-{STAMP}")))
    raised, asked, moved = again("migrate", data, NEO4J_ENV)
    check(isinstance(raised, SetupError) and "set no graph aside" in str(raised) and "What it set aside" not in str(raised),
          f"a refusal after a run that set nothing aside said: {raised!r}")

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

# ── every point a run can stop at ──
# Docker can go away after any single move: inside one of the scripts above as well as between them. Every move, the
# marker's write and the import boot draw from one budget here; when it runs out Docker is gone, for the rest of the
# run or, as a blip, for that one call. Then, with Docker back, the verb run again must be refused and change nothing
# unless the volume is already as it was (or as a verified run left it); and the printed recovery, cut short after
# each of its own moves and then run again as printed or as a new refusal prints it, must end with this appliance's
# files in place, nothing of them deleted, and the marker gone. The appliances: one on SQLite with worlds, one with
# neither (a fresh install), and a snapshot one moving its journal; both outcomes, both kinds of stop.
# A stop can also come just after a call did its work: then every call runs whole and one's reply is lost — no
# answer, Docker gone or back — or Ctrl-C lands as it returns. The two bugs this walk once missed were there: a
# verified copy unmarked by the volume, and the rollback not told. A run that rolled back owes this appliance's files
# back, unless what it said admits they may not be (Docker went before the recovery ran).
BUDGET = os.path.join(tempfile.mkdtemp(), "budget")
PRELUDE = (f'_step() {{ r=$(cat {BUDGET}); [ "$r" -gt 0 ] || exit 99; printf %s $((r-1)) > {BUDGET}; }}; '
           'mv() { _step; command mv "$@"; }; rm() { _step; command rm "$@"; }; ')
PLENTY = 10 ** 6


def budget(n=None):
    if n is not None:
        with open(BUDGET, "w") as f:
            f.write(str(n))
    with open(BUDGET) as f:
        return int(f.read())


def lost(docker):
    """After a call did its work: whether its reply is lost, the [docker]["lose"]th call's (Ctrl-C raises)."""
    if docker.get("lose") is None:
        return False
    docker["calls"] += 1
    if docker["calls"] - 1 != docker["lose"]:
        return False
    docker["stopped"] = True
    if docker["ctrlc"]:
        raise KeyboardInterrupt
    docker["up"] = docker["blip"]
    return True


def stepped(root, docker):
    """run_in, each move drawn from the budget; [docker] {"up", "blip", "stopped"}, and "lose", "calls", "ctrlc"
    for a lost reply."""
    def run(script, **_k):
        if not docker["up"]:
            return None
        done = run_in(root)(["sh", "-c", PRELUDE + script])
        if done.returncode == 99:
            docker.update(up=docker["blip"], stopped=True)
            budget(PLENTY if docker["blip"] else 0)
            return None
        return None if lost(docker) else done
    return run


def place(root):
    """What sits where a run swaps things: each SQLite file's content and each world's, and whether the marker is."""
    found = {"marker": os.path.exists(os.path.join(root, "graph", MARKER))}
    for name in graphmigrate.SQLITE_FILES:
        path = os.path.join(root, "graph", name)
        found[name] = open(path).read() if os.path.exists(path) else None
    for name in bundleimport.WORLD_DIRS:
        path = os.path.join(root, "embabel", "assistant", name)
        found[name] = open(path).read() if os.path.isfile(path) else open(os.path.join(path, "f")).read() if os.path.isdir(path) else None
    return found


def contents(root):
    return [open(os.path.join(d, f)).read() for d, _dirs, files in os.walk(root) for f in files]


def stopping(verb, root, docker, env_text, verify) -> str:
    """One run of [verb] on [root] whose import boot verifies or not, Docker as [docker] and the budget allow; what it
    printed and raised."""
    def helper(_image, script, **_k):
        done = stepped(root, docker)(script)
        return (subprocess.CompletedProcess([], 125, b"", b"") if done is None else
                subprocess.CompletedProcess([], done.returncode, done.stdout.encode(), done.stderr.encode()))

    def unpack(_image, _path, staging):
        for name in BUNDLE_WORLDS:
            os.makedirs(os.path.join(root, staging.removeprefix("/data/"), "data", name))
            with open(os.path.join(root, staging.removeprefix("/data/"), "data", name, "f"), "w") as f:
                f.write(f"bundle:{name}")

    def compose(_mode, *argv, **_k):
        if argv[:1] == ("up",) and "--force-recreate" in argv and docker["up"]:
            if budget() <= 0:   # the boot is a step too
                docker.update(up=docker["blip"], stopped=True)
                budget(PLENTY if docker["blip"] else 0)
                return subprocess.CompletedProcess(argv, 1, "", "")
            else:
                budget(budget() - 1)
                for name in ("graph.sqlite", "graph.sqlite-wal"):
                    with open(os.path.join(root, "graph", name), "w") as f:
                        f.write(f"half:{name}")
        if docker["up"] and lost(docker):
            return subprocess.CompletedProcess(argv, 1, "", "")
        return subprocess.CompletedProcess(argv, 0 if docker["up"] else 1, "", "")

    def follow(_move):
        if not docker["up"]:
            raise SetupError("The app stopped during the import")
        if not verify:
            raise SetupError("The import did not verify")
        return {"status": "verified"}

    with tempfile.TemporaryDirectory() as checkout, contextlib.ExitStack() as stack:
        with open(os.path.join(checkout, ".env"), "w") as f:
            f.write(env_text)
        for p in (patch.object(settings, "APPLIANCE_DIR", checkout),
                  patch.dict(os.environ, {k: v for k, v in os.environ.items() if k != "GRAPH_TYPE"}, clear=True),
                  patch.object(graphmigrate, "_in_data_volume", side_effect=stepped(root, docker)),
                  patch.object(graphmigrate.stores, "configure", return_value=False),
                  patch.object(graphmigrate, "_compose", side_effect=compose), patch.object(bundleimport, "_compose", side_effect=compose),
                  patch.object(graphmigrate, "_follow", side_effect=follow), patch.object(bundleimport, "_follow", side_effect=follow),
                  patch.object(graphmigrate, "_check"), patch.object(bundleimport, "_check"),
                  patch.object(graphmigrate, "_stop_source"), patch.object(bundleimport, "_stop_neo4j"),
                  patch.object(bundleimport, "_helper", side_effect=helper), patch.object(bundleimport, "_unpack", side_effect=unpack),
                  patch.object(bundleimport, "_bundle_tool", return_value=subprocess.CompletedProcess([], 0, b"", b"")),
                  patch.object(bundleimport, "read_manifest", return_value={"format": bundleimport.FORMAT}),
                  patch.object(bundleimport, "mode_image", return_value="image"),
                  patch.object(bundleimport, "_embedding_note", return_value=""),
                  patch.object(bundleimport, "_our_embedding_model", return_value=""),
                  patch.object(bundleimport.stores, "bundled_service", return_value=None),
                  contextlib.redirect_stdout(out := io.StringIO())):
            stack.enter_context(p)
        settings.use_instance(settings.DEFAULT_INSTANCE)
        try:
            if verb == "import":
                bundleimport.import_bundle("bundle.tar.zst", "worlds")
            else:
                graphmigrate.refuse_unfinished_copy()
                graphmigrate.migrate(graphmigrate.Move("worlds", "sqlite", "neo4j"))
        except (SetupError, KeyboardInterrupt) as e:
            return out.getvalue() + str(e)
        return out.getvalue()


def printed(root):
    """The recovery a refused run prints for [root]; None when it is not refused."""
    budget(PLENTY)
    with patch.object(graphmigrate, "_in_data_volume", side_effect=stepped(root, {"up": True, "blip": False})):
        try:
            graphmigrate.refuse_unfinished_copy()
        except SetupError as e:
            return re.search(r'sh -c "([^"]*)"', str(e)).group(1)


def recovering(root, script, steps=PLENTY):
    budget(steps)
    stepped(root, {"up": True, "blip": False})(script)


BUNDLE_WORLDS = ("users", "chat-attachments", "admin/themes")
SHAPES = (("import", ("graph.sqlite", "graph.sqlite-wal"), ("users", "admin/realm-admissions-v1.json", "admin/themes"), SQLITE_ENV),
          ("import", (), (), NEO4J_ENV), ("migrate", ("memory.journal",), (), NEO4J_ENV))
stops = paths = 0
wrong = {}
# How a run stops: Docker gone at the kth move, or for that one call; the kth call's reply lost, Docker gone, back,
# or Ctrl-C.
STOPS = (("move", False), ("move", True), ("reply", False), ("reply", True), ("ctrlc", True))
for (verb, store, own, env_text), verify, (how, blip) in itertools.product(SHAPES, (False, True), STOPS):
    for k in itertools.count():
        with tempfile.TemporaryDirectory() as data:
            os.makedirs(os.path.join(data, "graph"))
            os.makedirs(os.path.join(data, "embabel", "assistant", "admin"))
            for name in store:
                with open(os.path.join(data, "graph", name), "w") as f:
                    f.write(f"original:{name}")
            for name in own:
                path = os.path.join(data, "embabel", "assistant", name)
                if not name.endswith(".json"):
                    os.makedirs(path)
                    path = os.path.join(path, "f")
                with open(path, "w") as f:
                    f.write(f"original:{name}")
            original, kept = place(data), contents(data)
            docker = {"up": True, "blip": blip, "stopped": False, "lose": None if how == "move" else k, "calls": 0,
                      "ctrlc": how == "ctrlc"}
            budget(k if how == "move" else PLENTY)
            said = stopping(verb, data, docker, env_text, verify)
            stops += 1
            case = f"{verb} of {store or 'no graph'} and {own or 'no worlds'}, {'verified' if verify else 'failed'}, " \
                   f"{'Ctrl-C' if how == 'ctrlc' else 'Docker ' + ('blipping' if blip else 'gone')} after {k} " \
                   f"{'steps' if how == 'move' else 'calls, the last unanswered'}"
            took = verify and ("Rolling back" not in said or "may not be" in said or "did not confirm" in said)
            verified = {**original, "marker": False, **{n: None for n in graphmigrate.SQLITE_FILES},
                        "graph.sqlite": "half:graph.sqlite", "graph.sqlite-wal": "half:graph.sqlite-wal",
                        **({n: f"bundle:{n}" if n in BUNDLE_WORLDS else None for n in bundleimport.WORLD_DIRS}
                           if verb == "import" else {})}
            line = printed(data)
            if line is None:
                if place(data) not in (original, verified if took else original):
                    wrong.setdefault((verb, store, own, how, blip, "not refused"), f"{case}: not refused, and not as it was: {place(data)}")
            else:
                left = tempfile.mkdtemp()
                shutil.copytree(data, left, dirs_exist_ok=True)
                budget(PLENTY)
                recovering(data, line)
                for j, then in itertools.product(range(PLENTY - budget() + 1), ("as printed", "as a new refusal prints it")):
                    paths += 1
                    shutil.rmtree(data)
                    shutil.copytree(left, data)
                    recovering(data, line, j)
                    recovering(data, line if then == "as printed" else printed(data) or "true")
                    recovering(data, line)
                    if place(data) != original or printed(data) is not None:
                        wrong.setdefault((verb, store, own, how, blip, "recovery", then), f"{case}, recovery cut after {j} moves, then run {then}: "
                                                                   f"{place(data)}, not {original}")
                shutil.rmtree(left)
            if any(c not in contents(data) for c in kept):
                wrong.setdefault((verb, store, own, how, blip, "deleted"), f"{case}: deleted {[c for c in kept if c not in contents(data)]}")
            if "back as it was" in said and place(data) != original:
                wrong.setdefault((verb, store, own, how, blip, "said back"), f"{case}: said back as it was, but {place(data)}")
            if not docker["stopped"]:
                break
for message in wrong.values():
    check(False, message)
check(stops > 300 and paths > 500, f"the stop points were not walked: {stops} stops, {paths} recovery paths")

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
