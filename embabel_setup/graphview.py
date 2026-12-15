"""One look at an install, for the engine decision: the only code that asks Docker or the disk for it.

gather() reads .env, the environment, the volumes, the data volume's graph directories and graph.env,
the release, and the server image, and writes it all down as a graphdecide.InstallView. Whatever it
could not see is UNKNOWN — never False, never "none there" — and decide() takes it from there.

A QUESTION IS ASKED ONLY WHERE AN ANSWER COULD BE USED. pin_install runs at every verb, and an install
whose .env already says everything has nothing for Docker to answer; one helper container per verb
was a second or two each. What is not asked is UNKNOWN, and decide() never reaches it: each guard
below names the rows that would.
"""

from __future__ import annotations
import dataclasses
import functools
import json
import os

from .core import SetupError
from .graphdecide import (
    EMBABEL, GRAPH_ROWS, LEGACY_NEO4J_VERSION, NEO4J, NEO4J_VERSION_VAR, SERVER_GRAPH_DIR, STORE_DIRS, STORE_VAR,
    UNKNOWN, InstallView, Store, chosen_store,
)
from .ownfiles import UNVERIFIED_COPY, is_set_aside
from .settings import (
    GRAPH_TYPE_VAR, UNPINNED_ENGINE, canonical_engine, configured_mode, env_file_assigns, env_file_value, env_path,
    volume_name,
)

DATA_VOLUME = "embabel_assistant_data"
NEO4J_VOLUME = "embabel_appliance_neo4j_data"
# The volumes whose presence says this instance has run before, whatever its .env says.
INSTALL_VOLUMES = (DATA_VOLUME, NEO4J_VOLUME)
# The server's record of the graph type it chose for an install that declared none. A GRAPH_TYPE in .env
# outranks it, for the server and here.
GRAPH_CHOICE_FILE = "/data/embabel/assistant/admin/graph.env"
# What the server's move left beside the store: running, then verified or failed.
MOVE_REPORT = "graph-move.json"
# The first release whose server moves an undeclared install off Neo4j, and whose import carries a world's
# store identity with its graph (embabel/worlds#5065). Below its first candidate a release certainly cannot;
# at or above it, or on a stream, the image itself is asked (_server_moves_graphs).
FIRST_MOVING_RELEASE = "0.4.5-rc.1"
# Where the image says it can: the appliance profile switches the startup move on. Not in the jar, so
# jar_holds cannot see it; the profile is the line that turns the move on, so it is the capability itself.
APPLIANCE_PROFILE = "/app/config/application-appliance.yml"
STARTUP_MOVE_MARKER = "startup-move:"
# What tells a server that can keep its graph in SQLite: the SQLite driver, which arrived in its jar with
# the store setting itself. Not the store module (graph-rdbms): builds shipped that before the setting
# existed, ignored VC_EMBABEL_STORE, and journalled.
SQLITE_STORE_MARKER = "BOOT-INF/lib/sqlite-jdbc-"
# Says the GRAPH_TYPE in the environment is the one an earlier pin of this run set, not a person's — an
# exported GRAPH_TYPE is theirs, and stays theirs. In the ENVIRONMENT, not a module global, because
# `embabel up` hands off to setup.py as a child process: a global does not cross, so the child took the
# run's own NEO4J for a person's, never moved the graph, and the move happened only at `upgrade`.
RUN_ENGINE_MARK = "EMBABEL_GRAPH_TYPE_FOR_RUN"


def gather(*, creating: bool = False, starting: str | None = None, everything: bool = False) -> InstallView:
    """The install as it is now. [starting] is the mode about to start: only then is the image asked whether it
    can move a graph. [everything] asks Docker even where .env already says it all (`graph migrate` reads
    the Neo4j volume through this)."""
    env_exists = os.path.exists(env_path())
    declared = env_file_assigns(GRAPH_TYPE_VAR)
    declared_engine = (canonical_engine(env_file_value(GRAPH_TYPE_VAR)) or UNPINNED_ENGINE) if declared else None
    declared_rows = frozenset(key for key in GRAPH_ROWS if env_file_assigns(key))
    exported, run_engine = _environment_engine()
    stated = tuple((key, os.environ[key].strip()) for key in GRAPH_ROWS if os.environ.get(key, "").strip())
    release, predates = _release()

    # Docker is asked when a row could come from it: an undeclared engine, or a declared one missing its own rows —
    # and only for an install there is to decide for (decide's "no instance" reads none of it).
    missing = {NEO4J: {NEO4J_VERSION_VAR}, EMBABEL: set(GRAPH_ROWS[1:4])}.get(declared_engine, set()) - declared_rows
    look = everything or ((env_exists or creating) and (not declared or bool(missing)))
    docker = data = neo4j = UNKNOWN
    seen = UNKNOWN
    if look:
        data, neo4j = _volume_seen(DATA_VOLUME), _volume_seen(NEO4J_VOLUME)
        # A Docker that is not running is no look at all: taken for "no volumes", a Neo4j install was pinned
        # EMBABEL by a plain status.
        docker = True if data is True or neo4j is True else _docker_answers()
        if docker is not True:
            data = neo4j = UNKNOWN
        seen = _read_data_volume() if data is True else ((None, None, None) if data is False else UNKNOWN)
    recorded, cli_store, server_store = (UNKNOWN,) * 3 if seen is UNKNOWN else seen

    view = InstallView(
        creating=creating, starting=starting is not None, env_exists=env_exists, declared=declared,
        declared_engine=declared_engine, declared_rows=declared_rows, exported=exported, run_engine=run_engine,
        stated=stated, docker=docker, data_volume=data, neo4j_volume=neo4j, data_readable=seen is not UNKNOWN,
        recorded=recorded, cli_store=cli_store, server_store=server_store, release=release,
        release_predates_move=predates, image_moves=UNKNOWN, image_store=UNKNOWN, neo4j_version=UNKNOWN)

    # The image's store kind: for the Embabel store row, when no graph on the volume answers it — on an install that
    # is, or is about to be, an Embabel one. Not for an undeclared Neo4j graph waiting for its move, which reaches no
    # row that reads it: two helper containers at every verb.
    image_store = UNKNOWN
    if (STORE_VAR not in declared_rows and view.data_readable and chosen_store(view) is None
            and (declared_engine == EMBABEL or (declared_engine is None
                                                and (view.recorded == EMBABEL or neo4j is False)))):
        image_store = _store_the_server_has() or UNKNOWN
    # The Neo4j container's version: for NEO4J_VERSION, on an install that is, or may become, a Neo4j one.
    neo4j_version = UNKNOWN
    if docker is True and NEO4J_VERSION_VAR not in declared_rows and declared_engine in (None, NEO4J):
        neo4j_version = _neo4j_version()
    # Whether the image can move the graph: only at a start, for an undeclared Neo4j graph on a release that
    # does not certainly predate the move — the only rows of decide() that read it.
    image_moves = UNKNOWN
    if starting is not None and not declared and neo4j is True and predates is not True:
        from .versions import composed_image
        image = composed_image(starting)
        moves = _server_moves_graphs(image) if image else None
        image_moves = UNKNOWN if moves is None else moves
    return dataclasses.replace(view, image_store=image_store, neo4j_version=neo4j_version, image_moves=image_moves)


def _environment_engine() -> tuple[str | None, str | None]:
    """(a person's GRAPH_TYPE, the run's own): the environment's GRAPH_TYPE is the run's only while the mark says
    the same value — a person who exported another one since is a person."""
    value = os.environ.get(GRAPH_TYPE_VAR)
    if value is None:
        return None, None
    return (None, value) if os.environ.get(RUN_ENGINE_MARK) == value else (value, None)


def _volume_seen(key: str):
    """True, False when Docker said "no such volume", UNKNOWN for any other answer or none. Not
    settings.volume_exists, which reads a timeout or a refusal as absent: with Docker answering `info` a
    moment later, a Neo4j volume that did not answer was "no Neo4j", and EMBABEL was pinned over its graph."""
    from .dockerlib import _docker
    run = _docker("volume", "inspect", volume_name(key), timeout=15)
    if run is not None and run.returncode == 0:
        return True
    return False if run is not None and "no such volume" in (run.stderr or "").lower() else UNKNOWN


def _docker_answers() -> bool:
    from .dockerlib import _docker
    alive = _docker("info", "--format", "{{.ServerVersion}}", timeout=20)
    return alive is not None and alive.returncode == 0


def _release() -> tuple[str | None, object]:
    """The release this install follows, and whether it is one exact build older than the first that moves a
    graph. A stream (stable, beta…) or a main build cannot be told from its name: UNKNOWN, and the image is
    asked at the start instead."""
    from .release import effective_tag, semantic
    try:
        tag = effective_tag()
    except SetupError:
        return None, UNKNOWN
    version = semantic(tag)
    if version is None:
        return tag, UNKNOWN
    return tag, version < semantic(FIRST_MOVING_RELEASE)


# ONE LOOK, both directories, graph.env and the move report: a helper container per question cost a
# second or two each. The lines are tagged so one parse reads them all.
_PROBE = (
    "for d in " + " ".join(STORE_DIRS) + "; do for f in \"$d\"/*; do [ -f \"$f\" ] && "
    "printf 'file\\t%s\\t%s\\n' \"$f\" \"$(stat -c %Y \"$f\")\"; done; done; "
    f"[ -f {GRAPH_CHOICE_FILE} ] && awk '{{print \"env\\t\" $0}}' {GRAPH_CHOICE_FILE}; "
    f"[ -f {SERVER_GRAPH_DIR}/{MOVE_REPORT} ] && awk 'BEGIN{{printf \"report\\t\"}} {{printf \"%s\", $0}} END{{print \"\"}}' "
    f"{SERVER_GRAPH_DIR}/{MOVE_REPORT}; true"
)
_SQLITE, _JOURNAL = "graph.sqlite", "memory.journal"


def _read_data_volume():
    """(graph.env's GRAPH_TYPE, the store in /data/graph, the store in the server's directory) — each None where
    there is none — or UNKNOWN when the helper could not look."""
    # Late: backup imports pins, which imports this. alpine, because backup already pins it.
    from .backup import BACKUP_HELPER_IMAGE
    from .dockerlib import _docker
    run = _docker("run", "--rm", "-v", f"{volume_name(DATA_VOLUME)}:/data:ro", BACKUP_HELPER_IMAGE,
                  "sh", "-c", _PROBE, timeout=120)
    if run is None or run.returncode != 0:
        return UNKNOWN
    files, recorded, report = {}, {}, None
    for line in run.stdout.splitlines():
        tag, _, rest = line.partition("\t")
        if tag == "file":
            path, _, mtime = rest.rpartition("\t")
            files.setdefault(os.path.dirname(path), {})[os.path.basename(path)] = int(mtime or 0)
        elif tag == "env":
            parsed = _properties_line(rest)
            if parsed:
                recorded[parsed[0]] = parsed[1]
        elif tag == "report":
            try:
                report = json.loads(rest)
            except ValueError:
                report = {}
    stores = []
    for directory in STORE_DIRS:
        held = files.get(directory, {})
        # Not what this CLI set aside (memory.journal.failed-migrate-<time>, …): a failed move leaves that beside
        # a graph still in Neo4j, and taking it for a store pinned EMBABEL over an empty engine.
        journal = [n for n in held if n.startswith(_JOURNAL) and not is_set_aside(n)]
        if _SQLITE not in held and not journal:
            stores.append(None)
            continue
        names = [_SQLITE] if _SQLITE in held else journal
        # A copy that has not verified is not a graph — the CLI's marker beside it, or a server move whose report
        # is not "verified": the server never opens it, and sets it aside at its next start.
        verified = UNVERIFIED_COPY not in held and not (
            directory == SERVER_GRAPH_DIR and report is not None and (report or {}).get("status") != "verified")
        stores.append(Store(directory, "sqlite" if _SQLITE in held else "snapshot", verified,
                            max(held[n] for n in names + journal if n in held)))
    return canonical_engine(recorded.get(GRAPH_TYPE_VAR)), stores[0], stores[1]


def _properties_line(line: str) -> tuple[str, str] | None:
    """One line of graph.env, which the server writes as Java properties: `key=value`, no quoting."""
    line = line.strip()
    if not line or line.startswith(("#", "!")) or "=" not in line:
        return None
    key, _, value = line.partition("=")
    return key.strip(), value.strip()


def _server_moves_graphs(image: str) -> bool | None:
    """Whether [image] is a server that moves a graph off Neo4j (embabel/worlds#5065): its appliance profile switches
    the move on. None when the image is not on this machine to ask. Never pulls, like _store_the_server_has."""
    from .dockerlib import _docker
    present = _docker("image", "inspect", image, "--format", "{{.Id}}", timeout=15)
    if not present or present.returncode != 0 or not present.stdout.strip():
        return None
    # Remembered by the image's ID, not its tag: a pull in the same run (upgrade) moves the tag to another image,
    # and what the old one said, "cannot move", pinned NEO4J for good over one that can.
    return _image_moves_graphs(present.stdout.strip())


@functools.lru_cache(maxsize=8)
def _image_moves_graphs(image: str) -> bool | None:
    from .versions import _run_in
    run = _run_in(image, False, "cat", APPLIANCE_PROFILE)
    # cat's own 1, saying the file is not there, is an image with no profile, an old one. Anything else is docker's
    # failure — 125-127, and 1 too: a daemon that is down or refuses the socket exits 1 — and reading that as
    # "cannot move" would pin NEO4J for good over a server that could.
    if run is not None and run.returncode == 1 and "No such file" in (run.stderr or ""):
        return False
    if run is None or run.returncode != 0:
        return None
    return STARTUP_MOVE_MARKER in run.stdout


def _store_the_server_has() -> str | None:
    """sqlite if the image this install runs carries the SQLite store, else snapshot; None if that image is not on
    this machine. Never pulls: this runs before setup has said anything, and a gigabyte download is not a question."""
    from .dockerlib import _docker
    from .versions import jar_holds, mode_image
    image = mode_image(configured_mode() or "worlds")
    present = _docker("image", "inspect", image, "--format", "{{.Id}}", timeout=15) if image else None
    if not present or present.returncode != 0:
        return None
    held = jar_holds(image, False, SQLITE_STORE_MARKER)
    return None if held is None else ("sqlite" if held else "snapshot")


def _neo4j_version():
    """The Neo4j this install's container was made from; with no container, what compose would make it from. UNKNOWN
    when Docker does not list the containers, or a container is there and will not say."""
    from .dockerlib import _docker, service_container
    container = service_container("neo4j", stopped=True, unanswered=UNKNOWN)
    if container is UNKNOWN:
        return UNKNOWN
    if not container:
        return LEGACY_NEO4J_VERSION
    run = _docker("inspect", container, "--format", "{{.Config.Image}}", timeout=15)
    if run is None or run.returncode != 0:
        return UNKNOWN
    image = run.stdout.strip()
    return image.rpartition(":")[2] if image.startswith("neo4j:") else LEGACY_NEO4J_VERSION
