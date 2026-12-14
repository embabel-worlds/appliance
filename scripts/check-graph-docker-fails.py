#!/usr/bin/env python3
"""Docker failing, every way it fails, never becomes a known answer in the engine decision; and a healthy
Docker gets every install where it is going within one start.

WHY THIS EXISTS. One class of bug came back through every review of the graph move: a Docker call that did
not answer read as an answer — a timeout as "no volume", an unlisted container as "no container", docker's
own exit code as cat's "no such file", and each became a pin over somebody's graph. check-graph-decide.py
holds decide() to the rule for each UNKNOWN; this holds graphview.gather() to producing UNKNOWN in the
first place. It runs the real gather against a fake Docker that answers as a healthy one would for an
install on disk, then makes each call it made fail — a timeout, the daemon down, permission denied, exit
125 — one at a time, in pairs and all at once, and checks that:
  - every fact decide() reads is the healthy answer or UNKNOWN, never another known value;
  - decide() then pins nothing the healthy answer would not have pinned, and moves only where it would.

And the other side: with Docker healthy, one start (pin_install, then pin_before_start, as `upgrade` and
`up` from stopped run them) leaves every install pinned — EMBABEL, moved or found, or NEO4J where the
server cannot move it — never on Neo4j for this run only, waiting for a start that decides no differently.

What is real: gather, decide, the pins, the probe script (run by `sh` against a scratch tree standing in
for /data), the jar and profile readers. What is fake: the docker and compose processes, and the move.

    python3 scripts/check-graph-docker-fails.py
"""
import contextlib
import dataclasses
import io
import itertools
import os
import struct
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from embabel_setup import dockerlib, graphdecide as g, graphmigrate, graphstores, graphview, pins, settings, versions  # noqa: E402
from embabel_setup.graphdecide import UNKNOWN  # noqa: E402

failures = []


def check(ok: bool, message: str) -> None:
    if not ok:
        failures.append(message)


DATA, NEO = "embabel_assistant_data", "embabel_appliance_neo4j_data"
IMAGE = "ghcr.io/x/worlds:stable"
PROFILE_MOVES = "graph:\n  startup-move:\n    enabled: true\n"
NO_PROFILE = f"cat: {graphview.APPLIANCE_PROFILE}: No such file or directory\n"

# How a Docker call fails. A timeout is None from _docker and _run_in; the rest are what the docker CLI prints.
FAILS = {
    "timeout": None,
    "daemon down": (1, "Cannot connect to the Docker daemon at unix:///var/run/docker.sock. "
                       "Is the docker daemon running?\n"),
    # Docker Desktop not started: exit 1 like cat's own "not there", and "no such file" in the text too.
    "socket missing": (1, "failed to connect to the docker API at unix:///Users/me/.docker/run/docker.sock; check if "
                          "the path is correct and if the daemon is running: dial unix /Users/me/.docker/run/docker.sock: "
                          "connect: no such file or directory\n"),
    "permission denied": (1, "permission denied while trying to connect to the Docker daemon socket at "
                             "unix:///var/run/docker.sock: connect: permission denied\n"),
    "exit 125": (125, "docker: Error response from daemon: failed to create task.\n"),
}


@dataclasses.dataclass
class World:
    """One install on disk, and what a healthy Docker says about it."""
    env: str | None = "EMBABEL_PORT_BASE=11042\n"
    volumes: tuple = (DATA, NEO)
    cli: dict | None = None
    server: dict | None = None
    graph_env: str | None = None
    neo4j_image: str | None = "neo4j:2026.04-community"
    worlds_running: bool = False
    image_here: bool = True
    moves: bool = True
    sqlite_jar: bool = True
    pullable: bool = True
    environ: dict = dataclasses.field(default_factory=dict)


def tree(root, w: World):
    for directory, files in (("graph", w.cli), (".embabel/graph", w.server)):
        for name, mtime in (files or {}).items():
            path = os.path.join(root, directory, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path, "w").close()
            os.utime(path, (mtime, mtime))
    if w.graph_env is not None:
        path = os.path.join(root, "embabel/assistant/admin/graph.env")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(w.graph_env)


def jar_directory(sqlite: bool) -> bytes:
    return b"BOOT-INF/lib/spring-core.jar" + (b"BOOT-INF/lib/sqlite-jdbc-3.46.jar" if sqlite else b"")


class FakeDocker:
    """A healthy Docker for [world], except for the calls named in [failing], which fail as [how]."""

    def __init__(self, world: World, data_root: str, failing=(), how=None):
        self.w, self.root, self.failing, self.how = world, data_root, set(failing), how
        self.seen, self.unexpected = [], []
        self.image_id = "sha256:one"

    def _answer(self, key, argv, code, out="", err=""):
        self.seen.append(key)
        if key in self.failing:
            if self.how is None:
                return None
            fail_code, fail_err = self.how
            return subprocess.CompletedProcess(argv, fail_code, b"" if isinstance(out, bytes) else "", fail_err)
        return subprocess.CompletedProcess(argv, code, out, err)

    def docker(self, *argv, **_kwargs):
        w = self.w
        if argv[:2] == ("volume", "inspect"):
            key = argv[2].rpartition(settings.compose_project() + "_")[2]
            there = key in w.volumes
            return self._answer(f"volume {key}", argv, 0 if there else 1, "[{}]" if there else "[]",
                                "" if there else f"Error response from daemon: get {argv[2]}: no such volume")
        if argv[:1] == ("info",):
            return self._answer("info", argv, 0, "27.0.1\n")
        if argv[:1] == ("run",) and "sh" in argv:
            script = argv[-1].replace("/data", self.root)
            run = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
            return self._answer("probe", argv, run.returncode, run.stdout.replace(self.root, "/data"), run.stderr)
        if argv[:2] == ("image", "inspect"):
            return self._answer("image inspect", argv, 0 if w.image_here else 1,
                                self.image_id + "\n" if w.image_here else "",
                                "" if w.image_here else f"Error: No such image: {argv[2]}")
        if argv[:1] == ("ps",):
            service = next(a for a in argv if a.startswith("label=com.docker.compose.service=")).rpartition("=")[2]
            name = {"neo4j": "embabel-neo4j-1" if w.neo4j_image else "",
                    "worlds": "embabel-worlds-1" if w.worlds_running else ""}.get(service, "")
            return self._answer(f"ps {service}", argv, 0, name + "\n" if name else "")
        if argv[:1] == ("inspect",):
            image = w.neo4j_image if argv[1] == "embabel-neo4j-1" else IMAGE
            return self._answer(f"inspect {argv[1]}", argv, 0, image + "\n")
        self.unexpected.append(argv)
        return None

    def run_in(self, target, is_container, *args, binary=False):
        w = self.w
        if args[0] == "cat":
            return self._answer("cat profile", list(args), 0 if w.moves else 1,
                                PROFILE_MOVES if w.moves else "", "" if w.moves else NO_PROFILE)
        directory = jar_directory(w.sqlite_jar)
        if args[0] == "sh":
            tail = directory + b"PK\x05\x06" + b"\0" * 8 + struct.pack("<II", len(directory), 0) + b"\0\0"
            return self._answer("jar tail", list(args), 0, tail)
        if args[0] == "dd":
            return self._answer("jar read", list(args), 0, directory)
        self.unexpected.append(args)
        return None

    def compose(self, mode, *argv, **_kwargs):
        if argv[:1] == ("config",):
            return self._answer("compose config", list(argv), 0, '{"services": {"worlds": {"image": "%s"}}}' % IMAGE)
        if argv[:1] == ("pull",):
            if self.w.pullable:
                self.w.image_here = True
                self.image_id = "sha256:pulled"
            return subprocess.CompletedProcess(argv, 0 if self.w.pullable else 1, "", "")
        return subprocess.CompletedProcess(argv, 0, "", "")


@contextlib.contextmanager
def installed(w: World, failing=(), how=None):
    with tempfile.TemporaryDirectory() as checkout, tempfile.TemporaryDirectory() as data:
        tree(data, w)
        if w.env is not None:
            with open(os.path.join(checkout, ".env"), "w") as f:
                f.write(w.env)
        fake = FakeDocker(w, data, failing, how)
        clean = {k: v for k, v in os.environ.items()
                 if k not in {p.key for p in pins.PINS} | {"EMBABEL_RELEASE", "EMBABEL_VERSION", graphview.RUN_ENGINE_MARK}}
        with patch.object(settings, "APPLIANCE_DIR", checkout), \
                patch.dict(os.environ, {**clean, **w.environ}, clear=True), \
                patch.object(dockerlib, "_docker", side_effect=fake.docker), \
                patch.object(versions, "_docker", side_effect=fake.docker), \
                patch.object(dockerlib, "_compose", side_effect=fake.compose), \
                patch.object(versions, "_compose", side_effect=fake.compose), \
                patch.object(versions, "_run_in", side_effect=fake.run_in):
            settings.use_instance(settings.DEFAULT_INSTANCE)
            graphview._image_moves_graphs.cache_clear()
            yield checkout, fake


# The facts decide() reads, and what each looks like unseen. `docker` is not one: no rule reads it.
FACTS = ("data_volume", "neo4j_volume", "recorded", "cli_store", "server_store", "release_predates_move",
         "image_moves", "image_store", "neo4j_version")

SQLITE = {"graph.sqlite": 1000}
RELEASED = "EMBABEL_PORT_BASE=11042\nEMBABEL_RELEASE=0.4.5\n"
WORLDS = {
    "undeclared Neo4j graph": World(),
    "undeclared Neo4j graph, image cannot move it": World(moves=False),
    "undeclared Neo4j graph, release 0.4.3": World(env="EMBABEL_PORT_BASE=11042\nEMBABEL_RELEASE=0.4.3\n"),
    "undeclared Neo4j graph, release 0.4.5": World(env=RELEASED),
    "undeclared Neo4j graph, no Neo4j container": World(neo4j_image=None),
    "undeclared, the server moved it": World(server=SQLITE, graph_env="GRAPH_TYPE=EMBABEL\n"),
    "undeclared, a graph in /data/graph": World(cli=SQLITE),
    "undeclared, a graph in /data/graph, app running": World(cli=SQLITE, worlds_running=True),
    "undeclared, data volume only": World(volumes=(DATA,), neo4j_image=None),
    "undeclared, data volume only, journal image": World(volumes=(DATA,), neo4j_image=None, sqlite_jar=False),
    "undeclared, never started": World(volumes=(), neo4j_image=None),
    "new install": World(env=None, volumes=(), neo4j_image=None),
    "setup, .env deleted beside a Neo4j volume": World(env=None),
    "declared NEO4J, version missing": World(env="GRAPH_TYPE=NEO4J\n"),
    "declared NEO4J, no container": World(env="GRAPH_TYPE=NEO4J\n", neo4j_image=None),
    "declared EMBABEL, store missing": World(env="GRAPH_TYPE=EMBABEL\n", volumes=(DATA,), neo4j_image=None),
    "declared EMBABEL, store missing, app running": World(env="GRAPH_TYPE=EMBABEL\n", volumes=(DATA,),
                                                          neo4j_image=None, worlds_running=True),
}


def look(w, starting, failing=(), how=None):
    with installed(dataclasses.replace(w), failing, how) as (_checkout, fake):
        view = graphview.gather(creating=w.env is None, starting=starting)
        check(not fake.unexpected, f"gather made a call this check does not know: {fake.unexpected}")
        return view, g.decide(view), list(dict.fromkeys(fake.seen))


def agrees(name, healthy_view, healthy, view, got):
    for fact in FACTS:
        want, have = getattr(healthy_view, fact), getattr(view, fact)
        check(have is UNKNOWN or have == want, f"{name}: {fact} is {have!r} where a healthy Docker says {want!r}")
    rows, would = dict(got.rows), dict(healthy.rows)
    check(all(would.get(k) == v for k, v in rows.items()),
          f"{name}: pinned {rows} where a healthy Docker pins {would} ({got.rule} / {healthy.rule})")
    check(got.kind != g.MOVE or healthy.kind == g.MOVE, f"{name}: moved where a healthy Docker does not ({healthy.rule})")


# ── 1. every Docker call, failing every way ─────────────────────────────────

asked = 0
for (label, w), starting in itertools.product(WORLDS.items(), (None, "worlds")):
    healthy_view, healthy, calls = look(w, starting)
    for how_name, how in FAILS.items():
        sets = [(c,) for c in calls] + [tuple(calls)]
        # And every pair, which is where an answer from one call can stand in for another's.
        sets += list(itertools.combinations(calls, 2))
        for failing in sets:
            view, got, _ = look(w, starting, failing, how)
            asked += 1
            agrees(f"{label}{', starting' if starting else ''}, {how_name} on {' + '.join(failing)}",
                   healthy_view, healthy, view, got)

# ── 2. healthy Docker: one start gets there ─────────────────────────────────


def one_start(w: World):
    """`up` from stopped, or `upgrade`: the verb's pin, then the pin before compose creates the containers."""
    def migrate(move):
        settings.set_env_var("GRAPH_TYPE", "EMBABEL")
        os.environ.pop("GRAPH_TYPE", None)
        w.cli = SQLITE
        tree(data_root, w)
        return {"nodes": 1, "relationships": 0, "labelGroups": 1, "relationshipTypes": 0, "vectors": 0}

    with installed(w) as (checkout, fake), \
            patch.object(graphstores, "start_healthy"), \
            patch.object(graphmigrate, "plan", return_value=graphmigrate.Move("worlds", "sqlite", "neo4j")), \
            patch.object(graphmigrate, "migrate", side_effect=migrate), \
            patch.object(graphmigrate, "summary", return_value=""), \
            contextlib.redirect_stdout(io.StringIO()) as out:
        data_root = fake.root
        pins.pin_install(creating=w.env is None)
        if w.env is None:
            settings.set_env_var("EMBABEL_PORT_BASE", "11042")
        pins.pin_before_start("worlds")
        env = {}
        for line in open(os.path.join(checkout, ".env")).read().splitlines():
            parsed = settings._dotenv_assignment(line)
            if parsed:
                env[parsed[0]] = parsed[1]
        return env, settings.graph_engine(), out.getvalue()


EMBABEL_ROWS = ("GRAPH_TYPE", "VC_EMBABEL_STORE", "VC_EMBABEL_JOURNAL", "GRAPH_EMBABEL_SQLITE_PATH")
NEO4J_ROWS = ("GRAPH_TYPE", "NEO4J_VERSION", "NEO4J_PASSWORD")
# Where one healthy start leaves each install. Not here, on purpose: a GRAPH_TYPE a person exported, which
# steers every run it is exported for and pins nothing (theirs to unset), and a failed move, which is not a
# healthy start and is retried at the next one (check-graph-move.py).
LIVENESS = {
    "undeclared Neo4j graph": "EMBABEL",
    "undeclared Neo4j graph, image cannot move it": "NEO4J",
    "undeclared Neo4j graph, release 0.4.3": "NEO4J",
    "undeclared Neo4j graph, release 0.4.5": "EMBABEL",
    "undeclared Neo4j graph, no Neo4j container": "EMBABEL",
    "undeclared, the server moved it": "EMBABEL",
    "undeclared, a graph in /data/graph": "EMBABEL",
    "undeclared, a graph in /data/graph, app running": "EMBABEL",
    "undeclared, data volume only": "EMBABEL",
    "undeclared, data volume only, journal image": "EMBABEL",
    "undeclared, never started": "EMBABEL",
    "new install": "EMBABEL",
    "setup, .env deleted beside a Neo4j volume": "EMBABEL",
    "declared NEO4J, version missing": "NEO4J",
    "declared NEO4J, no container": "NEO4J",
    "declared EMBABEL, store missing": "EMBABEL",
    "declared EMBABEL, store missing, app running": "EMBABEL",
    # A pinned release whose image this machine has not pulled yet: `up` pulls only floating tags before the
    # start, so the image to ask arrives with compose's own `up`, after the decision.
    "undeclared Neo4j graph, release 0.4.5, image not pulled yet": "EMBABEL",
    "declared EMBABEL, store missing, image not pulled yet": "EMBABEL",
}
WORLDS["undeclared Neo4j graph, release 0.4.5, image not pulled yet"] = World(env=RELEASED, image_here=False)
WORLDS["declared EMBABEL, store missing, image not pulled yet"] = World(
    env="GRAPH_TYPE=EMBABEL\n", volumes=(DATA,), neo4j_image=None, image_here=False)
check(set(LIVENESS) == set(WORLDS), f"a world with no liveness answer: {set(WORLDS) ^ set(LIVENESS)}")

for label, want in LIVENESS.items():
    env, runs, said = one_start(dataclasses.replace(WORLDS[label]))
    rows = EMBABEL_ROWS if want == "EMBABEL" else NEO4J_ROWS
    check(env.get("GRAPH_TYPE") == want and all(env.get(k) for k in rows),
          f"{label}: one healthy start left GRAPH_TYPE={env.get('GRAPH_TYPE')!r}, rows {sorted(env)}; want {want}")
    check(runs == want, f"{label}: after one healthy start the run composes {runs!r}, not {want}")
    # A second start changes nothing: what one start pinned is the answer.
    again, _, _ = one_start(dataclasses.replace(WORLDS[label], env="".join(f"{k}={v}\n" for k, v in env.items())))
    check(again == env, f"{label}: a second start changed what the first pinned: {env} then {again}")

if failures:
    print("\n".join("FAIL " + f for f in failures[:60]))
    if len(failures) > 60:
        print(f"... and {len(failures) - 60} more")
    sys.exit(1)
print(f"ok — {asked} failed looks agree with a healthy Docker or say UNKNOWN; "
      f"{len(LIVENESS)} installs get there within one healthy start")
