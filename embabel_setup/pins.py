"""What an install runs on, written into its .env so a release cannot change it.

WHY. Some defaults choose something with data or a provider behind it: which graph
engine holds the world, where its store lives, which model made the vectors in it,
which Neo4j wrote its files, where model calls go. Change one of those defaults in a
release and every install that never stated it moves with it — onto an empty graph
behind a login that works, onto vectors of a width the index was not built for, onto
somebody else's endpoint. Nothing fails at the moment it happens. So none of them may
rest on a default: each is written down, once, and after that only a person changes it.

THE GRAPH ROWS ARE DECIDED, NOT LOOKED UP. Which engine, which store and where, which
Neo4j: graphview.gather looks at the install once — under the graph lock when it is
held — graphdecide.decide answers from that alone, and this module acts on the answer.
Whatever could not be seen is UNKNOWN there, and an UNKNOWN that could change the answer
is never pinned. scripts/check-graph-decide.py is that table.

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
which is read off the volumes rather than assumed, so the pin is right for an old
install without the fallback having to carry it.

GRAPH_TYPE HAS NO FALLBACK AT ALL: the compose files name it alone, so a server that
nobody told decides for itself (embabel/worlds#5065) — from its own record, admin/
graph.env on the data volume, or by moving an undeclared Neo4j graph into the engine
once, verified, and recording that. A server from before then takes NEO4J, its own
default. That is what covers the install old enough to predate the GRAPH_TYPE row: its
own CLI pins nothing, and the one upgrade run it makes used to compose EMBABEL over its
Neo4j graph. graph.env is READ here, first, so a move the server made is never pinned
back to NEO4J, and the store pins follow the graph into the server's own directory.

AN UNDECLARED NEO4J GRAPH IS MOVED, NOT PINNED, where the server about to start can
move one: pin_before_start runs the verified `graph migrate --to embabel` and pins
EMBABEL only when that verified. An install already pinned NEO4J stays on Neo4j; a
release from before the move pins NEO4J as before. check-graph-move.py holds all of it.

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
from dataclasses import dataclass
from typing import Callable

from .colour import warn
from .core import SetupError
from .graphdecide import (
    IMAGE_UNSEEN, MOVE, RUN_FROM_ENV, RUN_ON_NEO4J, Decision, InstallView, decide, waits_on_image,
)
from .graphview import INSTALL_VOLUMES, RUN_ENGINE_MARK, gather
from .settings import GRAPH_TYPE_VAR, env_file_assigns, env_path, set_env_var, volume_exists


@dataclass(frozen=True)
class Pin:
    key: str
    # The engine the row belongs to (None: every install). Its rows wait while .env names no engine — Docker
    # could not look, or a Neo4j graph waits for its move — rather than being written for the wrong one.
    engine: str | None
    # What an install that predates this row runs on. DECIDED: graphdecide.decide() answers it, from what the
    # install holds; a row it cannot answer yet waits, and is asked again next time.
    legacy: Callable[[], str | None] | str
    # What a new install gets. The environment's value wins: that is a stated choice. DECIDED: decide() again.
    new: str
    why: str


# The graph rows: decide() reads the install for them, a new one included.
DECIDED = "decided by graphdecide.decide()"


def _constant(value: str) -> Callable[[], str]:
    return lambda: value


PINS = (
    Pin(GRAPH_TYPE_VAR, None, DECIDED, DECIDED,
        "which graph holds the world; the engines do not share data, so moving is an empty world"),
    Pin("VC_EMBABEL_STORE", "EMBABEL", DECIDED, DECIDED,
        "the Embabel engine's store; the default moved once already, with no migration between them"),
    Pin("VC_EMBABEL_JOURNAL", "EMBABEL", DECIDED, DECIDED,
        "where the Embabel engine's journal is, on the data volume; elsewhere is a different graph"),
    Pin("GRAPH_EMBABEL_SQLITE_PATH", "EMBABEL", DECIDED, DECIDED,
        "where the Embabel engine's SQLite file is, on the data volume; elsewhere is a different graph"),
    Pin("NEO4J_VERSION", "NEO4J", DECIDED, DECIDED,
        "the Neo4j that writes the graph's files; a new one migrates them and an old one cannot read them"),
    Pin("NEO4J_PASSWORD", "NEO4J", _constant("embabel-assistant"), "embabel-assistant",
        "Neo4j keeps its password in its volume; a different default is a graph the server cannot open"),
    Pin("ASSISTANT_EMBEDDING_MODEL", None, _constant("all-MiniLM-L6-v2"), "all-MiniLM-L6-v2",
        "the model that made the stored vectors; another one re-embeds everything at its own width"),
    Pin("ASSISTANT_DOC_CONVERTER", None, _constant("docling"), "docling",
        "the service documents are converted by; another one chunks the same file differently"),
    Pin("OLLAMA_BASE_URL", None, _constant("http://host.docker.internal:11434"),
        "http://host.docker.internal:11434", "where Ollama model calls go"),
    Pin("LMSTUDIO_BASE_URL", None, _constant("http://host.docker.internal:1234"),
        "http://host.docker.internal:1234", "where LM Studio model calls go"),
    Pin("DOCKER_MODELS_BASE_URL", None, _constant("http://model-runner.docker.internal/engines/v1"),
        "http://model-runner.docker.internal/engines/v1", "where the local embedding model is served from"),
    Pin("EMBABEL_MONITORING", None, _constant("false"), "false",
        "whether Prometheus and Grafana run, and so whether their memory is held back from the app"),
)

NEW_NOTE = "chosen when this appliance was created"
LEGACY_NOTE = "pinned to what this appliance was already running"


def install_exists() -> bool:
    """This instance has run before: a .env, or either of its volumes."""
    return os.path.exists(env_path()) or any(volume_exists(key) for key in INSTALL_VOLUMES)


def pin_install(creating: bool) -> dict[str, str]:
    """Write every row this install has no line for. Returns what was written.

    An install that exists gets what it has been running: the graph rows as decide() reads them off its
    volumes, the rest each row's `legacy` value, because nothing ever wrote these and the defaults chose. A
    value exported in the shell does not change that — it still wins for the runs it is exported in, as it
    always did, and is not mistaken for a decision about the data.

    A NEW install is the only one that gets the new choices, and only from setup (`creating`), before
    ensure_port_block writes the first line of its .env: the environment's value where one is set, the
    row's `new` otherwise. Every other entry passes creating=False and only pins an install whose .env is
    there, so a status, a doctor or the Me app polling never creates one. Docker not answering is not "no
    volumes": the graph rows wait for it (decide's "new install or not").
    """
    view = gather(creating=creating)
    return _act(view, decide(view))


def pin_before_start(mode: str) -> None:
    """The last chance to pin, right before compose creates the containers.

    The row that can still be open here is the Embabel engine's store on a new install, which waits for
    the server image to say which store it has — and the image may only just have arrived. Pulled here if
    it has not (graphdecide.waits_on_image), because the `up` below would pull it anyway, and booting before
    the store is pinned would let the fallback choose.

    And an undeclared Neo4j install is moved here (decide's MOVE): after the pull, so the image that decides
    is the one about to run, and before anything boots it. Its image is pulled here too when it could not be
    asked: `up` pulls only floating tags first, and a pinned release not pulled yet left the move a start behind.

    All of it under the graph lock (graphlock.py), and looked at only once that is held: a second run that
    waited finds what the first one left — usually a graph already moved and pinned.
    """
    from .graphlock import graph_lock
    with graph_lock("a start or upgrade, which may move the graph out of Neo4j"):
        view = gather(starting=mode)
        if waits_on_image(view):
            from .core import MODE_SERVICE
            from .dockerlib import _compose
            _compose(mode, "pull", MODE_SERVICE[mode], capture=True)
            view = gather(starting=mode)
        _act(view, decide(view), mode)


def _act(view: InstallView, decision: Decision, mode: str | None = None) -> dict[str, str]:
    """Carry out [decision]: the move, then what it leaves; the rows; the run's engine. Returns what was written."""
    if decision.kind == MOVE:
        _set_run(decision.run)
        _move(mode)
        # Looked at again as a verb does: what the move left is pinned, and a move that failed is not tried
        # twice in one start.
        after = gather()
        return _act(after, decide(after))
    if decision.rule == IMAGE_UNSEEN:
        from .settings import embabel_command
        print(f"  {warn('!')} This appliance's graph is in Neo4j, and the server image to start could not be asked "
              "whether it can move it. It stays on Neo4j for this start; the next start asks again "
              f"(`{embabel_command('graph', 'migrate', '--to', 'embabel')}` moves it now).")
    written = {}
    if not decision.writes:
        _set_run(decision.run)
        return written
    engine = view.declared_engine or decision.engine
    decided = dict(decision.rows)
    for pin in PINS:
        if env_file_assigns(pin.key) or (pin.engine is not None and pin.engine != engine):
            continue
        if pin.legacy == DECIDED:
            value = decided.get(pin.key)
        elif decision.new_install:
            value = os.environ.get(pin.key, "").strip() or pin.new
        else:
            value = pin.legacy()
        if value is None:
            continue
        note = NEW_NOTE if decision.new_install else LEGACY_NOTE
        set_env_var(pin.key, value, (f"# {pin.key}: {decision.note if pin.key == GRAPH_TYPE_VAR and decision.note else note}"
                                     f" — {pin.why}.",))
        written[pin.key] = value
    _set_run(decision.run)
    # SILENT. Each pinned line is written with a comment saying what it is and why it is pinned,
    # so the .env is the record; printing the list as well put engine names, journal paths and
    # model ids in front of someone installing for the first time, none of which they chose or
    # need to know. `embabel version` and the .env answer the question when somebody asks it.
    return written


def _set_run(run: str) -> None:
    """The engine this process composes, in the ENVIRONMENT, not .env — nothing is decided by it — and so for
    every compose this process and its children make: the Neo4j the move reads, a restore, a reconcile.

    RUN_ON_NEO4J: the graph is in Neo4j until it is moved, and the unpinned fallback would compose the
    Embabel overlay, which declares GRAPH_TYPE=EMBABEL and opens an empty engine beside it. A GRAPH_TYPE a
    person exported is theirs, and stays.
    RUN_FROM_ENV: the run's own NEO4J taken away once .env answers — after a move, or a restore that brought
    back a .env naming an engine. Left in place it outranks that answer, and a restored Embabel install would
    start on the Neo4j beside it and write there.
    """
    own = GRAPH_TYPE_VAR in os.environ and os.environ.get(RUN_ENGINE_MARK) == os.environ[GRAPH_TYPE_VAR]
    if run == RUN_ON_NEO4J:
        if GRAPH_TYPE_VAR not in os.environ or own:
            os.environ[GRAPH_TYPE_VAR] = os.environ[RUN_ENGINE_MARK] = "NEO4J"
    elif run == RUN_FROM_ENV:
        if own:
            os.environ.pop(GRAPH_TYPE_VAR, None)
        os.environ.pop(RUN_ENGINE_MARK, None)


def _move(mode: str) -> None:
    """An install that declared no engine and whose graph is in Neo4j, moved into the Embabel engine with
    `graph migrate --to embabel` — the server's verified copy. EMBABEL is in .env only once that verified.

    WHY THE CLI AND NOT THE SERVER'S OWN STARTUP MOVE. Both are the same copy (the server's Neo4j import).
    The CLI runs it here because this is the one moment it knows nothing else is running on the graph and it
    can put the install back if the copy fails; and because under the CLI the server never sees an undeclared
    GRAPH_TYPE — the Embabel overlay declares EMBABEL and this run declares NEO4J — so the server's move
    stays the route for a hand-run compose, and the two never both move one graph. A graph the server did
    move has its graph.env, which gather reads, so the CLI does not copy it again.

    ON FAILURE nothing is pinned. `migrate` puts .env and secrets.env back and starts the appliance on Neo4j,
    the Neo4j volume is never written, and this run stays on Neo4j. The next start tries again; NEO4J in .env
    stops it trying.
    """
    from .graphmigrate import migrate, plan, summary
    from .graphstores import start_healthy
    from .settings import embabel_command
    print("  This appliance's graph is in Neo4j and its settings name no engine: moving it into the "
          "Embabel engine, verified, before the first start on this server. A large graph takes a while; "
          "Ctrl-C stops it and puts the appliance back on Neo4j as it was.")
    try:
        # The source has to be up, and answering, for the copy; composed as Neo4j, which is what this run is.
        # From stopped it takes a while to take Bolt connections, and plan counts the graph at once.
        start_healthy(mode, "neo4j", "Neo4j")
        move = plan(mode, "embabel", None, None)
        report = migrate(move)
    except SetupError as failure:
        _set_run(RUN_ON_NEO4J)
        print(f"  {warn('!')} The move did not complete, so this appliance stays on Neo4j, exactly as it was:\n"
              f"    {failure}\n"
              f"    Nothing was pinned: the next `{embabel_command('upgrade')}`, or `{embabel_command('up')}` from "
              f"stopped, tries again; `{embabel_command('graph', 'migrate', '--to', 'embabel')}` tries now.\n"
              f"    To keep Neo4j for good, put GRAPH_TYPE=NEO4J in {env_path()}.")
        return
    _set_run(RUN_FROM_ENV)
    print(summary(report, move))
