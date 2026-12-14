#!/usr/bin/env python3
"""The graph-engine decision, row by row: what decide() answers for each thing gather() can see.

WHY THIS EXISTS. Which engine an install runs on was decided by helpers that each asked Docker for
themselves, and five review passes each found one that read "could not look" as an answer: Docker
down as "no Neo4j volume", a failed probe as a new install, docker's exit codes as an old image. The
decision is now one pure function over one InstallView, and this is its specification: every row of
decide(), each UNKNOWN alone and in combination, and the rule that an UNKNOWN which could change the
answer is never pinned — it runs this run on Neo4j, or leaves a declared install as it is.

Nothing here talks to Docker or the disk; decide() is run with both made to fail if it tries.
check-graph-engine.py and check-graph-move.py drive the same decision through gather and the pins.

    python3 scripts/check-graph-decide.py
"""
import builtins
import dataclasses
import os
import subprocess
import sys
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from embabel_setup import dockerlib, graphdecide as g  # noqa: E402
from embabel_setup.graphdecide import UNKNOWN, InstallView, Store  # noqa: E402

failures = []


def check(ok: bool, message: str) -> None:
    if not ok:
        failures.append(message)


CLI_DIR, SERVER_DIR = "/data/graph", "/data/.embabel/graph"
VERSION = "2026.04-community"

# An install that exists, whose .env names no engine, with Docker answering, both volumes present and the
# data volume read and empty, on a stream release, at a verb.
BASE = InstallView(
    creating=False, starting=False, env_exists=True, declared=False, declared_engine=None,
    declared_rows=frozenset(), exported=None, run_engine=None, stated=(), docker=True, data_volume=True,
    neo4j_volume=True, data_readable=True, recorded=None, cli_store=None, server_store=None, release="stable",
    release_predates_move=UNKNOWN, image_moves=UNKNOWN, image_store="sqlite", neo4j_version=VERSION)
UNREAD = dict(data_readable=False, recorded=UNKNOWN, cli_store=UNKNOWN, server_store=UNKNOWN)
DOCKER_DOWN = dict(docker=False, data_volume=UNKNOWN, neo4j_volume=UNKNOWN, image_store=UNKNOWN,
                   neo4j_version=UNKNOWN, **UNREAD)
NEW = dict(creating=True, env_exists=False, data_volume=False, neo4j_volume=False)
START = dict(starting=True)


def view(**changes) -> InstallView:
    return dataclasses.replace(BASE, **changes)


def declared(engine, *rows, **changes) -> InstallView:
    return view(declared=True, declared_engine=engine, declared_rows=frozenset(("GRAPH_TYPE", *rows)), **changes)


def store(directory, kind="sqlite", verified=True, written=1000):
    return Store(directory, kind, verified, written)


def embabel_rows(directory=CLI_DIR, kind="sqlite", engine="EMBABEL"):
    rows = {"GRAPH_TYPE": engine, "VC_EMBABEL_STORE": kind, "VC_EMBABEL_JOURNAL": f"{directory}/memory.journal",
            "GRAPH_EMBABEL_SQLITE_PATH": f"{directory}/graph.sqlite"}
    return {k: v for k, v in rows.items() if v is not None}


def neo4j_rows(version=VERSION, engine="NEO4J"):
    return {k: v for k, v in {"GRAPH_TYPE": engine, "NEO4J_VERSION": version}.items() if v is not None}


# (what is seen, the answer: kind, rule, run, rows written — None: not checked, for the decisions that write none)
P, M, R, L = g.PIN, g.MOVE, g.RUN_NEO4J, g.LEAVE
NEO, ENV, SAME = g.RUN_ON_NEO4J, g.RUN_FROM_ENV, g.RUN_UNCHANGED
TABLE = [
    # ── nobody to decide for ──
    ("no .env, not setup", view(env_exists=False), L, g.NO_INSTANCE, SAME, {}),
    ("no .env, not setup, Docker down", view(env_exists=False, **DOCKER_DOWN), L, g.NO_INSTANCE, SAME, {}),

    # ── .env names the engine: always the answer, only its own rows filled in ──
    ("declared NEO4J", declared("NEO4J"), P, g.DECLARED_NEO4J, ENV, {"NEO4J_VERSION": VERSION}),
    ("declared NEO4J, version known to .env", declared("NEO4J", "NEO4J_VERSION"), P, g.DECLARED_NEO4J, ENV, {}),
    ("declared NEO4J, container version unseen", declared("NEO4J", neo4j_version=UNKNOWN), P, g.DECLARED_NEO4J, ENV, {}),
    ("declared NEO4J, Docker down", declared("NEO4J", **DOCKER_DOWN), P, g.DECLARED_NEO4J, ENV, {}),
    ("declared NEO4J beside an Embabel graph and a record", declared(
        "NEO4J", recorded="EMBABEL", cli_store=store(CLI_DIR)), P, g.DECLARED_NEO4J, ENV, {"NEO4J_VERSION": VERSION}),
    ("declared NEO4J, a person exported EMBABEL", declared("NEO4J", exported="EMBABEL"), P, g.DECLARED_NEO4J, ENV,
     {"NEO4J_VERSION": VERSION}),
    ("declared EMBABEL, nothing written yet", declared("EMBABEL", neo4j_volume=False), P, g.DECLARED_EMBABEL, ENV,
     {k: v for k, v in embabel_rows().items() if k != "GRAPH_TYPE"}),
    ("declared EMBABEL, the image not here", declared("EMBABEL", image_store=UNKNOWN), P, g.DECLARED_EMBABEL, ENV,
     {k: v for k, v in embabel_rows(kind=None).items() if k != "GRAPH_TYPE"}),
    ("declared EMBABEL, a journal in the server's directory", declared(
        "EMBABEL", server_store=store(SERVER_DIR, "snapshot")), P, g.DECLARED_EMBABEL, ENV,
     {k: v for k, v in embabel_rows(SERVER_DIR, "snapshot").items() if k != "GRAPH_TYPE"}),
    ("declared EMBABEL, every row there", declared("EMBABEL", "VC_EMBABEL_STORE", "VC_EMBABEL_JOURNAL",
                                                   "GRAPH_EMBABEL_SQLITE_PATH", **DOCKER_DOWN),
     L, g.DECLARED_EMBABEL_UNSEEN, ENV, {}),
    ("declared EMBABEL, data volume not read", declared("EMBABEL", **UNREAD), L, g.DECLARED_EMBABEL_UNSEEN, ENV, {}),
    ("declared EMBABEL, Docker down", declared("EMBABEL", **DOCKER_DOWN), L, g.DECLARED_EMBABEL_UNSEEN, ENV, {}),
    ("declared FALKORDB", declared("FALKORDB"), L, g.DECLARED_OTHER, ENV, {}),
    ("declared FALKORDB, Docker down", declared("FALKORDB", **DOCKER_DOWN), L, g.DECLARED_OTHER, ENV, {}),

    # ── setup, creating ──
    ("new install", view(**NEW), P, g.NEW_INSTALL, ENV, embabel_rows()),
    ("new install, image not here", view(**NEW, image_store=UNKNOWN), P, g.NEW_INSTALL, ENV, embabel_rows(kind=None)),
    ("new install, NEO4J exported", view(**NEW, exported="neo4j"), P, g.NEW_INSTALL, ENV,
     neo4j_rows(g.LEGACY_NEO4J_VERSION)),
    ("new install, NEO4J and its version stated", view(**NEW, exported="NEO4J", stated=(("NEO4J_VERSION", "5.26"),)),
     P, g.NEW_INSTALL, ENV, neo4j_rows("5.26")),
    ("new install, store and path stated", view(**NEW, stated=(("VC_EMBABEL_STORE", "snapshot"),
                                                               ("VC_EMBABEL_JOURNAL", "/data/j"))),
     P, g.NEW_INSTALL, ENV, {**embabel_rows(kind="snapshot"), "VC_EMBABEL_JOURNAL": "/data/j"}),
    ("new install, another engine exported", view(**NEW, exported="FALKORDB"), P, g.NEW_INSTALL, ENV,
     {"GRAPH_TYPE": "FALKORDB"}),
    ("new install or not: Docker down", view(**{**NEW, **DOCKER_DOWN}), R, g.NEW_OR_NOT_UNSEEN, NEO, {}),
    ("new install or not: Docker down, NEO4J exported", view(**{**NEW, **DOCKER_DOWN}, exported="NEO4J"),
     R, g.NEW_OR_NOT_UNSEEN, NEO, {}),
    ("setup, .env deleted, Neo4j volume kept", view(**{**NEW, "neo4j_volume": True}), R, g.NOT_STARTING, NEO, {}),
    ("setup, .env deleted, Embabel graph kept", view(**{**NEW, "data_volume": True}, cli_store=store(CLI_DIR)),
     P, g.STORE_ON_VOLUME, ENV, embabel_rows()),

    # ── the data volume could not be read ──
    ("data unread, no Neo4j volume", view(neo4j_volume=False, **UNREAD), L, g.UNSEEN_NO_NEO4J, ENV, {}),
    ("data unread, a Neo4j volume", view(**UNREAD), R, g.UNSEEN, NEO, {}),
    ("Docker down", view(**DOCKER_DOWN), R, g.UNSEEN, NEO, {}),
    ("Docker down, at the start, the image able to move", view(**DOCKER_DOWN, **START, image_moves=True),
     R, g.UNSEEN, NEO, {}),
    ("data unread, old release", view(**UNREAD, release_predates_move=True), R, g.UNSEEN, NEO, {}),
    ("Docker down, old release", view(**DOCKER_DOWN, release_predates_move=True), R, g.UNSEEN, NEO, {}),

    # ── the server's record ──
    ("graph.env EMBABEL, its graph moved, the Neo4j volume left", view(recorded="EMBABEL",
                                                                       server_store=store(SERVER_DIR)),
     P, g.RECORDED, ENV, embabel_rows(SERVER_DIR)),
    ("graph.env EMBABEL, nothing written yet", view(recorded="EMBABEL"), P, g.RECORDED, ENV, embabel_rows()),
    ("graph.env, both stores, the CLI's newer", view(recorded="EMBABEL", cli_store=store(CLI_DIR, written=5000),
                                                     server_store=store(SERVER_DIR)),
     P, g.RECORDED, ENV, embabel_rows(SERVER_DIR)),
    ("graph.env NEO4J", view(recorded="NEO4J"), P, g.RECORDED, ENV, neo4j_rows()),
    ("graph.env EMBABEL, at the start", view(recorded="EMBABEL", **START, image_moves=True),
     P, g.RECORDED, ENV, embabel_rows()),

    # ── a graph on the data volume ──
    ("SQLite in /data/graph", view(cli_store=store(CLI_DIR)), P, g.STORE_ON_VOLUME, ENV, embabel_rows()),
    ("a journal in the server's directory", view(server_store=store(SERVER_DIR, "snapshot")),
     P, g.STORE_ON_VOLUME, ENV, embabel_rows(SERVER_DIR, "snapshot")),
    ("both, the server's newer", view(cli_store=store(CLI_DIR), server_store=store(SERVER_DIR, "snapshot", written=5000)),
     P, g.STORE_ON_VOLUME, ENV, embabel_rows(SERVER_DIR, "snapshot")),
    ("both, the CLI's newer", view(cli_store=store(CLI_DIR, written=5000), server_store=store(SERVER_DIR)),
     P, g.STORE_ON_VOLUME, ENV, embabel_rows()),
    ("both, a tie", view(cli_store=store(CLI_DIR, written=3000), server_store=store(SERVER_DIR, written=3000)),
     P, g.STORE_ON_VOLUME, ENV, embabel_rows()),
    ("a store, the image not here", view(cli_store=store(CLI_DIR, "snapshot"), image_store=UNKNOWN),
     P, g.STORE_ON_VOLUME, ENV, embabel_rows(kind="snapshot")),
    ("a store, at the start of a server that can move", view(cli_store=store(CLI_DIR), **START, image_moves=True),
     P, g.STORE_ON_VOLUME, ENV, embabel_rows()),
    ("an unverified copy in /data/graph is no graph", view(cli_store=store(CLI_DIR, verified=False)),
     R, g.NOT_STARTING, NEO, {}),
    ("an unfinished server move is no graph", view(server_store=store(SERVER_DIR, verified=False)),
     R, g.NOT_STARTING, NEO, {}),
    ("an unverified server move, a verified CLI graph", view(cli_store=store(CLI_DIR),
                                                             server_store=store(SERVER_DIR, verified=False, written=9000)),
     P, g.STORE_ON_VOLUME, ENV, embabel_rows()),
    ("an unverified copy, no Neo4j", view(cli_store=store(CLI_DIR, verified=False), neo4j_volume=False),
     P, g.NO_NEO4J, ENV, embabel_rows()),

    # ── nothing in either engine ──
    ("no graph, no Neo4j volume", view(neo4j_volume=False), P, g.NO_NEO4J, ENV, embabel_rows()),
    ("no volumes at all, Docker up", view(data_volume=False, neo4j_volume=False), P, g.NO_NEO4J, ENV, embabel_rows()),
    ("no graph, no Neo4j, the image not here", view(neo4j_volume=False, image_store=UNKNOWN),
     P, g.NO_NEO4J, ENV, embabel_rows(kind=None)),
    ("data read, the Neo4j volume not seen", view(neo4j_volume=UNKNOWN), R, g.NEO4J_UNSEEN, NEO, {}),
    ("data read, the Neo4j volume not seen, at the start", view(neo4j_volume=UNKNOWN, **START, image_moves=True),
     R, g.NEO4J_UNSEEN, NEO, {}),

    # ── an undeclared Neo4j graph ──
    ("old release", view(release_predates_move=True), P, g.OLD_RELEASE, ENV, neo4j_rows()),
    ("old release, container version unseen", view(release_predates_move=True, neo4j_version=UNKNOWN),
     P, g.OLD_RELEASE, ENV, neo4j_rows(None)),
    ("old release, at the start", view(release_predates_move=True, **START, image_moves=UNKNOWN),
     P, g.OLD_RELEASE, ENV, neo4j_rows()),
    ("old release, a person exported EMBABEL", view(release_predates_move=True, exported="EMBABEL"),
     P, g.OLD_RELEASE, ENV, neo4j_rows()),
    ("a verb, stream release", view(), R, g.NOT_STARTING, NEO, {}),
    ("a verb, new release", view(release_predates_move=False), R, g.NOT_STARTING, NEO, {}),
    ("a verb, the image able to move", view(image_moves=True), R, g.NOT_STARTING, NEO, {}),
    ("a verb, the run's own NEO4J handed down", view(run_engine="NEO4J"), R, g.NOT_STARTING, NEO, {}),
    ("the start, GRAPH_TYPE exported", view(**START, exported="NEO4J", image_moves=True), R, g.EXPORTED, NEO, {}),
    ("the start, GRAPH_TYPE exported blank", view(**START, exported="", image_moves=True), R, g.EXPORTED, NEO, {}),
    ("the start, an old image", view(**START, image_moves=False), P, g.OLD_IMAGE, ENV, neo4j_rows()),
    ("the start, an old image, container version unseen", view(**START, image_moves=False, neo4j_version=UNKNOWN),
     P, g.OLD_IMAGE, ENV, neo4j_rows(None)),
    ("the start, the image not asked", view(**START), R, g.IMAGE_UNSEEN, NEO, {}),
    ("the start, the image not asked, new release", view(**START, release_predates_move=False),
     R, g.IMAGE_UNSEEN, NEO, {}),
    ("the start, a server that can move", view(**START, image_moves=True), M, g.MOVE_IT, NEO, {}),
    ("the start, can move, the run's own NEO4J handed down", view(**START, image_moves=True, run_engine="NEO4J"),
     M, g.MOVE_IT, NEO, {}),
    ("the start, can move, new release", view(**START, image_moves=True, release_predates_move=False),
     M, g.MOVE_IT, NEO, {}),
    ("setup re-run on a Neo4j install, at its start", view(creating=True, **START, image_moves=True),
     M, g.MOVE_IT, NEO, {}),
]


def forbidden(*_args, **_kwargs):
    raise AssertionError("decide() did I/O")


hit = set()
with patch.object(builtins, "open", forbidden), patch.object(os.path, "exists", forbidden), \
        patch.object(os, "listdir", forbidden), patch.object(subprocess, "run", forbidden), \
        patch.object(dockerlib, "_docker", forbidden), patch.dict(os.environ, {}, clear=True):
    for name, seen, kind, rule, run, rows in TABLE:
        try:
            got = g.decide(seen)
        except Exception as e:  # noqa: BLE001 — a row that raises is a failed row, reported with the rest
            check(False, f"{name}: raised {e!r}")
            continue
        hit.add(got.rule)
        check((got.kind, got.rule, got.run) == (kind, rule, run),
              f"{name}: {got.kind}/{got.rule!r}/{got.run}, not {kind}/{rule!r}/{run}")
        check(dict(got.rows) == rows, f"{name}: writes {dict(got.rows)}, not {rows}")
        check(got.kind != P or got.engine, f"{name}: a pin with no engine")
        check(got.writes == (rule != g.NO_INSTANCE), f"{name}: writes={got.writes}")
        # The governing rule, whatever the row: nothing written is ever a guess over an unseen Neo4j volume.
        if got.rows and not seen.declared and seen.neo4j_volume is UNKNOWN:
            check(False, f"{name}: pinned {dict(got.rows)} with the Neo4j volume unseen")
        check(got.new_install == (rule in (g.NEW_INSTALL, g.NEW_OR_NOT_UNSEEN)),
              f"{name}: new_install {got.new_install}")

# Every row of decide() is in the table above.
check(hit == set(g.RULES), f"rows of decide() the table never reaches: {sorted(set(g.RULES) - hit)}")
check(len(set(g.RULES)) == len(g.RULES), "two rows of decide() share a name")

# EVERY UNKNOWN, ALONE: put into an install that would otherwise pin, it never produces a pin that the known
# answer would not — the unknown either waits (no row) or moves the answer to RUN_NEO4J / LEAVE.
FACTS = ("docker", "data_volume", "neo4j_volume", "recorded", "cli_store", "server_store", "release_predates_move",
         "image_moves", "image_store", "neo4j_version")
STARTS = [view(**START, image_moves=True), view(neo4j_volume=False), view(cli_store=store(CLI_DIR)),
          view(recorded="EMBABEL"), view(release_predates_move=True), view(**START, image_moves=False),
          declared("NEO4J"), declared("EMBABEL"), view(**NEW)]
for start in STARTS:
    known = g.decide(start)
    for fact in FACTS:
        unseen = dataclasses.replace(start, **{fact: UNKNOWN})
        if fact in ("recorded", "cli_store", "server_store", "data_volume", "docker"):
            unseen = dataclasses.replace(unseen, **UNREAD)  # one probe reads all three; none is unseen alone
        got = g.decide(unseen)
        wrote, would = dict(got.rows), dict(known.rows)
        check(all(would.get(k) == v for k, v in wrote.items()),
              f"{known.rule} with {fact} unseen wrote {wrote}, which the known answer {would} does not")
        check(got.kind != g.MOVE or known.kind == g.MOVE, f"{known.rule} with {fact} unseen moves the graph")
# ...and every pair of them.
for start in STARTS:
    known = g.decide(start)
    for i, a in enumerate(FACTS):
        for b in FACTS[i + 1:]:
            got = g.decide(dataclasses.replace(start, **{a: UNKNOWN, b: UNKNOWN}))
            wrote, would = dict(got.rows), dict(known.rows)
            check(all(would.get(k) == v for k, v in wrote.items()) and (got.kind != g.MOVE or known.kind == g.MOVE),
                  f"{known.rule} with {a} and {b} unseen: {got.kind} {wrote}")

# UNKNOWN is never read as "no".
for use in (lambda: bool(UNKNOWN), lambda: not UNKNOWN, lambda: UNKNOWN and 1):
    try:
        use()
        check(False, "UNKNOWN was given a truth value")
    except TypeError:
        pass
check(UNKNOWN is g._Unknown() and repr(UNKNOWN) == "UNKNOWN", "UNKNOWN is not one value")

# The image is pulled before deciding for a declared Embabel install whose store only the image can answer.
check(g.waits_on_image(declared("EMBABEL", image_store=UNKNOWN)), "a declared Embabel store waiting on no image")
# ...and for an undeclared Neo4j graph at a start whose image could not be asked: a pinned release `up` has not
# pulled yet, which left the move a whole start behind.
check(g.waits_on_image(view(**START)), "an undeclared Neo4j graph's move waiting on no image")
check(not g.waits_on_image(view(**START, image_moves=True)) and not g.waits_on_image(view(**START, image_moves=False)),
      "pulled for a move the image already answered")
for name, seen in (("a store on the volume", declared("EMBABEL", image_store=UNKNOWN, cli_store=store(CLI_DIR))),
                   ("the store row written", declared("EMBABEL", "VC_EMBABEL_STORE", image_store=UNKNOWN)),
                   ("the image here", declared("EMBABEL")), ("undeclared", view(image_store=UNKNOWN)),
                   ("data unread", declared("EMBABEL", image_store=UNKNOWN, **UNREAD))):
    check(not g.waits_on_image(seen), f"pulled for {name}")

if failures:
    print("\n".join("FAIL " + f for f in failures))
    sys.exit(1)
print(f"ok — {len(TABLE)} rows: what is seen decides, and what is not seen is never pinned")
