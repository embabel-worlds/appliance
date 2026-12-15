#!/usr/bin/env python3
"""An undeclared Neo4j install moves to the Embabel engine once, verified, and stays there.

WHY THIS EXISTS. A server from embabel/worlds#5065 on moves an install that declares no GRAPH_TYPE off
Neo4j as it starts, and records that in the data volume's admin/graph.env; the moved graph is in the
server's own store directory, /data/.embabel/graph, not the CLI's /data/graph. The CLI pins what an
install runs on, so it has to read that record, or it pins NEO4J over a moved install and everything
written since the move is stranded. And it has to point the store pins at the directory the graph is
in, or the next start opens an empty one. For an undeclared install still on Neo4j, the CLI runs the
same verified move itself (`graph migrate --to embabel`) at the start that boots a server able to do
it, and writes GRAPH_TYPE=EMBABEL only when the copy verified. A server image from before the move —
0.4.3, or any release pinned below 0.4.5 — keeps exactly today's answer: GRAPH_TYPE=NEO4J.

What is real here: the shell probe that reads the data volume, run by `sh` against a scratch tree that
stands in for /data. What is patched: Docker itself, compose, and the move's own boot, which
check-store-rollback.py and the server's tests cover.

    python3 scripts/check-graph-move.py
"""
import argparse
import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import types
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from embabel_setup import dockerlib, graphdecide, graphmigrate, graphstores, graphview, ownfiles, pins, settings, versions  # noqa: E402
from embabel_setup.core import SetupError  # noqa: E402

failures = []
NEO4J_VOLUME = "embabel_appliance_neo4j_data"
DATA_VOLUME = "embabel_assistant_data"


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


class Volume:
    """A scratch tree standing in for the data volume, which the real probe script reads with `sh`."""

    def __init__(self, root, cli=None, server=None, graph_env=None, report=None):
        self.root = root
        for directory, files in (("graph", cli), (".embabel/graph", server)):
            for name, mtime in (files or {}).items():
                path = os.path.join(root, directory, name)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                open(path, "w").close()
                os.utime(path, (mtime, mtime))
        if graph_env is not None:
            path = os.path.join(root, "embabel/assistant/admin/graph.env")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(graph_env)
        if report is not None:
            path = os.path.join(root, ".embabel/graph/graph-move.json")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(report)

    def run(self, argv):
        """`docker run … -v <volume>:/data:ro <helper> sh -c <script>`, run here with /data moved to the tree."""
        script = argv[-1].replace("/data", self.root)
        run = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
        return subprocess.CompletedProcess(argv, run.returncode, run.stdout.replace(self.root, "/data"), run.stderr)


@contextlib.contextmanager
def install(env_text, *, volumes=(DATA_VOLUME, NEO4J_VOLUME), environ=None, server_moves=True,
            store_server="sqlite", probe_fails=False, docker_down=False, volumes_unanswered=(), **tree):
    """One install: its .env, its volumes and what is in them. Yields (checkout, calls) with every patch in place."""
    calls = {"migrate": [], "compose": [], "plan_engine": [], "health": []}
    with tempfile.TemporaryDirectory() as checkout, tempfile.TemporaryDirectory() as data:
        volume = Volume(data, **tree)

        def docker(*argv, **_kwargs):
            if argv[:1] == ("run",) and "sh" in argv:
                if probe_fails:
                    return None
                return volume.run(argv)
            if argv[:1] == ("info",):
                return subprocess.CompletedProcess(argv, 1 if docker_down else 0, "", "")
            if argv[:2] == ("volume", "inspect"):
                # As Docker answers: there, "no such volume", or nothing at all (down, or a timeout).
                key = argv[2].rpartition(settings.compose_project() + "_")[2]
                if docker_down or key in volumes_unanswered:
                    return None
                if key in volumes:
                    return subprocess.CompletedProcess(argv, 0, "[{}]", "")
                return subprocess.CompletedProcess(argv, 1, "[]", f"Error response from daemon: get {argv[2]}: no such volume")
            return None

        def health(*argv, **_kwargs):
            calls["health"].append(settings.graph_engine())
            return subprocess.CompletedProcess(argv, 0, "healthy\n", "")

        def compose(mode, *argv, **_kwargs):
            calls["compose"].append((argv, settings.graph_engine()))
            return subprocess.CompletedProcess(argv, 0, "", "")

        if env_text is not None:
            with open(os.path.join(checkout, ".env"), "w") as f:
                f.write(env_text)
        clean = {k: v for k, v in os.environ.items()
                 if k not in {p.key for p in pins.PINS} | {"EMBABEL_RELEASE", "EMBABEL_VERSION", graphview.RUN_ENGINE_MARK}}
        with patch.object(settings, "APPLIANCE_DIR", checkout), \
                patch.dict(os.environ, {**clean, **(environ or {})}, clear=True), \
                patch.object(dockerlib, "_docker", side_effect=docker), \
                patch.object(graphmigrate, "_docker", side_effect=docker), \
                patch.object(dockerlib, "_compose", side_effect=compose), \
                patch.object(dockerlib, "service_container", return_value=None), \
                patch.object(versions, "composed_image", return_value="ghcr.io/x/worlds:latest"), \
                patch.object(graphview, "_store_the_server_has", return_value=store_server), \
                patch.object(graphview, "_server_moves_graphs", return_value=server_moves), \
                patch.object(graphstores, "_compose", side_effect=compose), \
                patch.object(graphstores, "service_container", return_value="neo4j-1"), \
                patch.object(graphstores, "_docker", side_effect=health):
            settings.use_instance(settings.DEFAULT_INSTANCE)
            yield checkout, calls


def dotenv(checkout):
    path = os.path.join(checkout, ".env")
    return open(path).read() if os.path.exists(path) else None


EXISTING = "EMBABEL_PORT_BASE=11042\n"
SQLITE = {"graph.sqlite": 1000}
JOURNAL = {"memory.journal": 1000}
RECORDED = ("# Written by the server. GRAPH_TYPE in docker/.env overrides this file.\nGRAPH_TYPE=EMBABEL\n"
            "graph.moved-from-store=abc\ngraph.moved-at=2026-12-15T01:02:03Z\n"
            "graph.moved-volume=embabel-appliance_embabel_appliance_neo4j_data\n")
quiet = contextlib.redirect_stdout(io.StringIO)

# ── graph.env first ──────────────────────────────────────────────────────────

# The server moved it: graph.env says EMBABEL, the Neo4j volume is still there, /data/graph is empty.
# Pinning NEO4J here is the bug: everything written since the move would be stranded.
with install(EXISTING, server=SQLITE, graph_env=RECORDED) as (checkout, _calls):
    written = pins.pin_install(creating=False)
    check(written.get("GRAPH_TYPE") == "EMBABEL", f"graph.env EMBABEL, Neo4j volume: pinned {written.get('GRAPH_TYPE')!r}")
    check(written.get("VC_EMBABEL_JOURNAL") == "/data/.embabel/graph/memory.journal"
          and written.get("GRAPH_EMBABEL_SQLITE_PATH") == "/data/.embabel/graph/graph.sqlite",
          f"a moved graph's store pins do not point at the server's directory: {written}")
    check(written.get("VC_EMBABEL_STORE") == "sqlite", f"moved graph store: {written.get('VC_EMBABEL_STORE')!r}")
    check("NEO4J_VERSION" not in written, f"a moved install was given Neo4j rows: {written}")

# graph.env is read even when nothing is in either store yet: the server recorded a new install.
with install(EXISTING, graph_env="GRAPH_TYPE=EMBABEL\n") as (checkout, _calls):
    written = pins.pin_install(creating=False)
    check(written.get("GRAPH_TYPE") == "EMBABEL", f"graph.env alone: {written.get('GRAPH_TYPE')!r}")

# A GRAPH_TYPE in .env always wins over graph.env, and is never rewritten.
with install(EXISTING + "GRAPH_TYPE=NEO4J\n", server=SQLITE, graph_env=RECORDED) as (checkout, calls):
    written = pins.pin_install(creating=False)
    with contextlib.redirect_stdout(io.StringIO()):
        pins.pin_before_start("worlds")
    check(env_of(dotenv(checkout)).get("GRAPH_TYPE") == "NEO4J" and "GRAPH_TYPE" not in written,
          "a declared NEO4J was overridden by graph.env")
    check(not calls["migrate"], "a declared NEO4J install was moved")

# ── where the store is ───────────────────────────────────────────────────────

# Only the server's directory holds a store (no graph.env: a hand-run compose with no overlay, say).
with install(EXISTING, server=JOURNAL) as (checkout, _calls):
    written = pins.pin_install(creating=False)
    check(written.get("GRAPH_TYPE") == "EMBABEL", f"store at /data/.embabel/graph: {written.get('GRAPH_TYPE')!r}")
    check(written.get("VC_EMBABEL_STORE") == "snapshot", f"journal at /data/.embabel/graph: {written}")
    check(written.get("VC_EMBABEL_JOURNAL") == "/data/.embabel/graph/memory.journal", f"journal pin: {written}")

# Only the CLI's directory: as before.
with install(EXISTING, cli=SQLITE) as (checkout, _calls):
    written = pins.pin_install(creating=False)
    check(written.get("VC_EMBABEL_JOURNAL") == "/data/graph/memory.journal"
          and written.get("GRAPH_EMBABEL_SQLITE_PATH") == "/data/graph/graph.sqlite", f"/data/graph store pins: {written}")

# A move that did not finish is not a graph: the server never opens it, and sets it aside.
for status in ("running", "failed"):
    with install(EXISTING, server=SQLITE, report=f'{{\n  "status" : "{status}"\n}}') as (checkout, _calls):
        written = pins.pin_install(creating=False)
        check("GRAPH_TYPE" not in written,
              f"an unfinished move ({status}) was taken for the install's graph: {written.get('GRAPH_TYPE')!r}")
with install(EXISTING, server=SQLITE, report='{"status":"verified"}') as (checkout, _calls):
    written = pins.pin_install(creating=False)
    check(written.get("GRAPH_TYPE") == "EMBABEL", f"a verified move with no graph.env yet: {written.get('GRAPH_TYPE')!r}")

# BOTH hold a store. graph.env says the server chose (and it only chooses with no overlay, so in its own
# directory): that one, even when the CLI's is newer. Without it, the newer; a tie, the CLI's.
with install(EXISTING, cli={"graph.sqlite": 5000}, server={"graph.sqlite": 1000}, graph_env=RECORDED) as (c, _):
    written = pins.pin_install(creating=False)
    check(written.get("GRAPH_EMBABEL_SQLITE_PATH") == "/data/.embabel/graph/graph.sqlite",
          f"both stores, graph.env: {written.get('GRAPH_EMBABEL_SQLITE_PATH')!r}")
with install(EXISTING, cli={"graph.sqlite": 1000}, server={"memory.journal": 5000}) as (c, _):
    written = pins.pin_install(creating=False)
    check(written.get("VC_EMBABEL_JOURNAL") == "/data/.embabel/graph/memory.journal"
          and written.get("VC_EMBABEL_STORE") == "snapshot", f"both stores, server's newer: {written}")
with install(EXISTING, cli={"graph.sqlite": 5000}, server={"graph.sqlite": 1000}) as (c, _):
    written = pins.pin_install(creating=False)
    check(written.get("GRAPH_EMBABEL_SQLITE_PATH") == "/data/graph/graph.sqlite", f"both stores, CLI's newer: {written}")
with install(EXISTING, cli={"graph.sqlite": 3000}, server={"graph.sqlite": 3000}) as (c, _):
    written = pins.pin_install(creating=False)
    check(written.get("GRAPH_EMBABEL_SQLITE_PATH") == "/data/graph/graph.sqlite", f"both stores, a tie: {written}")

# Docker could not look: nothing about the engine is written, and nothing that depends on it.
with install(EXISTING, probe_fails=True) as (checkout, _calls):
    written = pins.pin_install(creating=False)
    check(not any(k in written for k in ("GRAPH_TYPE", "VC_EMBABEL_STORE", "VC_EMBABEL_JOURNAL",
                                         "GRAPH_EMBABEL_SQLITE_PATH", "NEO4J_VERSION")),
          f"pinned an engine's rows without being able to look: {written}")
    # ...and this run is a Neo4j one: the Embabel overlay would open an empty engine at /data/graph, and what it
    # wrote there would be read as this install's graph at the next look.
    check(settings.graph_engine() == "NEO4J", f"no look, Neo4j volume: this run composes {settings.graph_engine()!r}")
with install(EXISTING, probe_fails=True, volumes=(DATA_VOLUME,)) as (checkout, _calls):
    pins.pin_install(creating=False)
    check(settings.graph_engine() == "EMBABEL", f"no look, no Neo4j volume: {settings.graph_engine()!r}")

# Docker is not running (Docker Desktop not started yet): every volume reads as absent, and that is not "no Neo4j".
# Taken for a new install, a plain `embabel status` pinned EMBABEL over the Neo4j graph for good.
with install(EXISTING, volumes=(), docker_down=True) as (checkout, _calls):
    written = pins.pin_install(creating=False)
    check("GRAPH_TYPE" not in written, f"Docker down: pinned {written.get('GRAPH_TYPE')!r} without being able to look")
# ...while an install Docker answers for, with no volumes at all, has simply never started: the engine.
with install(EXISTING, volumes=()) as (checkout, _calls):
    written = pins.pin_install(creating=False)
    check(written.get("GRAPH_TYPE") == "EMBABEL", f"no volumes, Docker up: {written.get('GRAPH_TYPE')!r}")

# Docker answers, but not about one volume (`volume inspect` timed out on a busy daemon): that volume is unseen,
# never "not there". Read as absent, a Neo4j volume that did not answer pinned EMBABEL over its graph for good,
# and a new-install setup with both unanswered took the install for a new one.
with install(EXISTING, volumes_unanswered=(NEO4J_VOLUME,)) as (checkout, _calls):
    written = pins.pin_install(creating=False)
    check("GRAPH_TYPE" not in written and settings.graph_engine() == "NEO4J",
          f"Neo4j volume unanswered: pinned {written.get('GRAPH_TYPE')!r}, runs {settings.graph_engine()!r}")
with install(None, volumes_unanswered=(DATA_VOLUME, NEO4J_VOLUME)) as (checkout, _calls):
    written = pins.pin_install(creating=True)
    check("GRAPH_TYPE" not in written, f"no volume answered, setup creating: pinned {written.get('GRAPH_TYPE')!r}")

# What a failed `graph migrate` set aside is not a store: the graph is still in Neo4j, and is moved.
with install(EXISTING, cli={"memory.journal.failed-migrate-20261215-000000": 1000,
                            "graph.sqlite.failed-migrate-20261215-000000": 1000}) as (checkout, calls):
    written = pins.pin_install(creating=False)
    check("GRAPH_TYPE" not in written and settings.graph_engine() == "NEO4J",
          f"a set-aside journal was taken for the install's graph: {written.get('GRAPH_TYPE')!r}")

# ── an undeclared Neo4j install ──────────────────────────────────────────────

# Any verb: nothing is pinned — the start decides — but this run is a Neo4j run, so nothing composes
# the Embabel overlay over a graph that is still in Neo4j.
with install(EXISTING) as (checkout, calls):
    written = pins.pin_install(creating=False)
    check("GRAPH_TYPE" not in written, f"undeclared Neo4j install pinned at a plain verb: {written.get('GRAPH_TYPE')!r}")
    check(settings.graph_engine() == "NEO4J", f"undeclared Neo4j install runs as {settings.graph_engine()!r} this run")
    check(not any(k.startswith(("VC_EMBABEL", "GRAPH_EMBABEL", "NEO4J_")) for k in written),
          f"engine rows pinned before the engine was: {written}")
# ...and the server image is not run to ask which store it carries: no row of that install's can use the answer,
# and it is two helper containers at every verb, the Me app's polls included, until the start that moves it.
with install(EXISTING) as (checkout, calls), \
        patch.object(graphview, "_store_the_server_has", return_value="sqlite") as asked:
    pins.pin_install(creating=False)
    check(not asked.called, "an undeclared Neo4j install asked the server image for its store at a plain verb")

# A declared Neo4j install whose container list Docker did not give (`docker ps` timed out): not "no container",
# which pins the version compose would make one from, for good, over a graph another Neo4j wrote. It waits.
listing = dockerlib.service_container
with install(EXISTING + "GRAPH_TYPE=NEO4J\n") as (checkout, calls), \
        patch.object(dockerlib, "service_container", new=listing):
    written = pins.pin_install(creating=False)
    check("NEO4J_VERSION" not in written, f"Docker not listing containers pinned {written.get('NEO4J_VERSION')!r}")


def fake_migrate(fail=None):
    """graphmigrate.migrate as far as .env and the run's environment go: success writes EMBABEL; failure puts back."""
    def migrate(move):
        before = dotenv(settings.APPLIANCE_DIR)
        settings.set_env_var("GRAPH_TYPE", "EMBABEL")
        run_engine = os.environ.pop("GRAPH_TYPE", None)
        if fail:
            with open(settings.env_path(), "w") as f:
                f.write(before)
            if run_engine is not None:
                os.environ["GRAPH_TYPE"] = run_engine
            raise graphmigrate.MigrationFailed(fail)
        return {"nodes": 3, "relationships": 2, "labelGroups": 1, "relationshipTypes": 1, "vectors": 0,
                "envBackup": "x/.env.before"}
    return migrate


def start(checkout, calls, migrate=None, plan_raises=None):
    """`embabel up` / `upgrade` on this install: the verb's pin, then the pin before compose creates containers."""
    def plan(mode, to, url, username):
        # As the real plan begins: refused while an earlier copy is still marked unverified.
        graphmigrate.refuse_unfinished_copy()
        calls["plan_engine"].append(settings.graph_engine())
        calls["plan_health"] = list(calls["health"])
        if plan_raises:
            raise SetupError(plan_raises)
        return graphmigrate.Move(mode, "sqlite", "neo4j")

    def recorded(move):
        calls["migrate"].append(move)
        return (migrate or fake_migrate())(move)

    out = io.StringIO()
    with patch.object(graphmigrate, "plan", side_effect=plan), \
            patch.object(graphmigrate, "migrate", side_effect=recorded), \
            patch.object(graphmigrate, "summary", return_value="  moved"), \
            contextlib.redirect_stdout(out):
        pins.pin_install(creating=False)
        pins.pin_before_start("worlds")
    return out.getvalue()


# The start of a server that can move it: the verified move, then EMBABEL — and the rows after it.
with install(EXISTING) as (checkout, calls):
    said = start(checkout, calls)
    env = env_of(dotenv(checkout))
    check(len(calls["migrate"]) == 1, f"undeclared Neo4j, capable server: migrate ran {len(calls['migrate'])} times")
    check(calls["plan_engine"] == ["NEO4J"], f"the move was planned as {calls['plan_engine']}, not from Neo4j")
    # From stopped, Neo4j takes a while to answer, and plan counts the graph at once: healthy first.
    check(calls.get("plan_health") == ["NEO4J"], f"the move was planned before Neo4j was healthy: {calls.get('plan_health')}")
    check(env.get("GRAPH_TYPE") == "EMBABEL", f"after a verified move .env says {env.get('GRAPH_TYPE')!r}")
    check(settings.graph_engine() == "EMBABEL", f"after the move this run still composes {settings.graph_engine()!r}")
    check("VC_EMBABEL_STORE" in env, f"the Embabel rows were not pinned after the move: {sorted(env)}")
    # The neo4j the copy reads from is brought up under NEO4J: never an Embabel composition.
    check(all(engine == "NEO4J" for _argv, engine in calls["compose"]),
          f"something was composed as Embabel before the move: {calls['compose']}")

# The move fails: no pin at all, the install stays on Neo4j for this run, and the message says how to retry.
with install(EXISTING) as (checkout, calls):
    said = start(checkout, calls, migrate=fake_migrate(fail="The import did not verify: Person: 3 in the source, 2 copied"))
    env = env_of(dotenv(checkout))
    check("GRAPH_TYPE" not in env, f"a failed move left a GRAPH_TYPE pin: {env.get('GRAPH_TYPE')!r}")
    check(not any(k.startswith(("VC_EMBABEL", "GRAPH_EMBABEL")) for k in env), f"a failed move left Embabel rows: {env}")
    check(settings.graph_engine() == "NEO4J", f"after a failed move this run composes {settings.graph_engine()!r}")
    check("did not verify" in said, f"the failure was not said: {said!r}")
    check("graph migrate --to embabel" in said and "GRAPH_TYPE=NEO4J" in said, f"no way on was said: {said!r}")
# ...and the same when the move cannot even be planned (no Neo4j to read, say).
with install(EXISTING) as (checkout, calls):
    said = start(checkout, calls, plan_raises="No Neo4j graph found for this appliance")
    check("GRAPH_TYPE" not in env_of(dotenv(checkout)) and not calls["migrate"], "a move that could not start pinned")
    check(settings.graph_engine() == "NEO4J" and "No Neo4j graph found" in said, f"plan failure: {said!r}")

# The server already moved it (graph.env): the CLI does not copy again.
with install(EXISTING, server=SQLITE, graph_env=RECORDED) as (checkout, calls):
    start(checkout, calls)
    check(not calls["migrate"], "the CLI moved a graph the server had already moved")
    check(env_of(dotenv(checkout)).get("GRAPH_TYPE") == "EMBABEL", "a server-moved install was not pinned EMBABEL")

# `embabel up` hands off to setup.py as a CHILD process, which inherits the run's own NEO4J from the verb's pin
# and nothing else: it is still the run's, not a person's, and the move goes ahead.
with install(EXISTING) as (checkout, calls):
    pins.pin_install(creating=False)
    handed = {k: os.environ[k] for k in ("GRAPH_TYPE", graphview.RUN_ENGINE_MARK) if k in os.environ}
with install(EXISTING, environ=handed) as (checkout, calls):
    start(checkout, calls)
    check(len(calls["migrate"]) == 1 and env_of(dotenv(checkout)).get("GRAPH_TYPE") == "EMBABEL",
          f"the child of `embabel up` did not move the graph: {len(calls['migrate'])} moves, {env_of(dotenv(checkout))}")
    check(settings.graph_engine() == "EMBABEL" and graphview.RUN_ENGINE_MARK not in os.environ,
          f"after the child's move the run still carries {os.environ.get('GRAPH_TYPE')!r}")

# A restore brings back a .env that names EMBABEL: the run's own NEO4J goes, or the restored install
# would start on the Neo4j beside it and write there.
with install(EXISTING) as (checkout, calls):
    pins.pin_install(creating=False)
    with open(os.path.join(checkout, ".env"), "a") as f:
        f.write("GRAPH_TYPE=EMBABEL\n")
    pins.pin_install(creating=False)
    check(settings.graph_engine() == "EMBABEL", f"a restored EMBABEL .env still composes {settings.graph_engine()!r}")

# A person exported GRAPH_TYPE for this run: theirs to steer; nothing moves and nothing is pinned.
with install(EXISTING, environ={"GRAPH_TYPE": "NEO4J"}) as (checkout, calls):
    start(checkout, calls)
    check(not calls["migrate"] and "GRAPH_TYPE" not in env_of(dotenv(checkout)), "moved under an exported GRAPH_TYPE")

# ── an older server: exactly as today ────────────────────────────────────────

# A release pinned below the first that moves: NEO4J at the first verb, as every install got it before.
for line in ("EMBABEL_RELEASE=0.4.3\n", "EMBABEL_RELEASE=0.4.4-rc.2\n", "EMBABEL_VERSION=0.4.3\n"):
    with install(EXISTING + line) as (checkout, calls):
        written = pins.pin_install(creating=False)
        check(written.get("GRAPH_TYPE") == "NEO4J" and "NEO4J_VERSION" in written and "NEO4J_PASSWORD" in written,
              f"{line.strip()}: an old release's Neo4j install was not pinned as today: {written}")
        start(checkout, calls)
        check(not calls["migrate"], f"{line.strip()}: an old release was moved")
# A release that floats onto an image without the move (stable while it is 0.4.3): NEO4J, at the start.
with install(EXISTING, server_moves=False) as (checkout, calls):
    start(checkout, calls)
    env = env_of(dotenv(checkout))
    check(env.get("GRAPH_TYPE") == "NEO4J" and "NEO4J_VERSION" in env, f"old image: {env}")
    check(not calls["migrate"], "the CLI moved a graph onto a server image that predates the move")
# The image to start cannot be read: no move, no pin, Neo4j for this run, asked again at the next start.
with install(EXISTING, server_moves=None) as (checkout, calls):
    said = start(checkout, calls)
    check("the next start asks again" in said and "graph migrate --to embabel" in said,
          f"an unreadable image is not told as asked again, with the way to move now: {said!r}")
    check(not calls["migrate"] and "GRAPH_TYPE" not in env_of(dotenv(checkout)), "moved or pinned with no image to ask")
    check(settings.graph_engine() == "NEO4J", "an unreadable image left this run on the Embabel composition")

# ── the capability itself ────────────────────────────────────────────────────

PROFILE_NEW = "graph:\n  startup-move:\n    enabled: true\n"
PROFILE_OLD = "server:\n  port: 4242\n"
# (what cat printed, its exit code, whether the image is here, the answer). An image with no profile at all
# is an old one (cat's 1, saying so); docker failing to run it (125, or 1 from a daemon that is down) is a
# question unanswered, never "cannot move", which would pin NEO4J for good over a server that could.
NO_PROFILE = f"cat: {graphview.APPLIANCE_PROFILE}: No such file or directory"
DAEMON_DOWN = "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?"
for profile, code, present, want in ((PROFILE_NEW, 0, True, True), (PROFILE_OLD, 0, True, False),
                                     (NO_PROFILE, 1, True, False), (DAEMON_DOWN, 1, True, None),
                                     ("", 125, True, None), (None, 0, False, None)):
    def docker(*argv, _present=present, **_kwargs):
        if argv[:2] == ("image", "inspect"):
            return subprocess.CompletedProcess(argv, 0 if _present else 1, "sha256:x", "")
        return None

    def run_in(target, is_container, *argv, _profile=profile, _code=code, **_kwargs):
        check(not is_container and argv == ("cat", graphview.APPLIANCE_PROFILE), f"capability asked {argv!r}")
        if _code:
            return subprocess.CompletedProcess(argv, _code, "", _profile)
        return subprocess.CompletedProcess(argv, _code, _profile or "", "")
    with patch.object(dockerlib, "_docker", side_effect=docker), patch.object(versions, "_run_in", side_effect=run_in):
        graphview._image_moves_graphs.cache_clear()
        got = graphview._server_moves_graphs(f"img-{want}-{code}")
    check(got is want, f"capability with profile {profile!r} (exit {code}), image present {present}: {got!r}, not {want!r}")

# A pull that moves the tag is a different image under the same name: asked again, never answered from what the
# old one said. A cached "cannot move" from before the pull pinned NEO4J for good over a server that can.
image_ids, profiles = iter(("sha256:old", "sha256:new")), {"sha256:old": PROFILE_OLD, "sha256:new": PROFILE_NEW}
tagged = []


def docker_pulled(*argv, **_kwargs):
    if argv[:2] == ("image", "inspect"):
        tagged.append(next(image_ids))
        return subprocess.CompletedProcess(argv, 0, tagged[-1] + "\n", "")
    return None


def run_in_pulled(target, is_container, *argv, **_kwargs):
    return subprocess.CompletedProcess(argv, 0, profiles[tagged[-1]], "")


with patch.object(dockerlib, "_docker", side_effect=docker_pulled), \
        patch.object(versions, "_run_in", side_effect=run_in_pulled):
    graphview._image_moves_graphs.cache_clear()
    before = graphview._server_moves_graphs("ghcr.io/x/worlds:stable")
    after = graphview._server_moves_graphs("ghcr.io/x/worlds:stable")
check(before is False and after is True, f"the same tag before and after a pull: {before!r}, then {after!r}")

# ── graphmigrate: the run's own GRAPH_TYPE leaves with the old .env, and comes back with it ──

with tempfile.TemporaryDirectory() as checkout:
    with open(os.path.join(checkout, ".env"), "w") as f:
        f.write(EXISTING)
    seen = []
    with patch.object(settings, "APPLIANCE_DIR", checkout), \
            patch.dict(os.environ, {"GRAPH_TYPE": "NEO4J"}), \
            patch.object(graphmigrate, "_in_data_volume", return_value=subprocess.CompletedProcess([], 0, "", "")), \
            patch.object(graphmigrate.stores, "configure", return_value=False), \
            patch.object(graphmigrate, "_compose", side_effect=lambda mode, *argv, **_k: seen.append(
                (argv, settings.graph_engine())) or subprocess.CompletedProcess(argv, 0, "", "")), \
            contextlib.redirect_stdout(io.StringIO()):
        settings.use_instance(settings.DEFAULT_INSTANCE)
        move = graphmigrate.Move("worlds", "sqlite", "neo4j", run_engine="NEO4J")
        backup = graphmigrate._keep("20261215-000000")
        graphmigrate._prepare_target(move, "20261215-000000")
        check(settings.graph_engine() == "EMBABEL", f"the import boot would compose {settings.graph_engine()!r}")
        graphmigrate._roll_back(move, backup, False, None)
        check(seen and seen[-1][1] == "NEO4J", f"the rollback started the appliance as {seen[-1:]!r}")
        check("GRAPH_TYPE" not in env_of(open(os.path.join(checkout, ".env")).read()), "the rollback kept the pin")

# Ctrl-C mid-copy rolls back as a failure does, then stops the run: left alone, .env would name an engine holding
# part of a graph, and the next start would open it and write there while the rest stayed in Neo4j.
with tempfile.TemporaryDirectory() as checkout:
    with open(os.path.join(checkout, ".env"), "w") as f:
        f.write(EXISTING)
    seen, interrupted = [], False
    with patch.object(settings, "APPLIANCE_DIR", checkout), \
            patch.dict(os.environ, {"GRAPH_TYPE": "NEO4J"}), \
            patch.object(graphmigrate, "_in_data_volume", return_value=subprocess.CompletedProcess([], 0, "", "")), \
            patch.object(graphmigrate.stores, "configure", return_value=False), \
            patch.object(graphmigrate, "_import", side_effect=KeyboardInterrupt), \
            patch.object(graphmigrate, "_compose", side_effect=lambda mode, *argv, **_k: seen.append(
                (argv, settings.graph_engine())) or subprocess.CompletedProcess(argv, 0, "", "")), \
            contextlib.redirect_stdout(io.StringIO()):
        settings.use_instance(settings.DEFAULT_INSTANCE)
        try:
            graphmigrate.migrate(graphmigrate.Move("worlds", "sqlite", "neo4j", run_engine="NEO4J"))
        except KeyboardInterrupt:
            interrupted = True
        check(interrupted, "Ctrl-C mid-move did not stop the run")
        check("GRAPH_TYPE" not in env_of(open(os.path.join(checkout, ".env")).read()),
              "Ctrl-C mid-move left .env naming the half-copied engine")
        check(seen and seen[-1] == (("up", "-d"), "NEO4J"), f"Ctrl-C mid-move did not start the appliance on Neo4j: {seen[-1:]}")

# An import boot that dies mid-copy (killed for memory, say) is restarted by its `restart: unless-stopped`, finds its
# report still "running" over a half-filled store, and refuses at every boot without writing the report again. The
# container is never "exited" for long, so the follow waited out its six hours in silence; a restart is the failure.
clock = iter(range(0, 10 ** 9, 60))
with patch.object(graphmigrate, "service_container", return_value="app-1"), \
        patch.object(graphmigrate, "_report", return_value={"status": "running"}), \
        patch.object(graphmigrate, "container_status", return_value="running"), \
        patch.object(graphmigrate, "_docker", side_effect=lambda *argv, **_k: subprocess.CompletedProcess(
            argv, 0, "1\n" if argv[:1] == ("inspect",) else "", "")), \
        patch.object(graphmigrate.time, "sleep"), \
        patch.object(graphmigrate.time, "monotonic", side_effect=lambda: next(clock)):
    try:
        graphmigrate._follow(graphmigrate.Move("worlds", "sqlite", "neo4j"))
        followed = "returned"
    except SetupError as e:
        followed = str(e)
    check("restarted" in followed, f"an import boot in a restart loop was followed until: {followed!r}")

# `embabel import` on an undeclared Neo4j install is a move onto the engine too, and the verb's pin has made this run
# a Neo4j one. Left in the environment, that NEO4J outranks the EMBABEL the import writes into .env: the import boot
# composed Neo4j, never imported, and was told its server "has no importer". On a rollback the run is Neo4j again.
from embabel_setup import bundleimport  # noqa: E402
for fails in (False, True):
    with install(EXISTING) as (checkout, calls), \
            patch.object(bundleimport, "_compose", side_effect=lambda mode, *argv, **_k: calls["compose"].append(
                (argv, settings.graph_engine())) or subprocess.CompletedProcess(argv, 0, "", "")), \
            patch.object(bundleimport, "_set_aside"), patch.object(bundleimport, "_helper"), \
            patch.object(bundleimport.stores, "configure"), patch.object(bundleimport, "_swap_worlds"), \
            patch.object(bundleimport, "_follow", return_value={"status": "verified"}), \
            patch.object(bundleimport, "_check", side_effect=SetupError("a value differs") if fails else None), \
            patch.object(bundleimport, "_stop_neo4j"), contextlib.redirect_stdout(io.StringIO()):
        pins.pin_install(creating=False)
        try:
            bundleimport._take("worlds", "image", "/data/staging", "20261215-000000", {}, lambda: None)
        except SetupError:
            pass
        boots = [engine for argv, engine in calls["compose"] if "--force-recreate" in argv]
        check(boots == ["EMBABEL"], f"`embabel import` on an undeclared Neo4j install booted the import as {boots}")
        last = calls["compose"][-1][1]
        check(last == ("NEO4J" if fails else "EMBABEL"),
              f"`embabel import` on an undeclared Neo4j install {'rolled back' if fails else 'finished'} on {last}")

# ── graphmigrate: a copy nobody verified is never a graph ────────────────────
# The import boot writes graph.sqlite into /data/graph long before it verifies. When the rollback cannot set it aside
# (Docker gone, a second Ctrl-C), the copy stays beside a .env with no GRAPH_TYPE, and the next look must not read it
# as this install's graph and pin EMBABEL over half of it. The marker written before the boot is what says so.

def migrate_on_volume(*, fail=None, docker_dies=False, interrupt_rollback=False, prepare_fails=False,
                      interrupt_verified=False, lose_verified=False, gone_verified=False):
    """One `graph migrate --to embabel` from Neo4j against a scratch data volume, run by the real shell scripts.
    [interrupt_verified]: Ctrl-C as the marker comes off the verified copy, after the volume did it; [lose_verified],
    Docker's answer to that lost; [gone_verified], Docker gone from then on. Returns (what was raised, the files left in /data/graph, what the probe saw there, .env after)."""
    with tempfile.TemporaryDirectory() as checkout, tempfile.TemporaryDirectory() as data:
        with open(os.path.join(checkout, ".env"), "w") as f:
            f.write(EXISTING)
        docker = {"up": not prepare_fails}

        def in_volume(script, timeout=300):
            if not docker["up"]:
                return None
            done = Volume(data).run(["sh", "-c", script])
            if interrupt_verified and re.search(rf"rm -f \S*{ownfiles.UNVERIFIED_COPY}", script):
                raise KeyboardInterrupt
            if (lose_verified or gone_verified) and re.search(rf"rm -f \S*{ownfiles.UNVERIFIED_COPY}", script):
                docker["up"] = not gone_verified
                return None
            return done

        def boot(move):
            open(os.path.join(data, "graph", "graph.sqlite"), "w").close()   # the copy, half written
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
        calls = {"stops": 0}
        raised = None
        with patch.object(settings, "APPLIANCE_DIR", checkout), \
                patch.dict(os.environ, {"GRAPH_TYPE": "NEO4J"}), \
                patch.object(graphmigrate, "_in_data_volume", side_effect=in_volume), \
                patch.object(graphmigrate.stores, "configure", return_value=False), \
                patch.object(graphmigrate, "_import", side_effect=boot), \
                patch.object(graphmigrate, "_check"), \
                patch.object(graphmigrate, "_stop_source"), \
                patch.object(graphmigrate, "_compose", side_effect=compose), \
                contextlib.redirect_stdout(io.StringIO()):
            settings.use_instance(settings.DEFAULT_INSTANCE)
            try:
                graphmigrate.migrate(graphmigrate.Move("worlds", "sqlite", "neo4j", run_engine="NEO4J"))
            except (SetupError, KeyboardInterrupt) as e:
                raised = e
            env = env_of(open(os.path.join(checkout, ".env")).read())
        with patch.object(dockerlib, "_docker", side_effect=lambda *argv, **_k: Volume(data).run(argv)):
            view = graphview._read_data_volume()
        left = sorted(os.listdir(os.path.join(data, "graph"))) if os.path.isdir(os.path.join(data, "graph")) else []
        return raised, left, view, env


def graph_in(seen):
    """The graph decide() would take from what the probe saw: None for none, and for no look at all."""
    if seen is graphdecide.UNKNOWN:
        return None
    recorded, cli, server = seen
    return graphdecide.chosen_store(types.SimpleNamespace(recorded=recorded, cli_store=cli, server_store=server))


# Verified: the marker is gone and the copy is the install's graph.
raised, left, view, env = migrate_on_volume()
check(raised is None and ownfiles.UNVERIFIED_COPY not in left, f"a verified copy kept its marker: {raised!r} {left}")
check(graph_in(view) is not None, f"a verified copy was not read as a store: {left}")
# Failed, rolled back: the copy set aside and the marker with it.
raised, left, view, env = migrate_on_volume(fail="The import did not verify")
check(isinstance(raised, graphmigrate.MigrationFailed) and "graph.sqlite" not in left and ownfiles.UNVERIFIED_COPY not in left,
      f"a clean rollback left {left}")
# The rollback cannot reach Docker: the copy stays, marked, and is no store; .env is back with no GRAPH_TYPE.
raised, left, view, env = migrate_on_volume(fail="The app stopped during the import", docker_dies=True)
check("graph.sqlite" in left and ownfiles.UNVERIFIED_COPY in left, f"Docker gone mid-rollback: {left}")
check(view is not graphdecide.UNKNOWN and graph_in(view) is None, f"a half copy whose rollback failed was read as a store: {left}")
check("GRAPH_TYPE" not in env, f"Docker gone mid-rollback left .env naming {env.get('GRAPH_TYPE')!r}")
# Ctrl-C, then a second one during the rollback: the run stops, .env is still put back, and the copy stays unverified.
raised, left, view, env = migrate_on_volume(fail=KeyboardInterrupt, interrupt_rollback=True)
check(isinstance(raised, KeyboardInterrupt), f"a second Ctrl-C did not stop the run: {raised!r}")
check("GRAPH_TYPE" not in env, f"a second Ctrl-C mid-rollback left .env naming {env.get('GRAPH_TYPE')!r}")
check("graph.sqlite" in left and view is not graphdecide.UNKNOWN and graph_in(view) is None,
      f"a second Ctrl-C mid-rollback left a half copy that reads as a store: {left}")
# The copy verified, but Docker went before the marker could be removed: not switched over, and still no store.
raised, left, view, env = migrate_on_volume(docker_dies=True)
check(isinstance(raised, graphmigrate.MigrationFailed) and "could not be written" in str(raised),
      f"a verified copy whose marker stayed was switched over: {raised!r}")
check(ownfiles.UNVERIFIED_COPY in left and view is not graphdecide.UNKNOWN and graph_in(view) is None and "GRAPH_TYPE" not in env,
      f"a verified copy still marked unverified was read as the graph: {left} {env.get('GRAPH_TYPE')!r}")
# The stop lands as the marker comes off the verified copy, the volume having done it: .env goes back with no
# GRAPH_TYPE and the app restarts on Neo4j, so the copy, unmarked, must not be left where the next look takes it for
# the graph and pins EMBABEL over what Neo4j took since. Set aside, as any failed copy is.
for how in ("interrupt_verified", "lose_verified"):
    raised, left, view, env = migrate_on_volume(**{how: True})
    check(isinstance(raised, (KeyboardInterrupt, graphmigrate.MigrationFailed)) and "GRAPH_TYPE" not in env,
          f"{how}: {raised!r}, .env naming {env.get('GRAPH_TYPE')!r}")
    check(view is not graphdecide.UNKNOWN and graph_in(view) is None and "graph.sqlite" not in left
          and any(n.startswith(f"graph.sqlite.{ownfiles.FAILED_MIGRATE}-") for n in left),
          f"{how}: the copy a rolled-back move unmarked is read as the graph: {left}")
# ...and Docker gone with that answer: the copy stays unmarked, and the failure says what it is.
raised, left, view, env = migrate_on_volume(gone_verified=True)
check(isinstance(raised, graphmigrate.MigrationFailed) and "graph.sqlite is that copy" in str(raised)
      and "GRAPH_TYPE" not in env, f"a verified copy left unmarked, Docker gone, went unsaid: {raised!r} {left}")
# The marker cannot be written: nothing is copied at all.
raised, left, view, env = migrate_on_volume(prepare_fails=True)
check(isinstance(raised, graphmigrate.MigrationFailed) and "graph.sqlite" not in left,
      f"a copy ran with no marker written: {raised!r} {left}")

# ── bundleimport: the same, for `embabel import` ─────────────────────────────
# An import onto an undeclared Neo4j install boots the server over /data/graph just as a move does, and the next look
# reads that directory the same way: a half bundle a cut-short rollback left there must not read as the install's graph.

def import_on_volume(*, fail=None, docker_dies=False, interrupt_rollback=False, prepare_fails=False, env_text=EXISTING,
                     run_engine="NEO4J", original=None, interrupt_verified=False, lose_verified=False):
    """One `embabel import` against a scratch data volume, run by the real shell scripts; [original] is a graph.sqlite
    already in /data/graph. Returns (what was raised, the files left in /data/graph, what the probe saw there, .env
    after, the contents of graph.sqlite after)."""
    with tempfile.TemporaryDirectory() as checkout, tempfile.TemporaryDirectory() as data:
        with open(os.path.join(checkout, ".env"), "w") as f:
            f.write(env_text)
        if original is not None:
            os.makedirs(os.path.join(data, "graph"))
            with open(os.path.join(data, "graph", "graph.sqlite"), "w") as f:
                f.write(original)
        docker = {"up": not prepare_fails}

        def in_volume(script, timeout=300):
            if not docker["up"]:
                return None
            done = Volume(data).run(["sh", "-c", script])
            if interrupt_verified and re.search(rf"rm -f \S*{ownfiles.UNVERIFIED_COPY}", script):
                raise KeyboardInterrupt
            if lose_verified and re.search(rf"rm -f \S*{ownfiles.UNVERIFIED_COPY}", script):
                return None
            return done

        def boot(move):
            os.makedirs(os.path.join(data, "graph"), exist_ok=True)
            with open(os.path.join(data, "graph", "graph.sqlite"), "w") as f:
                f.write("half")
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
        calls = {"stops": 0}
        raised = None
        with patch.object(settings, "APPLIANCE_DIR", checkout), \
                patch.dict(os.environ, {"GRAPH_TYPE": run_engine} if run_engine else {}), \
                patch.object(graphmigrate, "_in_data_volume", side_effect=in_volume), \
                patch.object(bundleimport.stores, "configure", return_value=False), \
                patch.object(bundleimport, "_helper"), patch.object(bundleimport, "_swap_worlds"), \
                patch.object(bundleimport, "_follow", side_effect=boot), patch.object(bundleimport, "_check"), \
                patch.object(bundleimport, "_stop_neo4j"), \
                patch.object(bundleimport, "_compose", side_effect=compose), \
                contextlib.redirect_stdout(io.StringIO()):
            if not run_engine:
                os.environ.pop("GRAPH_TYPE", None)
            settings.use_instance(settings.DEFAULT_INSTANCE)
            try:
                bundleimport._take("worlds", "image", "/data/staging", "20261215-000000", {}, lambda: None)
            except (SetupError, KeyboardInterrupt) as e:
                raised = e
            env = env_of(open(os.path.join(checkout, ".env")).read())
        with patch.object(dockerlib, "_docker", side_effect=lambda *argv, **_k: Volume(data).run(argv)):
            view = graphview._read_data_volume()
        graph = os.path.join(data, "graph")
        left = sorted(os.listdir(graph)) if os.path.isdir(graph) else []
        sqlite = os.path.join(graph, "graph.sqlite")
        held = open(sqlite).read() if os.path.exists(sqlite) else None
        return raised, left, view, env, held


raised, left, view, env, _ = import_on_volume()
check(raised is None and ownfiles.UNVERIFIED_COPY not in left and graph_in(view) is not None,
      f"a verified import was not read as the graph: {raised!r} {left}")
raised, left, view, env, _ = import_on_volume(fail="The import did not verify")
check(isinstance(raised, SetupError) and "graph.sqlite" not in left and ownfiles.UNVERIFIED_COPY not in left,
      f"a clean import rollback left {left}")
raised, left, view, env, _ = import_on_volume(fail="The app stopped during the import", docker_dies=True)
check("graph.sqlite" in left and view is not graphdecide.UNKNOWN and graph_in(view) is None,
      f"a half import whose rollback could not reach Docker was read as a store: {left}")
check("GRAPH_TYPE" not in env, f"Docker gone mid-import-rollback left .env naming {env.get('GRAPH_TYPE')!r}")
raised, left, view, env, _ = import_on_volume(fail=KeyboardInterrupt, interrupt_rollback=True)
check(isinstance(raised, KeyboardInterrupt), f"a second Ctrl-C did not stop the import: {raised!r}")
check("GRAPH_TYPE" not in env, f"a second Ctrl-C mid-import-rollback left .env naming {env.get('GRAPH_TYPE')!r}")
check("graph.sqlite" in left and view is not graphdecide.UNKNOWN and graph_in(view) is None,
      f"a second Ctrl-C mid-import-rollback left a half bundle that reads as a store: {left}")
raised, left, view, env, _ = import_on_volume(fail=KeyboardInterrupt)
check(isinstance(raised, KeyboardInterrupt) and "GRAPH_TYPE" not in env and "graph.sqlite" not in left,
      f"Ctrl-C mid-import did not roll back: {raised!r} {left} {env.get('GRAPH_TYPE')!r}")
raised, left, view, env, _ = import_on_volume(docker_dies=True)
check(isinstance(raised, SetupError) and ownfiles.UNVERIFIED_COPY in left and graph_in(view) is None and "GRAPH_TYPE" not in env,
      f"a verified import whose marker stayed was switched over: {raised!r} {left} {env.get('GRAPH_TYPE')!r}")
# The stop lands as the marker comes off the verified bundle, as for a move: .env goes back with no GRAPH_TYPE, so the
# bundle, unmarked, must not be left where the next look takes it for the graph and pins EMBABEL over the Neo4j.
for how in ("interrupt_verified", "lose_verified"):
    raised, left, view, env, _ = import_on_volume(**{how: True})
    check(isinstance(raised, (KeyboardInterrupt, SetupError)) and "GRAPH_TYPE" not in env
          and view is not graphdecide.UNKNOWN and graph_in(view) is None and "graph.sqlite" not in left,
          f"{how}: the bundle a rolled-back import unmarked is read as the graph: {left} {env.get('GRAPH_TYPE')!r}")
raised, left, view, env, _ = import_on_volume(prepare_fails=True)
check(isinstance(raised, SetupError) and "graph.sqlite" not in left, f"an import ran with no marker written: {raised!r} {left}")
# An Embabel appliance on SQLite in /data/graph: its graph is set aside for the bundle, and a rollback puts it back.
raised, left, view, env, held = import_on_volume(fail="The import did not verify", env_text=EXISTING + "GRAPH_TYPE=EMBABEL\n",
                                                 run_engine=None, original="original")
check(isinstance(raised, SetupError) and held == "original" and graph_in(view) is not None,
      f"a failed import did not put the SQLite graph it set aside back: {held!r} {left}")

# ...and at the next start, that half copy is a Neo4j install still waiting for its move, not an Embabel one. But the
# move does not begin while the mark stands (graphmigrate.refuse_unfinished_copy): it would set the half copy aside as
# this install's graph and, failing too, put it back as one with the mark off. Nothing is pinned, this run stays on
# Neo4j, and what it says carries the recovery; check-graph-rollback.py runs that recovery, and the verb after it.
with install(EXISTING, cli={**SQLITE, ownfiles.UNVERIFIED_COPY: 1000}) as (checkout, calls):
    written = pins.pin_install(creating=False)
    check("GRAPH_TYPE" not in written and settings.graph_engine() == "NEO4J",
          f"a half copy marked unverified was pinned as the install's graph: {written.get('GRAPH_TYPE')!r}")
    said = start(checkout, calls)
    check(not calls["migrate"] and not calls["plan_engine"], "a move began over a half copy still marked unverified")
    check("GRAPH_TYPE" not in env_of(dotenv(checkout)) and settings.graph_engine() == "NEO4J",
          f"a start over a marked half copy pinned, or left Neo4j: {env_of(dotenv(checkout))} {settings.graph_engine()!r}")
    check(ownfiles.UNVERIFIED_COPY in said and re.search(r'docker run .* sh -c "[^"]+"', said),
          f"a start over a marked half copy did not say how to recover: {said!r}")

# ── one command at a time: the graph lock ───────────────────────────────────
# Two terminals, or a cron backup during an upgrade, both found the undeclared Neo4j install and both moved it:
# the second run's copy of .env held the first's EMBABEL, its stop killed the first's import, and its rollback put
# EMBABEL back over an empty store. The holder here is a REAL second process holding the real kernel lock.

HOLDER = """
import os, sys, time
sys.path.insert(0, sys.argv[1])
from embabel_setup import graphlock, settings
settings.APPLIANCE_DIR = sys.argv[2]
with graphlock.graph_lock("the first run's move"):
    print("held", flush=True)
    time.sleep(float(sys.argv[3]))
    if sys.argv[4] == "moved":
        settings.set_env_var("GRAPH_TYPE", "EMBABEL")
    if sys.argv[4] == "die":
        os._exit(9)
"""


@contextlib.contextmanager
def holder(checkout, seconds, then=""):
    """Another embabel process holding the graph lock for [seconds], then doing [then] as it lets go."""
    proc = subprocess.Popen([sys.executable, "-c", HOLDER, ROOT, checkout, str(seconds), then],
                            stdout=subprocess.PIPE, text=True)
    try:
        check(proc.stdout.readline().strip() == "held", "the holder process never took the lock")
        yield proc
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        proc.stdout.close()


from embabel_setup import backup, graphlock  # noqa: E402

fast = patch.multiple(graphlock, WAIT_SECONDS=1, POLL_SECONDS=0.05)

# Held for longer than a second run waits: it stops before touching anything, and says what holds the graph.
with install(EXISTING) as (checkout, calls), fast, holder(checkout, 30):
    raised = None
    try:
        start(checkout, calls)
    except SetupError as e:
        raised = str(e)
    check(raised is not None and "the first run's move" in raised and "process " in raised,
          f"a second run while the graph was held did not stop naming the holder: {raised!r}")
    check(not calls["migrate"] and not calls["compose"], f"a second run moved or composed under another's lock: {calls}")
    check("GRAPH_TYPE" not in env_of(dotenv(checkout)), "a second run pinned under another's lock")

# Waited, then re-read: the first run moved the graph and pinned EMBABEL while this one waited, so this one does
# not move it again — and drops the NEO4J its own verb set for the run, or it would start on the Neo4j beside it.
with install(EXISTING) as (checkout, calls), holder(checkout, 0.5, "moved"):
    said = start(checkout, calls)
    check("Waiting for it" in said and "the first run's move" in said, f"the wait was not said: {said!r}")
    check(not calls["migrate"], "a second run moved a graph the first run had already moved")
    check(env_of(dotenv(checkout)).get("GRAPH_TYPE") == "EMBABEL" and settings.graph_engine() == "EMBABEL",
          f"after waiting, the second run composes {settings.graph_engine()!r}")

# The holder dies mid-move (killed, crashed): the kernel lets the lock go with it, so the next run is never stuck
# behind a stale file — and, the graph still undeclared in Neo4j, it moves it.
with install(EXISTING) as (checkout, calls), fast, holder(checkout, 0.3, "die") as proc:
    proc.wait()
    check(proc.returncode == 9, f"the holder did not die as planned: {proc.returncode}")
    check(os.path.exists(graphlock.lock_path()), "the lock file is gone; the stale-file case was not tested")
    start(checkout, calls)
    check(len(calls["migrate"]) == 1 and env_of(dotenv(checkout)).get("GRAPH_TYPE") == "EMBABEL",
          f"after the holder died the move did not run: {len(calls['migrate'])} moves")

# Re-entrant: a hold taken by this process does not wait on itself.
with install(EXISTING) as (checkout, calls), fast, graphlock.graph_lock("outer"):
    start(checkout, calls)
    check(len(calls["migrate"]) == 1, "a start inside this process's own hold did not move the graph")

# A backup or restore waits too: its stop would kill the move's import, and its copy would hold a half-moved .env.
for verb, run in (("backup", lambda: backup.back_up(os.path.join(settings.APPLIANCE_DIR, "backups"))),
                  ("restore", lambda: backup.restore(settings.APPLIANCE_DIR))):
    with install(EXISTING) as (checkout, calls), fast, holder(checkout, 30), \
            patch.object(backup, "require_docker"), patch.object(backup, "inspect_backup", return_value={}), \
            patch.object(backup, "running_mode_names", return_value=["worlds"]), \
            patch.object(backup, "_compose", side_effect=lambda *a, **k: calls["compose"].append(a)), \
            contextlib.redirect_stdout(io.StringIO()):
        try:
            run()
            check(False, f"a {verb} ran while another command held the graph")
        except SetupError:
            pass
        check(not calls["compose"], f"a {verb} stopped or started the appliance under another's lock: {calls['compose']}")

# `graph migrate` by hand, too: planned only once it holds the graph, so it never reads a state mid-move.
from embabel_setup import clicare  # noqa: E402
with install(EXISTING) as (checkout, calls), fast, holder(checkout, 30), \
        patch.object(graphmigrate, "plan", side_effect=lambda *a: calls["plan_engine"].append(a)), \
        contextlib.redirect_stdout(io.StringIO()) as out:
    code = clicare.cmd_graph(argparse.Namespace(graph_command="migrate", mode=None, to="embabel", url=None,
                                                username=None, yes=True))
    check(code == 1 and not calls["plan_engine"] and "the first run's move" in out.getvalue(),
          f"`graph migrate` planned under another's lock: exit {code}, {calls['plan_engine']}")

# `embabel import` too: on a Neo4j appliance it is a move onto the engine, and a move's rollback set aside the graph
# it had just imported (or a backup's stop killed its copy). Waits only around the swap, never at its own prompt.
from embabel_setup import bundleimport  # noqa: E402
with install(EXISTING) as (checkout, calls), fast, holder(checkout, 30), \
        patch.multiple(bundleimport, read_manifest=lambda p: {}, check_compatible=lambda m: None,
                       mode_image=lambda m: "img", _unpack=lambda *a: None, _helper=lambda *a: None,
                       _bundle_tool=lambda *a: subprocess.CompletedProcess(a, 0, b"", b""),
                       _our_embedding_model=lambda i: None, _embedding_note=lambda *a: None,
                       _take=lambda *a: calls["migrate"].append(a) or {}):
    try:
        bundleimport.import_bundle("b.tar", "worlds")
        check(False, "an import replaced the graph while another command held it")
    except SetupError:
        pass
    check(not calls["migrate"], "an import swapped the graph in under another's lock")

# A lock file another user made — a root cron backup — still locks, read-only, rather than stopping every later run
# with a permission error. Root opens anything, so the case is only real for anybody else.
if os.name != "nt" and os.geteuid() != 0:
    with install(EXISTING) as (checkout, calls):
        with open(graphlock.lock_path(), "w"):
            pass
        os.chmod(graphlock.lock_path(), 0o444)
        probe = ("import fcntl, os, sys\nfd = os.open(sys.argv[1], os.O_RDONLY)\n"
                 "try:\n    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\nexcept OSError:\n    sys.exit(3)\n")
        try:
            with graphlock.graph_lock("read-only"):
                held = subprocess.run([sys.executable, "-c", probe, graphlock.lock_path()]).returncode == 3
            check(held, "a read-only lock file was opened but nothing was locked")
        except OSError as e:
            check(False, f"a lock file this user cannot write stopped the run: {e!r}")
    with install(EXISTING) as (checkout, calls):
        with graphlock.graph_lock("mode"):
            pass
        check(os.stat(graphlock.lock_path()).st_mode & 0o044 == 0o044,
              "the lock file is unreadable to other users, so their runs cannot wait on it")

# The lock file is not an instance (installed_instances reads every `.env.*` as one).
check(not ownfiles.LOCK_FILE.startswith(settings.ENV_FILE + "."), "the lock file would read as an instance")
# Nor is the .env a move keeps as its way back: read as a second appliance, every later verb with no --instance
# stopped to ask "which one?" — after every automatic move at an upgrade, and after every failed one.
for name in (settings.DEFAULT_INSTANCE, "second"):
    with tempfile.TemporaryDirectory() as checkout, patch.object(settings, "APPLIANCE_DIR", checkout), \
            patch.object(dockerlib, "_docker", return_value=None):
        settings.use_instance(name)
        open(settings.env_path(), "w").close()
        graphmigrate._keep("20261215-000000")
        kept = settings.installed_instances()
        settings.use_instance(settings.DEFAULT_INSTANCE)
    check(kept == [name], f"the .env `graph migrate` kept reads as an instance: {kept}")

# `graph migrate` plans from the same look: Docker not answering is "could not look", never "no Neo4j graph".
with install(EXISTING, volumes=(), docker_down=True) as (checkout, calls), \
        patch.object(graphmigrate, "service_container", return_value="neo4j-1"):
    pins.pin_install(creating=False)
    try:
        graphmigrate.plan("worlds", "embabel", None, None)
        check(False, "`graph migrate` planned a move with Docker not answering")
    except SetupError as e:
        check("could not be looked at" in str(e), f"Docker down read as no Neo4j graph: {e}")
# ...and the same when the volume answered but the container list did not (`docker ps` timed out): a start's
# move said "No Neo4j graph found — is it installed here?" over an install whose graph was right there.
with install(EXISTING) as (checkout, calls), patch.object(graphmigrate, "service_container", new=listing):
    pins.pin_install(creating=False)
    try:
        graphmigrate.plan("worlds", "embabel", None, None)
        check(False, "`graph migrate` planned a move with Docker not listing containers")
    except SetupError as e:
        check("could not be looked at" in str(e), f"Docker not listing containers read as no Neo4j graph: {e}")

# ── the compose files ────────────────────────────────────────────────────────

# GRAPH_TYPE named alone, so graph.env can take effect when .env says nothing — and the overlays set it
# outright, so a server the CLI composes on the Embabel engine always has it declared and never moves
# anything itself: under the CLI, only the CLI moves.
for mode in ("worlds", "me"):
    with open(f"docker-compose-{mode}.yml") as f:
        text = f.read()
    check(re.search(r"\n\s+- GRAPH_TYPE\n", text) is not None, f"{mode}: GRAPH_TYPE is not passed named alone")
    check("${GRAPH_TYPE" not in text, f"{mode}: GRAPH_TYPE still has a compose fallback")
    check(re.search(r"\n\s+- NEO4J_VERSION\n", text) is not None, f"{mode}: NEO4J_VERSION is not passed to the server")
    with open(f"graph-embabel-{mode}.yml") as f:
        check("- GRAPH_TYPE=EMBABEL\n" in f.read(), f"{mode}: the Embabel overlay no longer declares its engine")
with open("infra.yml") as f:
    check("neo4j:${NEO4J_VERSION:-2026.06-community}" in f.read(), "infra.yml's Neo4j default is not the server's")

if failures:
    print("\n".join("FAIL " + f for f in failures))
    sys.exit(1)
print("ok — a moved install stays moved, an undeclared Neo4j one moves only verified, one run at a time, "
      "and an old server keeps Neo4j")
