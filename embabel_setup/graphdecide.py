"""Which graph engine an install is on, decided from one look at it, with no I/O at all.

WHY ONE PURE FUNCTION. The answer used to be assembled by a dozen helpers, each asking Docker or the
disk for itself, each turning "could not look" into an answer of its own: Docker not running read as
"no Neo4j volume" and pinned EMBABEL over a Neo4j graph; a probe that failed read as a new install;
docker's own exit codes read as an old image. Every fix to that shape uncovered another.
So now: graphview.gather looks, once, and writes down what it saw as an InstallView in which every
fact that can go unseen is three-valued — True, False or UNKNOWN — and decide() reads only that.
UNKNOWN cannot be used as a boolean (it raises), so a reader that forgets it can be unknown fails
the first time it meets one, in scripts/check-graph-decide.py, rather than guessing in the field.

THE GOVERNING RULE. An UNKNOWN that could change the answer never becomes a pin. It gives "run as
Neo4j for this run, pin nothing" — the graph an undeclared install might hold is still there next
time, and nothing is written on top of it — or "leave as is" where .env already says.

THE ANSWERS. PIN an engine (with its rows: Neo4j's version, or the Embabel store and where it is),
MOVE an undeclared Neo4j graph into the engine (then pin EMBABEL, once that verified), RUN_NEO4J
for this run only, LEAVE as is. pins.py acts on them; check-graph-decide.py is the table.
"""

from __future__ import annotations
import os
from dataclasses import dataclass

from .settings import GRAPH_TYPE_VAR, UNPINNED_ENGINE, canonical_engine

NEO4J = "NEO4J"
EMBABEL = "EMBABEL"

# Where the Embabel engine keeps its graph: the data volume the worlds are on. The CLI's layout,
# which setup, the overlays and `graph migrate` all write.
EMBABEL_JOURNAL = "/data/graph/memory.journal"
EMBABEL_SQLITE = "/data/graph/graph.sqlite"
CLI_GRAPH_DIR = os.path.dirname(EMBABEL_JOURNAL)
# The server's own default for the same thing (`${user.home}/.embabel/graph`, home being /data), which is
# where a server that declared no GRAPH_TYPE kept its graph — and where its startup move from Neo4j put
# it (embabel/worlds#5065). The second place a graph can be on the same volume.
SERVER_GRAPH_DIR = "/data/.embabel/graph"
STORE_DIRS = (CLI_GRAPH_DIR, SERVER_GRAPH_DIR)
# The Neo4j every install that predates NEO4J_VERSION was composed with. infra.yml's fallback says the
# same, and must go on saying it — see pins.py's header.
LEGACY_NEO4J_VERSION = "2026.06-community"

STORE_VAR = "VC_EMBABEL_STORE"
JOURNAL_VAR = "VC_EMBABEL_JOURNAL"
SQLITE_VAR = "GRAPH_EMBABEL_SQLITE_PATH"
NEO4J_VERSION_VAR = "NEO4J_VERSION"
# The .env rows decide() answers. The rest of pins.PINS are constants, or a person's.
GRAPH_ROWS = (GRAPH_TYPE_VAR, STORE_VAR, JOURNAL_VAR, SQLITE_VAR, NEO4J_VERSION_VAR)


class _Unknown:
    """Looked, and could not see. Not a value and not falsy: `if fact:` on it raises, so it is never
    quietly read as "no"."""
    __slots__ = ()
    _one = None

    def __new__(cls):
        if cls._one is None:
            cls._one = super().__new__(cls)
        return cls._one

    def __bool__(self):
        raise TypeError("UNKNOWN has no truth value: compare it with `is UNKNOWN`, `is True` or `is False`")

    def __repr__(self):
        return "UNKNOWN"

    def __reduce__(self):
        return (_Unknown, ())


UNKNOWN = _Unknown()


@dataclass(frozen=True)
class Store:
    """A graph on the data volume, in one of STORE_DIRS."""
    directory: str
    kind: str            # sqlite or snapshot
    # False: a copy that has not verified — the CLI's marker beside it, or the server's move report not
    # "verified". Neither the server nor anything here opens one as a graph.
    verified: bool
    written: int         # the newest of its files' modification times, in seconds


@dataclass(frozen=True)
class InstallView:
    """Everything the engine decision reads, as it was at one moment. Facts that can go unseen are True,
    False or UNKNOWN; values that can go unseen are the value, None for "looked: there is none", or UNKNOWN."""
    # The occasion: setup for an instance it may be creating, or the start that may move a graph.
    creating: bool
    starting: bool
    # .env: whether it exists, whether it has a GRAPH_TYPE line and what that names (a blank line is the
    # unpinned engine, as compose reads it), and which of GRAPH_ROWS it already has lines for.
    env_exists: bool
    declared: bool
    declared_engine: str | None
    declared_rows: frozenset
    # GRAPH_TYPE in the environment: a person's (exported), or the one an earlier pin of this run set,
    # recognised by EMBABEL_GRAPH_TYPE_FOR_RUN (graphview.RUN_ENGINE_MARK). Raw, as the environment holds it.
    exported: str | None
    run_engine: str | None
    # GRAPH_ROWS values set in the environment: a new install takes them as stated choices.
    stated: tuple
    # Docker, and what it holds.
    docker: object                 # Fact
    data_volume: object            # Fact
    neo4j_volume: object           # Fact
    data_readable: bool
    recorded: object               # graph.env's GRAPH_TYPE, canonical: str, None, UNKNOWN
    cli_store: object              # Store, None, UNKNOWN
    server_store: object           # Store, None, UNKNOWN
    # The release this install follows, and whether it is one exact build older than the first server
    # that moves a graph (UNKNOWN for a stream, whose name does not say).
    release: str | None
    release_predates_move: object  # Fact
    # The server image: whether it can move a graph off Neo4j (asked only at a start), which Embabel store
    # it carries, and the Neo4j this install's container was made from.
    image_moves: object            # Fact
    image_store: object            # "sqlite", "snapshot", UNKNOWN
    neo4j_version: object          # str, UNKNOWN

    @property
    def environment_engine(self) -> str | None:
        """GRAPH_TYPE as this process's environment carries it, whoever set it."""
        return self.exported if self.exported is not None else self.run_engine

    @property
    def composed_engine(self) -> str:
        """What compose runs for this process: the environment, then .env, then the unpinned engine — as
        settings.graph_engine reads it."""
        return canonical_engine(self.environment_engine) or self.declared_engine or UNPINNED_ENGINE


PIN = "PIN"
MOVE = "MOVE"
RUN_NEO4J = "RUN_NEO4J"
LEAVE = "LEAVE"
# What the run's environment does after: compose Neo4j for this run, compose what .env says (the run's own
# NEO4J taken away), or nothing touched.
RUN_ON_NEO4J = "neo4j"
RUN_FROM_ENV = "env"
RUN_UNCHANGED = "unchanged"


@dataclass(frozen=True)
class Decision:
    kind: str                # PIN, MOVE, RUN_NEO4J, LEAVE
    rule: str                # which row of decide() answered: the table test's key, and what pins says
    run: str                 # RUN_ON_NEO4J, RUN_FROM_ENV, RUN_UNCHANGED
    engine: str | None = None
    # (key, value) for the rows to write, GRAPH_TYPE included, none that .env already has; a value not yet
    # known is left out and asked for again next time.
    rows: tuple = ()
    # A new install: pins' other rows take the new choices rather than what an old install ran on.
    new_install: bool = False
    note: str = ""           # what the GRAPH_TYPE line's comment says, when it is not the usual
    # False: no row of pins.PINS is written at all, the constant ones included — there is no install to write for.
    writes: bool = True

    def row(self, key: str) -> str | None:
        return dict(self.rows).get(key)


# The rows, by name. Each is one `return` in decide(), in this order.
NO_INSTANCE = "no instance"
DECLARED_NEO4J = "declared NEO4J"
DECLARED_EMBABEL = "declared EMBABEL"
DECLARED_EMBABEL_UNSEEN = "declared EMBABEL, data volume not read"
DECLARED_OTHER = "declared, another engine"
NEW_INSTALL = "new install"
NEW_OR_NOT_UNSEEN = "new install or not, Docker not answering"
UNSEEN_NO_NEO4J = "data volume not read, no Neo4j volume"
UNSEEN = "data volume not read"
RECORDED = "the server's record"
STORE_ON_VOLUME = "a graph on the data volume"
NO_NEO4J = "no graph anywhere"
NEO4J_UNSEEN = "Neo4j volume not seen"
OLD_RELEASE = "release from before the move"
NOT_STARTING = "Neo4j graph, waiting for the start"
EXPORTED = "Neo4j graph, GRAPH_TYPE exported"
OLD_IMAGE = "Neo4j graph, image cannot move it"
IMAGE_UNSEEN = "Neo4j graph, image not asked"
MOVE_IT = "Neo4j graph, image can move it"

RULES = (NO_INSTANCE, DECLARED_NEO4J, DECLARED_EMBABEL, DECLARED_EMBABEL_UNSEEN, DECLARED_OTHER, NEW_INSTALL,
         NEW_OR_NOT_UNSEEN, UNSEEN_NO_NEO4J, UNSEEN, RECORDED, STORE_ON_VOLUME, NO_NEO4J, NEO4J_UNSEEN, OLD_RELEASE,
         NOT_STARTING, EXPORTED, OLD_IMAGE, IMAGE_UNSEEN, MOVE_IT)

CANNOT_MOVE_NOTE = "pinned to what this appliance was already running, on a server that cannot move it"


def decide(view: InstallView) -> Decision:
    """The engine decision for [view]. Reads nothing but the view; the rows are tried in order."""
    v = view
    # Nobody to decide for: no .env, and this is not setup creating one. A status or the Me app's poll
    # never creates an install, and there is no run of one to steer.
    if not v.env_exists and not v.creating:
        return Decision(LEAVE, NO_INSTANCE, RUN_UNCHANGED, writes=False)

    # .ENV NAMES AN ENGINE: that is the decision, always, and only a person changes it. What is left is
    # filling in that engine's own rows.
    if v.declared:
        if v.declared_engine == NEO4J:
            # The version comes from the container; unseen, it waits rather than guessing the default.
            return _neo4j(v, DECLARED_NEO4J)
        if v.declared_engine == EMBABEL:
            # Where the store is depends on what the volume holds; unread, its rows wait.
            if not _volume_read(v):
                return Decision(LEAVE, DECLARED_EMBABEL_UNSEEN, RUN_FROM_ENV)
            return _embabel(v, DECLARED_EMBABEL)
        # An engine with no rows of its own here (FalkorDB, say): nothing to fill in.
        return Decision(LEAVE, DECLARED_OTHER, RUN_FROM_ENV)

    # SETUP, CREATING. No .env yet: new only if Docker answered and holds neither volume.
    if v.creating and not v.env_exists:
        if v.data_volume is False and v.neo4j_volume is False:
            # The new choices: what the person exported for setup, else the engine; its rows likewise.
            return _new(v)
        if v.data_volume is UNKNOWN or v.neo4j_volume is UNKNOWN:
            # Docker down: a .env deleted beside a Neo4j volume looks exactly like a new install, and
            # pinning EMBABEL there strands the graph. The next run, with Docker, decides.
            return Decision(RUN_NEO4J, NEW_OR_NOT_UNSEEN, RUN_ON_NEO4J, new_install=_maybe_new(v))
        # A volume is there: an install whose .env was deleted. It is read like any other below.

    # FROM HERE: AN INSTALL THAT EXISTS, WHOSE .ENV NAMES NO ENGINE. What it runs on is READ off its
    # volumes, never assumed: the engines do not share data, and the wrong one is an empty world.
    if not _volume_read(v):
        if v.neo4j_volume is False:
            # No Neo4j to run on and nothing seen to pin: the unpinned engine composes, as it would
            # for any install with no graph yet. The next look pins it.
            return Decision(LEAVE, UNSEEN_NO_NEO4J, RUN_FROM_ENV)
        # A Neo4j volume (or one not seen) beside a volume not read. Nothing is pinned on a guess, and
        # this run composes Neo4j: the Embabel overlay would open an empty engine at /data/graph, and
        # what it wrote there would read as this install's graph at the next look.
        return Decision(RUN_NEO4J, UNSEEN, RUN_ON_NEO4J)

    if v.recorded is not None:
        # graph.env: the server chose for an install that declared nothing — the engine for a new one,
        # and for one whose graph it moved out of Neo4j. After such a move the Neo4j volume is still
        # there and /data/graph is empty, which used to read as NEO4J and stranded everything since.
        return _pin(v, RECORDED, v.recorded)

    if chosen_store(v) is not None:
        # A graph in the engine, verified, in either directory: that is what it runs on.
        return _embabel(v, STORE_ON_VOLUME)

    if v.neo4j_volume is False:
        # No graph in either engine: an install that has never written one gets the engine.
        return _embabel(v, NO_NEO4J)
    if v.neo4j_volume is UNKNOWN:
        # The data volume was read but the Neo4j one not seen (Docker went in between): it could hold
        # the graph.
        return Decision(RUN_NEO4J, NEO4J_UNSEEN, RUN_ON_NEO4J)

    # AN UNDECLARED NEO4J GRAPH, and nothing else. Moved, not pinned, wherever the server about to
    # start can move it.
    if v.release_predates_move is True:
        # An exact release older than the first that moves: NEO4J at the first verb, as every install
        # got it before. A stream (UNKNOWN) is not this row: the image itself is asked at the start.
        return _neo4j(v, OLD_RELEASE, engine=NEO4J)
    if not v.starting:
        # A verb. The start decides, after the pull, with the image that will run; until then this run
        # composes the graph where it is.
        return Decision(RUN_NEO4J, NOT_STARTING, RUN_ON_NEO4J)
    if v.exported is not None:
        # A person exported GRAPH_TYPE for this run: theirs to steer, and nothing moves under it.
        return Decision(RUN_NEO4J, EXPORTED, RUN_ON_NEO4J)
    if v.image_moves is False:
        # The image about to run predates the move (stable while it is 0.4.3, say): NEO4J, as before.
        return _neo4j(v, OLD_IMAGE, engine=NEO4J, note=CANNOT_MOVE_NOTE)
    if v.image_moves is UNKNOWN:
        # The image could not be asked. Pinning NEO4J would be for good over a server that may move it;
        # moving onto one that may not would boot an engine with nothing in it. Neo4j for this start.
        return Decision(RUN_NEO4J, IMAGE_UNSEEN, RUN_ON_NEO4J)
    # The image can: the verified move, and EMBABEL only once it verified (pins._move).
    return Decision(MOVE, MOVE_IT, RUN_ON_NEO4J)


def chosen_store(view: InstallView) -> Store | None:
    """The store this install's graph is in, when the volume holds one; with two, ONE, the same one every time.

    Only a verified copy is a graph. Both directories can hold one: the CLI's /data/graph from a run under the
    overlay, the server's own from a run without it — a hand-run compose, or the server's startup move. So:
      - graph.env names the server's directory. The server records a choice only when GRAPH_TYPE was not
        declared, and the overlays that set the path also declare it, so a recorded choice was made — and then
        used — in the server's own default directory.
      - Otherwise the newer: the one something wrote last is the one somebody has been using.
      - A tie is the CLI's, which is where this install's pins have always pointed.
    """
    stores = [s for s in (view.cli_store, view.server_store) if isinstance(s, Store) and s.verified]
    if len(stores) < 2:
        return stores[0] if stores else None
    cli, server = stores
    if view.recorded is not None:
        return server
    return server if server.written > cli.written else cli


def waits_on_image(view: InstallView) -> bool:
    """A row only the server image can answer, and the image could not be asked: pin_before_start pulls it,
    because the `up` that follows would anyway. A declared Embabel install's store — booting before it is
    pinned would let the fallback choose — and an undeclared Neo4j graph's move: `up` pulls only floating
    tags before the start, so on a pinned release not pulled yet the image arrived after the decision, and
    the move waited a whole start for it."""
    store = (view.declared_engine == EMBABEL and STORE_VAR not in view.declared_rows and _volume_read(view)
             and chosen_store(view) is None and view.image_store is UNKNOWN)
    return store or decide(view).rule == IMAGE_UNSEEN


def _volume_read(v: InstallView) -> bool:
    """The data volume read, every fact from it seen: one probe answers all three, and none is used without the rest."""
    return v.data_readable and all(fact is not UNKNOWN for fact in (v.recorded, v.cli_store, v.server_store))


def _pin(v: InstallView, rule: str, engine: str, **kwargs) -> Decision:
    if engine == NEO4J:
        return _neo4j(v, rule, engine=engine, **kwargs)
    if engine == EMBABEL:
        return _embabel(v, rule, engine=engine, **kwargs)
    return Decision(PIN, rule, RUN_FROM_ENV, engine, _rows(v, ((GRAPH_TYPE_VAR, engine),)), **kwargs)


def _neo4j(v: InstallView, rule: str, engine: str = NEO4J, **kwargs) -> Decision:
    version = v.neo4j_version if v.neo4j_version is not UNKNOWN else None
    return Decision(PIN, rule, RUN_FROM_ENV, NEO4J,
                    _rows(v, ((GRAPH_TYPE_VAR, engine), (NEO4J_VERSION_VAR, version))), **kwargs)


def _embabel(v: InstallView, rule: str, engine: str = EMBABEL, **kwargs) -> Decision:
    """The engine, at the store the volume holds — or, with none yet, in the CLI's directory and the store kind
    the image carries (UNKNOWN: that row waits for the image). The data decides first: the server's default
    store moved from its journal to SQLite with no migration between them, so a graph already written is
    pinned to the store that wrote it."""
    store = chosen_store(v)
    directory = store.directory if store else CLI_GRAPH_DIR
    kind = store.kind if store else (v.image_store if v.image_store is not UNKNOWN else None)
    return Decision(PIN, rule, RUN_FROM_ENV, EMBABEL, _rows(v, (
        (GRAPH_TYPE_VAR, engine), (STORE_VAR, kind),
        (JOURNAL_VAR, f"{directory}/{os.path.basename(EMBABEL_JOURNAL)}"),
        (SQLITE_VAR, f"{directory}/{os.path.basename(EMBABEL_SQLITE)}"))), **kwargs)


def _new(v: InstallView) -> Decision:
    stated = dict(v.stated)
    engine = canonical_engine(v.exported) or EMBABEL
    if engine == EMBABEL:
        image = v.image_store if v.image_store is not UNKNOWN else None
        rows = ((STORE_VAR, stated.get(STORE_VAR) or image), (JOURNAL_VAR, stated.get(JOURNAL_VAR) or EMBABEL_JOURNAL),
                (SQLITE_VAR, stated.get(SQLITE_VAR) or EMBABEL_SQLITE))
    elif engine == NEO4J:
        rows = ((NEO4J_VERSION_VAR, stated.get(NEO4J_VERSION_VAR) or LEGACY_NEO4J_VERSION),)
    else:
        rows = ()
    return Decision(PIN, NEW_INSTALL, RUN_FROM_ENV, engine, _rows(v, ((GRAPH_TYPE_VAR, engine), *rows)),
                    new_install=True)


def _maybe_new(v: InstallView) -> bool:
    """For pins' OTHER rows, which have no graph behind them, a Docker that did not answer is still read as a
    new install, as it always was: they differ from an old install's only by what setup was given."""
    return v.data_volume is not True and v.neo4j_volume is not True


def _rows(v: InstallView, rows) -> tuple:
    return tuple((key, value) for key, value in rows if value is not None and key not in v.declared_rows)
