"""What an install runs on, written into its .env so a release cannot change it.

WHY. Some defaults choose something with data or a provider behind it: which graph
engine holds the world, where its store lives, which model made the vectors in it,
which Neo4j wrote its files, where model calls go. Change one of those defaults in a
release and every install that never stated it moves with it — onto an empty graph
behind a login that works, onto vectors of a width the index was not built for, onto
somebody else's endpoint. Nothing fails at the moment it happens. So none of them may
rest on a default: each is written down, once, and after that only a person changes it.

ONE TABLE, PINNED. Each row is a key, when it means anything for this install, the
value an install that predates the row has been running on, the value a new install
gets, and why it is pinned. A later migration is a new `new` value, or a new row.

A `legacy` VALUE IS READ, NOT ASSUMED, and the compose fallback matches what a new
install gets. `embabel upgrade` runs the CLI that was installed against the compose
files it has just pulled, so for that one run an install that was never pinned is
composed from the fallbacks. That used to mean every fallback had to go on naming what
old installs ran on — which made NEO4J the graph fallback for good, and so made Neo4j
the thing an unstated install silently got.

NO DEFAULT NAMES NEO4J ANY MORE. An install runs Neo4j only by holding a Neo4j graph,
which [_legacy_engine] reads off the volumes rather than assuming, so the pin is right
for an old install without the fallback having to carry it. The residual case is an
install old enough to predate the GRAPH_TYPE row itself: its own CLI pins nothing, so
that one upgrade run composes `GRAPH_TYPE=EMBABEL` over a Neo4j graph and comes up
empty until it is pinned. Stopping that for good wants the SERVER to refuse an empty
Embabel graph while a Neo4j volume is attached, which is not this file's to do.

A new choice goes in `new`, which only setup writes, for an install it is creating.
scripts/check-graph-engine.py holds each fallback to its row.

WHEN. pin_install runs at the top of every CLI verb and every setup run (see
cli.resolve_instance and setup.main), so the first run of a CLI that has a row is the
run that pins it, before anything starts a container. Idempotent: a key that has a
line in .env — even an empty one — is somebody's answer and is never rewritten.

NOT PINNED, on purpose, because nothing stored or provided moves when they change:
image versions that are meant to move with the checkout over data they do not own
(the server, the console, docling, the sandbox), memory and pool sizing, ports, the
server's Bolt and SQL doors (surfaces over the world, on loopback, behind the same
sign-in — on for every install, which is the decision), phone-home (off unless .env
says so, and a decision rather than a default), the MCP mode and role fallback, fsync
posture, metric retention.
"""

from __future__ import annotations
import os
import sys
from dataclasses import dataclass
from typing import Callable

from .settings import (
    GRAPH_TYPE_VAR, UNPINNED_ENGINE, canonical_engine, configured_mode, env_file, env_file_assigns, env_file_value,
    env_path, set_env_var, shown_setting, volume_exists, volume_name,
)

# The volumes whose presence says this instance has run before, whatever its .env says.
INSTALL_VOLUMES = ("embabel_assistant_data", "embabel_appliance_neo4j_data")
# Where the Embabel engine keeps its graph: the data volume the worlds are on.
EMBABEL_JOURNAL = "/data/graph/memory.journal"
EMBABEL_SQLITE = "/data/graph/graph.sqlite"
# The Neo4j every install that predates NEO4J_VERSION was composed with. infra.yml's
# fallback says the same, and must go on saying it — see the header.
LEGACY_NEO4J_VERSION = "2026.06-community"


@dataclass(frozen=True)
class Pin:
    key: str
    # Whether the key means anything for this install. Read after the rows above it are
    # written, so a row can depend on the engine.
    applies: Callable[[], bool]
    # What an install that predates this row runs on. None: cannot tell on this run —
    # write nothing, and ask again next time.
    legacy: Callable[[], str | None]
    # What a new install gets — a value, or how to find one (None: not yet known). The
    # environment's value wins: that is a stated choice.
    new: str | Callable[[], str | None]
    why: str


def _always() -> bool:
    return True


def _on(engine: str) -> Callable[[], bool]:
    """The engine .env records, not graph_engine(): a GRAPH_TYPE exported for one run
    is not what this install's data is in, and its rows are not this install's."""
    return lambda: (canonical_engine(env_file_value(GRAPH_TYPE_VAR)) or UNPINNED_ENGINE) == engine


def _constant(value: str) -> Callable[[], str]:
    return lambda: value


def _legacy_engine() -> str | None:
    """Which graph an install that predates GRAPH_TYPE is actually holding — READ, never
    assumed. Nothing defaults to Neo4j any more: an install gets it only by holding a
    Neo4j graph, and the engines do not share data, so assuming the wrong one hands
    somebody an empty world.

    The data volume answers first. Both engines have one, so its presence says nothing
    on its own; an Embabel journal or SQLite file inside it does. Only when that volume
    holds no Embabel graph does the Neo4j volume get to answer, and an instance with
    neither is new, which is Embabel. None: the helper could not look this run — write
    nothing and ask again, which is why pin_before_start asks after the pull.
    """
    on_disk = _embabel_store_on_disk()
    if on_disk is None:
        return None
    if on_disk is not False:
        return "EMBABEL"
    return "NEO4J" if volume_exists("embabel_appliance_neo4j_data") else "EMBABEL"


def _embabel_store() -> str | None:
    """Which store this install's Embabel graph is in, or should start in. None: not yet known.

    The data decides first. The server's default store moved from its own journal file
    to SQLite, with no migration between them, so a graph already written is pinned to
    the store that wrote it — SQLite's file, or the journal.

    With nothing written yet, the SERVER decides, because the store has to be one the
    image can open: a server without the SQLite store ignores the setting and journals,
    and pinning `sqlite` over that journal would strand it on the upgrade that brings
    SQLite. So: sqlite if the image carries the SQLite store, snapshot (which reads the
    journal) if it does not, and None while the image is not here to ask — which is why
    pin_before_start asks again, after the pull and before the first boot.
    """
    on_disk = _embabel_store_on_disk()
    if on_disk is None:
        return None
    return on_disk if on_disk is not False else _store_the_server_has()


def _embabel_store_on_disk() -> str | bool | None:
    """The Embabel store this install's data volume already holds: "sqlite", "snapshot",
    False for neither, None when the helper could not look. Separate from [_embabel_store]
    because "which store" and "is there a graph here at all" are different questions, and
    _legacy_engine asks the second one to avoid assuming an engine.
    """
    if not volume_exists("embabel_assistant_data"):
        return False
    # Late: backup imports this module, for restore. alpine, because backup already pins it.
    from .backup import BACKUP_HELPER_IMAGE
    from .dockerlib import _docker
    run = _docker("run", "--rm", "-v", f"{volume_name('embabel_assistant_data')}:/data:ro", BACKUP_HELPER_IMAGE,
                  "sh", "-c", f"ls -a {os.path.dirname(EMBABEL_JOURNAL)} 2>/dev/null; true", timeout=120)
    if run is None or run.returncode != 0:
        return None
    # Late, as above: graphmigrate imports backup.
    from .graphmigrate import UNVERIFIED_COPY, is_set_aside
    found = set(run.stdout.split())
    # A copy `graph migrate` or `embabel import` has not verified is no graph, whatever it holds: its rollback was cut
    # short, and pinning EMBABEL over it hands somebody half of one.
    if UNVERIFIED_COPY in found:
        return False
    # Nor is what this CLI set aside (memory.journal.failed-import-<time>, …): a failed move or import leaves that
    # beside a graph that is somewhere else.
    found = {name for name in found if not is_set_aside(name)}
    if os.path.basename(EMBABEL_SQLITE) in found:
        return "sqlite"
    if any(name.startswith(os.path.basename(EMBABEL_JOURNAL)) for name in found):
        return "snapshot"
    return False


# What tells a server that can keep its graph in SQLite: the SQLite driver, which arrived
# in its jar with the store setting itself. Not the store module (graph-rdbms): builds
# shipped that before the setting existed, ignored VC_EMBABEL_STORE, and journalled.
SQLITE_STORE_MARKER = "BOOT-INF/lib/sqlite-jdbc-"


def _store_the_server_has() -> str | None:
    """sqlite if the image this install runs carries the SQLite store, else snapshot;
    None if that image is not on this machine. Never pulls: this runs before setup has
    said anything, and a gigabyte download is not a question."""
    from .dockerlib import _docker
    from .versions import jar_holds, mode_image
    image = mode_image(configured_mode() or "worlds")
    present = _docker("image", "inspect", image, "--format", "{{.Id}}", timeout=15) if image else None
    if not present or present.returncode != 0:
        return None
    held = jar_holds(image, False, SQLITE_STORE_MARKER)
    return None if held is None else ("sqlite" if held else "snapshot")


def _neo4j_version() -> str:
    """The Neo4j this install's container was made from, else what compose would make it from."""
    from .dockerlib import _docker, service_container
    container = service_container("neo4j", stopped=True)
    run = _docker("inspect", container, "--format", "{{.Config.Image}}", timeout=15) if container else None
    image = run.stdout.strip() if run and run.returncode == 0 else ""
    return image.rpartition(":")[2] if image.startswith("neo4j:") else LEGACY_NEO4J_VERSION


PINS = (
    Pin(GRAPH_TYPE_VAR, _always, _legacy_engine, "EMBABEL",
        "which graph holds the world; the engines do not share data, so moving is an empty world"),
    Pin("VC_EMBABEL_STORE", _on("EMBABEL"), _embabel_store, _embabel_store,
        "the Embabel engine's store; the default moved once already, with no migration between them"),
    Pin("VC_EMBABEL_JOURNAL", _on("EMBABEL"), _constant(EMBABEL_JOURNAL), EMBABEL_JOURNAL,
        "where the Embabel engine's journal is, on the data volume; elsewhere is a different graph"),
    Pin("GRAPH_EMBABEL_SQLITE_PATH", _on("EMBABEL"), _constant(EMBABEL_SQLITE), EMBABEL_SQLITE,
        "where the Embabel engine's SQLite file is, on the data volume; elsewhere is a different graph"),
    Pin("NEO4J_VERSION", _on("NEO4J"), _neo4j_version, LEGACY_NEO4J_VERSION,
        "the Neo4j that writes the graph's files; a new one migrates them and an old one cannot read them"),
    Pin("NEO4J_PASSWORD", _on("NEO4J"), _constant("embabel-assistant"), "embabel-assistant",
        "Neo4j keeps its password in its volume; a different default is a graph the server cannot open"),
    Pin("ASSISTANT_EMBEDDING_MODEL", _always, _constant("all-MiniLM-L6-v2"), "all-MiniLM-L6-v2",
        "the model that made the stored vectors; another one re-embeds everything at its own width"),
    Pin("ASSISTANT_DOC_CONVERTER", _always, _constant("docling"), "docling",
        "the service documents are converted by; another one chunks the same file differently"),
    Pin("OLLAMA_BASE_URL", _always, _constant("http://host.docker.internal:11434"),
        "http://host.docker.internal:11434", "where Ollama model calls go"),
    Pin("LMSTUDIO_BASE_URL", _always, _constant("http://host.docker.internal:1234"),
        "http://host.docker.internal:1234", "where LM Studio model calls go"),
    Pin("DOCKER_MODELS_BASE_URL", _always, _constant("http://model-runner.docker.internal/engines/v1"),
        "http://model-runner.docker.internal/engines/v1", "where the local embedding model is served from"),
    Pin("EMBABEL_MONITORING", _always, _constant("false"), "false",
        "whether Prometheus and Grafana run, and so whether their memory is held back from the app"),
)


def install_exists() -> bool:
    """This instance has run before: a .env, or either of its volumes."""
    return os.path.exists(env_path()) or any(volume_exists(key) for key in INSTALL_VOLUMES)


def pin_install(creating: bool) -> dict[str, str]:
    """Write every row this install has no line for. Returns what was written.

    An install that exists gets each row's `legacy` value, because that is what it has
    been running: nothing ever wrote these, so the defaults chose. A value exported in
    the shell does not change that — it still wins for the runs it is exported in, as it
    always did, and is not mistaken for a decision about the data.

    A NEW install is the only one that gets the new choices, and only from setup
    (`creating`), before ensure_port_block writes the first line of its .env: the
    environment's value where one is set, the row's `new` otherwise. Every other entry
    passes creating=False and only pins an install whose .env is there, so a status, a
    doctor or the Me app polling never creates one.

    Docker that cannot answer reads as no volumes. The one install that misjudges is one
    whose .env was deleted while its volumes were kept, on a run where Docker is down —
    and the server refuses to start a stamped world on a store it was not made in.
    """
    exists = os.path.exists(env_path())
    if not exists and not creating:
        return {}
    fresh = creating and not install_exists()
    written = {}
    for pin in PINS:
        if env_file_assigns(pin.key) or not pin.applies():
            continue
        if fresh:
            stated = os.environ.get(pin.key, "").strip()
            value = (canonical_engine(stated) if pin.key == GRAPH_TYPE_VAR else stated) or (
                pin.new() if callable(pin.new) else pin.new)
            note = "chosen when this appliance was created"
        else:
            value = pin.legacy()
            note = "pinned to what this appliance was already running"
        if value is None:
            continue
        set_env_var(pin.key, value, (f"# {pin.key}: {note} — {pin.why}.",))
        written[pin.key] = value
    # SILENT. Each pinned line is written with a comment saying what it is and why it is pinned,
    # so the .env is the record; printing the list as well put engine names, journal paths and
    # model ids in front of someone installing for the first time, none of which they chose or
    # need to know. `embabel version` and the .env answer the question when somebody asks it.
    return written


def pin_before_start(mode: str) -> None:
    """The last chance to pin, right before compose creates the containers.

    The one row that can still be open here is the Embabel engine's store on a new
    install, which waits for the server image to say which store it has — and the image
    may only just have arrived. Pulled here if it has not, because the `up` below would
    pull it anyway, and booting before the store is pinned would let the fallback choose.
    """
    if (canonical_engine(env_file_value(GRAPH_TYPE_VAR)) == "EMBABEL"
            and not env_file_assigns("VC_EMBABEL_STORE") and _store_the_server_has() is None):
        from .core import MODE_SERVICE
        from .dockerlib import _compose
        _compose(mode, "pull", MODE_SERVICE[mode], capture=True)
    pin_install(creating=False)
