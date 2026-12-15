"""`embabel graph migrate --to embabel|postgres|oracle`: an appliance's knowledge graph moved to
another store, verified value for value, and the appliance switched over — with the store it came
from left exactly as it was, so going back is the old .env and `embabel up`.

TWO KINDS OF MOVE, ONE SHAPE.
  - From Neo4j: the server reads Neo4j over Bolt as its engine opens (GRAPH_EMBABEL_IMPORT_NEO4J_*)
    and writes the graph into whatever store the engine is configured with — SQLite, Postgres or
    Oracle alike, because the import writes through the engine.
  - Between the engine's own stores: the server restores the current store into its heap as a boot
    would, writes it whole into the empty new store with that store's full checkpoint — ids and the
    id counter kept — and compares the new store's rows with the heap and with the old store's rows
    (GRAPH_EMBABEL_IMPORT_STORE_*).
It has to be the server, as its engine opens: the server's own boot writes into its graph — the store
identity each world is stamped with, schema markers, reference data, the users a sign-in checks — so
an engine that had opened empty would already disagree with the graph arriving.

AROUND IT, in order: stops the app (a source server keeps running); keeps the old .env and
secrets.env beside the new; makes the target ready (a SQLite path set aside, never deleted; a bundled
Postgres or Oracle started, with a password generated into secrets.env); writes the new store into
.env; boots the app once with the import switched on and follows it to a verified report; boots it
again without; stops the source server cleanly. Anything short of a verified report, Ctrl-C
included, puts both files back, sets aside or removes what the attempt made, and starts the appliance
on the store it had.

A SQLITE COPY IS MARKED UNVERIFIED. The import boot writes /data/graph/graph.sqlite long before it
verifies, and a rollback can be cut short (Docker gone, a second Ctrl-C) before it sets that copy aside.
So [UNVERIFIED_COPY] goes into /data/graph before anything there is set aside, naming the run and what
was in place, and comes out only once the copy verified, or once a rollback has put back what the run
moved: while it is there, the store probe (graphview) reads the copy beside it as no graph, the
start's move of an undeclared Neo4j install (pins._move) does not begin, and both verbs refuse to start
(refuse_unfinished_copy). `embabel import` shares this, and
records its worlds in the marker too. The rollback and the recovery a refusal prints are one script
(_recovery), every step of it skipped once done, so wherever Docker stops it, it can be run again.
"""

from __future__ import annotations
import datetime
import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field

from . import graphstores as stores
from . import storetables
from .backup import BACKUP_HELPER_IMAGE
from .colour import TICK, dim, warn
from .core import MODE_SERVICE, SetupError
from .dockerlib import _compose, _docker, container_status, service_container
from .ownfiles import (
    BEFORE_IMPORT, BEFORE_MIGRATE, FAILED_IMPORT, FAILED_MIGRATE, STAMP_PATTERN, UNVERIFIED_COPY, UNVERIFIED_COPY_TEMP,
    is_set_aside, kept_settings_path, set_aside_suffix,
)
from .versions import mode_image
from .settings import (
    GRAPH_TYPE_VAR, embabel_command, env_file_value, env_path, set_env_var, volume_name,
)

DATA_VOLUME = "embabel_assistant_data"
GRAPH_DIR = "/data/graph"
NEO4J_REPORT = "neo4j-import.json"
STORE_REPORT = "store-import.json"
# What a SQLite store is on disk; set aside, never deleted, when SQLite is the target.
SQLITE_FILES = ("graph.sqlite", "graph.sqlite-wal", "graph.sqlite-shm", "memory.journal")
NEO4J_VARS = ("GRAPH_EMBABEL_IMPORT_NEO4J_URL", "GRAPH_EMBABEL_IMPORT_NEO4J_USERNAME",
              "GRAPH_EMBABEL_IMPORT_NEO4J_PASSWORD")
STORE_VARS = ("GRAPH_EMBABEL_IMPORT_STORE_KIND", "GRAPH_EMBABEL_IMPORT_STORE_PATH")
# The Neo4j source as the app container reaches it: the compose service, on the project's network.
NEO4J_URL = "bolt://neo4j:7687"
# A server with the importer writes its report within seconds of its engine opening; one that is up
# and answering with no report has no importer, and must not be left running on an empty engine.
NO_REPORT_GRACE_SECONDS = 240
IMPORT_TIMEOUT_SECONDS = 6 * 3600
POLL_SECONDS = 5


class MigrationFailed(SetupError):
    """The migration stopped; the appliance is back on the store it had and the message says why."""


@dataclass
class Move:
    """One migration, decided before anything changes."""
    mode: str
    target: str                       # sqlite, postgres or oracle
    source: str                       # neo4j, or the engine's current store
    url: str | None = None
    username: str | None = None
    counts: dict = field(default_factory=dict)
    neo4j: str | None = None          # the Neo4j container, when that is the source
    neo4j_password: str = ""
    # Where an engine store's files are, read BEFORE the target is written into .env: configuring the
    # target rewrites the journal and SQLite paths to /data/graph, and a graph the server moved into its
    # own directory is somewhere else.
    source_path: str = ""
    # The GRAPH_TYPE this run's environment carried, set aside while .env names the target and put back
    # with the old .env: an exported NEO4J would otherwise outrank the EMBABEL the import boot needs, and
    # an undeclared Neo4j install (pins._set_run) would come back from a rollback on the Embabel overlay.
    run_engine: str | None = None

    @property
    def service(self) -> str:
        return MODE_SERVICE[self.mode]

    @property
    def report(self) -> str:
        return f"{GRAPH_DIR}/{NEO4J_REPORT if self.source == 'neo4j' else STORE_REPORT}"

    def describe(self) -> str:
        source = "Neo4j" if self.source == "neo4j" else f"the engine's {self.source} store"
        where = f" at {self.url}" if self.url else (" (bundled)" if self.target in stores.SERVER_SETTINGS else "")
        return f"from {source} into the engine's {self.target} store{where}"


def plan(mode: str, to: str, url: str | None, username: str | None) -> Move:
    """What `--to` asks of this appliance, refused before anything is touched when it cannot be done.

    From the same look the engine decision takes (graphview.gather): the engine this run composes — the run's own
    NEO4J for an undeclared Neo4j install included — whether a Neo4j volume is there, and the GRAPH_TYPE the
    run's environment carries, which leaves with the old .env and comes back with it (Move.run_engine)."""
    from .graphdecide import UNKNOWN
    from .graphview import gather
    refuse_unfinished_copy()
    target = stores.TARGETS[to]
    view = gather(everything=True)
    engine = view.composed_engine
    if engine == "NEO4J":
        neo4j = service_container("neo4j", stopped=True, unanswered=UNKNOWN)
        if view.neo4j_volume is UNKNOWN or neo4j is UNKNOWN:
            raise SetupError("Docker did not answer, so whether this appliance has a Neo4j graph could not be "
                             "looked at. Nothing was changed.")
        if not neo4j or view.neo4j_volume is not True:
            raise SetupError("No Neo4j graph found for this appliance — is it installed here?")
        if container_status(neo4j) != "running":
            _docker("start", neo4j, timeout=120)
        password = _neo4j_password(neo4j)
        return Move(mode, target, "neo4j", url, username, _neo4j_counts(neo4j, password), neo4j, password,
                    run_engine=view.environment_engine)
    if engine != "EMBABEL":
        raise SetupError(f"This appliance runs {engine}; a graph moves from Neo4j or between the Embabel engine's stores.")
    current = stores.current_store()
    if current == target:
        raise SetupError(f"The engine already keeps its graph in {target} — there is nothing to migrate. "
                         "To move it to another server of the same kind, move it to another store first.")
    return Move(mode, target, current, url, username, source_path=_store_path(current),
                run_engine=view.environment_engine)


def _store_path(store: str) -> str:
    """The file an engine store is read from, as .env says now — before the target rewrites it."""
    from .graphdecide import EMBABEL_JOURNAL, EMBABEL_SQLITE
    return {"sqlite": env_file_value("GRAPH_EMBABEL_SQLITE_PATH") or EMBABEL_SQLITE,
            "snapshot": env_file_value("VC_EMBABEL_JOURNAL") or EMBABEL_JOURNAL}.get(store, "")


def migrate(move: Move) -> dict:
    """Carry out [move]; returns the verified report, or rolls back and raises [MigrationFailed]."""
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    backups = _keep(stamp)
    print("  Stopping the app" + (" — Neo4j stays up as the source." if move.source == "neo4j" else "."))
    _compose(move.mode, "stop", move.service, capture=True)
    created = move.target in stores.SERVER_SETTINGS and not stores.volume_held(move.target)
    tables = None
    unmarking = False
    try:
        _prepare_target(move, stamp)
        tables = _target_tables(move, created)
        report = _import(move)
        _check(report, move)
        if move.target == "sqlite":
            unmarking = True
            _copy_verified()
    except (SetupError, KeyboardInterrupt) as failure:
        # Ctrl-C too: left where it stopped, .env would name a target holding part of a graph, and the next
        # start would open it and write there while the rest stayed in the source.
        left = _roll_back(move, backups, created, tables, stamp if unmarking else None)
        if isinstance(failure, KeyboardInterrupt):
            print(f"  Interrupted; the appliance is back on {move.source}, its graph never changed.{left}")
            raise
        raise MigrationFailed(f"{failure}\n  The appliance is back on {move.source}; its graph was never changed.{left}") from failure
    print(f"  Restarting without the import, on the {move.target} store alone.")
    _compose(move.mode, "up", "-d", move.service, capture=True)
    _stop_source(move)
    report["envBackup"] = backups[0]
    return report


def _keep(stamp: str) -> tuple[str, str | None]:
    """The old .env and secrets.env, kept beside the new ones: they are the way back."""
    env_backup = kept_settings_path(env_path(), stamp)
    shutil.copyfile(env_path(), env_backup)
    secrets_backup = None
    if os.path.exists(stores.secrets_path()):
        secrets_backup = kept_settings_path(stores.secrets_path(), stamp)
        shutil.copyfile(stores.secrets_path(), secrets_backup)
    return env_backup, secrets_backup


def _prepare_target(move: Move, stamp: str) -> None:
    """The target empty and reachable, and .env saying it is the engine's store."""
    if move.target != "sqlite":
        _set_aside([move.report.rsplit("/", 1)[1]], set_aside_suffix(BEFORE_MIGRATE, stamp))
    else:
        _mark_copy([move.report.rsplit("/", 1)[1], *SQLITE_FILES], set_aside_suffix(BEFORE_MIGRATE, stamp))
    if move.source == "neo4j":
        note = ("# Written by `embabel graph migrate`; the Neo4j graph this appliance ran on is still in its "
                "volume, and GRAPH_TYPE=NEO4J goes back to it.",)
        set_env_var(GRAPH_TYPE_VAR, "EMBABEL", note)
    os.environ.pop(GRAPH_TYPE_VAR, None)
    if stores.configure(move.target, move.url, move.username):
        stores.start_bundled(move.mode, move.target)
    if move.source in stores.SERVER_SETTINGS and stores.bundled_service(move.source):
        stores.ensure_running(move.source)


def _import_env(move: Move) -> dict:
    """The settings that switch the import on, for this one compose run."""
    if move.source == "neo4j":
        return dict(zip(NEO4J_VARS, (NEO4J_URL, "neo4j", move.neo4j_password)))
    return dict(zip(STORE_VARS, (move.source, move.source_path or _store_path(move.source))))


def _import(move: Move) -> dict:
    """The one boot that copies: the import switched on for this compose run only, followed to its report."""
    switched = _import_env(move)
    os.environ.update(switched)
    try:
        print("  Starting the app with the import switched on.")
        run = _compose(move.mode, "up", "-d", "--no-deps", "--force-recreate", move.service)
        if run.returncode != 0:
            raise SetupError("docker compose up failed — see the output above.")
    finally:
        for var in switched:
            os.environ.pop(var, None)
    return _follow(move)


def _stop_source(move: Move) -> None:
    """The source stopped cleanly and kept. Neo4j and a bundled server get the time a clean shutdown
    takes: killed at docker's default ten seconds, they recover from their logs on the next start, and
    the graph kept for going back should not need to."""
    if move.neo4j:
        _docker("stop", "--time", "120", move.neo4j, timeout=240)
    elif move.source in stores.SERVER_SETTINGS:
        stores.stop_bundled(move.source)


@dataclass
class _TargetTables:
    """What the target's prefix held before the copy (None: the server could not be asked), and how to ask again."""
    image: str | None
    prefix: str
    before: list[str] | None


def _target_tables(move: Move, created: bool) -> _TargetTables | None:
    """A server store this run did not create, asked what its prefix holds before anything is written there: only a
    prefix that held nothing is dropped if the copy fails (storetables.py). A server this run created goes whole."""
    if move.target not in stores.SERVER_SETTINGS or created:
        return None
    image = mode_image(move.mode)
    prefix = storetables.prefix_of(move.target)
    return _TargetTables(image, prefix, storetables.tables_under(image, move.target, prefix))


def _roll_back(move: Move, backups: tuple[str, str | None], created: bool, tables: _TargetTables | None,
               unmarked: str | None = None) -> str:
    """Back on the source store; returns what to say about the tables the attempt wrote into a server it kept.
    [unmarked]: the run's stamp, when the stop landed as _copy_verified ran."""
    print(f"  {warn('!')} Rolling back to {move.source}.")
    left = ""
    # The old .env goes back however this ends — Docker gone, a second Ctrl-C: left naming the target, the next
    # start would open the half copy. The copy itself stays marked unverified until it is set aside.
    try:
        _compose(move.mode, "stop", move.service, capture=True)
        if move.target == "sqlite":
            # what _prepare_target set aside goes back: a snapshot appliance's own journal is among it
            before = set_aside_suffix(BEFORE_MIGRATE, unmarked) if unmarked else None
            if not _drop_copy(before) and unmarked is not None:
                # Docker gone, or its answer lost: the copy may still be in place with no mark
                left = (f"\n  The copy had verified as the stop came, and Docker did not confirm it was set aside: unless "
                        f"{GRAPH_DIR}/{UNVERIFIED_COPY} or graph.sqlite.{set_aside_suffix(FAILED_MIGRATE, unmarked)} is "
                        f"there, {GRAPH_DIR}/graph.sqlite is that copy and not this appliance's graph, and what was there "
                        f"before is *.{before}.")
        elif created:
            stores.remove_bundled(move.target)
        else:
            # read while .env still names the target, and before a bundled one stops
            if tables is not None:
                left = storetables.after_rollback(tables.image, move.target, tables.prefix, tables.before)
            stores.stop_bundled(move.target)
    finally:
        _put_back(backups)
    if move.run_engine is not None:
        os.environ[GRAPH_TYPE_VAR] = move.run_engine
    _compose(move.mode, "up", "-d", capture=True)
    return left


def _neo4j_password(container: str) -> str:
    """The password the Neo4j container was created with: its NEO4J_AUTH, `neo4j/<password>`."""
    run = _docker("inspect", "-f", "{{range .Config.Env}}{{println .}}{{end}}", container)
    for line in (run.stdout.splitlines() if run and run.returncode == 0 else []):
        if line.startswith("NEO4J_AUTH=neo4j/"):
            return line.split("/", 1)[1]
    return env_file_value("NEO4J_PASSWORD") or "embabel-assistant"


def _cypher(container: str, password: str, statement: str) -> str:
    """One statement through the Neo4j container's own cypher-shell; the password goes by environment."""
    run = subprocess.run(
        ["docker", "exec", "-e", "NEO4J_PASSWORD", container, "cypher-shell", "-u", "neo4j",
         "--format", "plain", statement],
        capture_output=True, text=True, env={**os.environ, "NEO4J_PASSWORD": password}, timeout=600,
    )
    if run.returncode != 0:
        raise SetupError(f"Neo4j did not answer: {(run.stderr or run.stdout).strip()[:300]}")
    return run.stdout.strip().splitlines()[-1]


def _neo4j_counts(container: str, password: str) -> dict:
    return {
        "nodes": int(_cypher(container, password, "MATCH (n) RETURN count(n)")),
        "relationships": int(_cypher(container, password, "MATCH ()-[r]->() RETURN count(r)")),
    }


def _in_data_volume(script: str, timeout: int = 300) -> subprocess.CompletedProcess | None:
    return _docker("run", "--rm", "-v", f"{volume_name(DATA_VOLUME)}:/data", BACKUP_HELPER_IMAGE,
                   "sh", "-c", script, timeout=timeout)


def _set_aside(names: list[str], suffix: str) -> None:
    """Each of [names] on the engine's path moves to `<name>.<suffix>`: nothing anybody might want is
    deleted to make room."""
    _in_data_volume(f'mkdir -p {GRAPH_DIR} && cd {GRAPH_DIR} && {_moves(names, suffix)} true')


def _moves(names, suffix: str) -> str:
    """The shell that moves each of [names] that is there to `<name>.<suffix>`, each step `&&`-chained to the next."""
    # Unquoted: every name is this module's or bundleimport's own.
    return " ".join(f'{{ [ ! -e {f} ] || mv {f} {f}.{suffix}; }} &&' for f in names)


def _mark_copy(names: list[str], suffix: str, worlds: bool = False) -> None:
    """/data/graph marked unverified, then [names] set aside, before an import boot can write a byte there: a copy
    nobody verified never reads as a graph (pins), whatever stops the rollback that would set it aside."""
    from .bundle import WORLD_BASE  # late: bundle imports this module
    from .bundleimport import WORLD_DIRS
    # The marker names the run and what was in place before it, the worlds too for an import ([worlds]): whatever
    # is in place later and was not then is the run's, to set aside (_recovery). It is whole before anything moves
    # (written aside, then renamed), so a stop at any point leaves either no marker and nothing moved, or a marker
    # that tells this appliance's files from the run's.
    held = "".join(f"[ ! -e {f} ] || echo {f}; " for f in SQLITE_FILES) + "".join(
        f"[ ! -e {WORLD_BASE}/{d} ] || echo {d}; " for d in (WORLD_DIRS if worlds else ()))
    run = _in_data_volume(f"mkdir -p {GRAPH_DIR} && cd {GRAPH_DIR} && {{ echo {suffix}; {held}}} > {UNVERIFIED_COPY_TEMP} && "
                          f"mv {UNVERIFIED_COPY_TEMP} {UNVERIFIED_COPY} && {_moves(names, suffix)} true")
    if run is None or run.returncode != 0:
        raise SetupError("The data volume could not be prepared for the copy — is Docker running?")


def _look() -> tuple[list[str], list[str], list[str]] | None | bool:
    """What a marked copy left: the marker's lines, /data/graph's names, and the worlds' (two deep: the shared setup
    is admin/<name>). False with no marker; None when Docker did not answer."""
    from .bundle import WORLD_BASE  # late: bundle imports this module
    run = _in_data_volume(f"cd {GRAPH_DIR} 2>/dev/null && [ -e {UNVERIFIED_COPY} ] || exit 0; "
                          f"cat {UNVERIFIED_COPY}; echo; echo /; ls -a; echo /; "
                          f"cd {WORLD_BASE} 2>/dev/null && find . -maxdepth 2; true")
    if run is None or run.returncode != 0:
        return None
    if not run.stdout.strip():
        return False
    marker, graph, worlds = (("\n" + run.stdout).split("\n/\n") + ["", ""])[:3]
    return marker.split(), graph.split(), [w.removeprefix("./") for w in worlds.split()]


@dataclass
class _Recovery:
    """What putting back a marked copy takes: the script, and what the message names."""
    script: str
    failed: str
    originals: list[str]
    swapped: list[str]
    kept: list[str]


def _recovery(marker: list[str], graph: list[str], worlds: list[str]) -> _Recovery:
    """The script that puts back what the marked run set aside and sets its half copy aside, from what _look read.
    Each step moves one thing and is skipped once done, and the marker goes last, so a run cut short and run again,
    as printed or as a later refusal prints it, ends the same; with the marker gone it does nothing."""
    from .bundle import WORLD_BASE  # late: bundle imports this module
    from .bundleimport import WORLD_DIRS
    run_stamp = re.compile(r"(" + re.escape(BEFORE_MIGRATE) + "|" + re.escape(BEFORE_IMPORT) + r")-(" + STAMP_PATTERN + ")")
    stamped = run_stamp.fullmatch(marker[0]) if marker else None
    # A marker that names no run (emptied, edited): every run after the unfinished one was refused, so the newest
    # stamp set aside is the one it moved; an older one is what an earlier, verified import left behind.
    named = stamped or max(
        (m for n in graph if is_set_aside(n) and (m := run_stamp.search(n))), key=lambda m: m.group(2), default=None)
    before = named.group(0) if named else None
    failed = set_aside_suffix(FAILED_IMPORT if named and named.group(1) == BEFORE_IMPORT else FAILED_MIGRATE,
                              named.group(2) if named else datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    originals = [f for f in SQLITE_FILES if before and f"{f}.{before}" in graph]
    worlds_too = bool(named) and named.group(1) == BEFORE_IMPORT
    swapped = [d for d in WORLD_DIRS if worlds_too and f"{d}.{before}" in worlds]
    # What was in place before the run: as the marker recorded it, and whatever the run set aside (a marker with no
    # record names nothing else). Everything else in place is the run's, set aside, never deleted.
    held = {*(marker[1:] if stamped else ()), *originals, *swapped}

    # Unquoted, and nothing any shell expands: refuse_unfinished_copy prints this inside double quotes, for bash, zsh,
    # PowerShell and cmd alike.
    def undo(name: str) -> str:
        # The run's: set aside. The appliance's: swapped back only while its set-aside copy is there, so a name the
        # run never moved, or one already put back, stays as it is.
        aside = f"{{ [ ! -e {name} ] || mv {name} {name}.{failed}; }}"
        if name not in held:
            return f"{aside} && "
        return f"{{ [ ! -e {name}.{before} ] || {{ {aside} && mv {name}.{before} {name}; }}; }} && "

    script = (f"cd {GRAPH_DIR} && if [ -e {UNVERIFIED_COPY} ]; then "
              + (f"{{ [ ! -d {WORLD_BASE} ] || {{ cd {WORLD_BASE} && " + "".join(undo(d) for d in WORLD_DIRS)
                 + f"true; }}; }} && cd {GRAPH_DIR} && " if worlds_too else "")
              + "".join(undo(f) for f in SQLITE_FILES) + f"rm {UNVERIFIED_COPY}; fi")
    # What the script puts back; a report set aside with the graph stays aside.
    kept = [f"{GRAPH_DIR}/{f}.{before}" for f in originals] + [f"{WORLD_BASE}/{d}.{before}" for d in swapped]
    return _Recovery(script, failed, originals, swapped, kept)


def refuse_unfinished_copy() -> None:
    """Refused, before anything stops or moves, while /data/graph is still marked from a copy whose rollback was cut
    short. Another run would set that half copy aside as if it were this appliance's graph and, if it failed too, put
    it back as one and take the mark off. The refusal names what the earlier run set aside and the command that puts
    it back. With Docker not answering there is nothing to read, and that is refused too: a run that went on would
    find Docker back by its next step, and set the half copy aside as this appliance's graph."""
    look = _look()
    if look is None:
        raise SetupError(f"Docker did not answer a look at {GRAPH_DIR}, so whether an earlier copy is unfinished there "
                         "is unknown. Nothing was changed — is Docker running?")
    if not look:
        return
    back = _recovery(*look)
    if back.originals or back.swapped:
        what = ("  What it set aside is on the data volume: " + ", ".join(back.kept) + ".\n  To put it back, and the half "
                f"copy aside as *.{back.failed}:")
    else:
        what = (f"  It set no graph aside in {GRAPH_DIR}: this appliance's graph is in the store .env names.\n"
                f"  To set the half copy aside as *.{back.failed}:")
    raise SetupError(
        f"{GRAPH_DIR} holds a copy an earlier `graph migrate` or `embabel import` began and never finished: its "
        f"rollback was cut short, and the copy is still marked unverified ({GRAPH_DIR}/{UNVERIFIED_COPY}). Another "
        f"run would take that half copy for this appliance's graph. Nothing was changed.\n{what}\n"
        f"    {embabel_command('down')}\n"
        f'    docker run --rm -v {volume_name(DATA_VOLUME)}:/data {BACKUP_HELPER_IMAGE} sh -c "{back.script}"\n'
        f"    {embabel_command('up')}\n"
        "  then run this again.")


def _copy_verified() -> None:
    """The marker taken away once the copy verified; until it is, the copy is not the graph."""
    run = _in_data_volume(f"rm -f {GRAPH_DIR}/{UNVERIFIED_COPY}")
    if run is None or run.returncode != 0:
        raise SetupError("The copy verified, but the data volume could not be written to record that.")


def _drop_copy(unmarked: str | None = None) -> bool:
    """A rollback's: the recovery a refused run would print, run now — the copy set aside, what the run set aside put
    back, the worlds too after an import, and the marker removed last. Whether all of it happened. With no marker
    nothing was moved: _mark_copy writes it before it moves anything — unless [unmarked], the run's set-aside suffix
    when the stop landed as _copy_verified ran, which may have taken the marker off a verified copy. Left so, the copy
    reads as the graph (graphview), and an install that declares no engine is pinned EMBABEL over the store .env goes
    back to. So the marker goes back first, naming the run alone: _mark_copy set aside everything that was in place,
    so what is aside under that suffix is the appliance's and the rest the run's, and _recovery reads it so."""
    look = _look()
    if look is False and unmarked is not None:
        run = _in_data_volume(f"cd {GRAPH_DIR} && echo {unmarked} > {UNVERIFIED_COPY_TEMP} && "
                              f"mv {UNVERIFIED_COPY_TEMP} {UNVERIFIED_COPY}")
        look = _look() if run is not None and run.returncode == 0 else None
    if not look:
        return look is False
    run = _in_data_volume(_recovery(*look).script)
    return run is not None and run.returncode == 0


def _put_back(backups: tuple[str, str | None]) -> None:
    """The .env and secrets.env _keep kept, back in place."""
    shutil.copyfile(backups[0], env_path())
    if backups[1]:
        shutil.copyfile(backups[1], stores.secrets_path())


def _report(path: str) -> dict | None:
    run = _in_data_volume(f"cat {path} 2>/dev/null", timeout=60)
    if not run or run.returncode != 0 or not run.stdout.strip():
        return None
    try:
        return json.loads(run.stdout)
    except json.JSONDecodeError:
        return None


def _follow(move: Move) -> dict:
    """Wait for the report to say verified, failed or skipped, printing the server's progress as it goes."""
    started = time.monotonic()
    container = service_container(move.service, stopped=True)
    since = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    seen = 0
    while time.monotonic() - started < IMPORT_TIMEOUT_SECONDS:
        time.sleep(POLL_SECONDS)
        seen = _print_progress(container, since, seen)
        report = _report(move.report)
        if report and report.get("status") in ("verified", "failed", "skipped"):
            return report
        if report is None and time.monotonic() - started > NO_REPORT_GRACE_SECONDS:
            raise SetupError("The server never started an import — this server image has no importer. "
                             f"Run `{embabel_command('upgrade')}`, then migrate again.")
        if container and container_status(container) in ("exited", "dead"):
            raise SetupError(f"The app stopped during the import — see `{embabel_command('logs')}`.")
        # Recreated for this boot, so any restart is the import's process dying: restarted over a half copy, the
        # server refuses at every boot without writing its report again, and the report says "running" for good.
        if container and _restarts(container):
            raise SetupError(f"The app restarted during the import, so the copy did not finish — see "
                             f"`{embabel_command('logs')}`.")
    raise SetupError(f"The import did not finish within {IMPORT_TIMEOUT_SECONDS // 3600} hours.")


def _restarts(container: str) -> int:
    """How many times Docker has restarted [container]; 0 when it cannot say."""
    run = _docker("inspect", "-f", "{{.RestartCount}}", container, timeout=15)
    count = run.stdout.strip() if run and run.returncode == 0 else ""
    return int(count) if count.isdigit() else 0


def _print_progress(container: str | None, since: str, seen: int) -> int:
    if not container:
        return seen
    run = _docker("logs", "--since", since, container, timeout=60)
    lines = [l for l in ((run.stdout or "") + (run.stderr or "")).splitlines() if "[graph-import]" in l] if run else []
    for line in lines[seen:]:
        print("    " + dim(line.split("[graph-import]", 1)[1].strip()))
    return max(seen, len(lines))


def _check(report: dict, move: Move) -> None:
    """The server's verdict, and for Neo4j the CLI's own: the counts Neo4j gave before the copy began."""
    if report.get("status") == "skipped":
        raise SetupError(f"The {move.target} store already holds a graph, so nothing was copied into it. "
                         "Point --url at an empty one, or empty it first.")
    if report.get("status") != "verified":
        groups = report.get("differences") or []
        detail = "; ".join(f"{d['group']}: {d['source']} in the source, {d['target']} copied"
                           + (" (values differ)" if d.get("contentDiffers") else "") for d in groups[:8])
        raise SetupError(f"The import did not verify: {report.get('message') or detail or 'see ' + move.report}")
    if move.source != "neo4j":
        return
    # What the engine does not keep across a restart (its query log) is counted, not copied: the
    # report says how much, and the totals must still come to what Neo4j held.
    skipped_nodes = sum((report.get("notCopied") or {}).values())
    skipped_rels = report.get("relationshipsNotCopied") or 0
    source = move.counts
    if (report.get("nodes", 0) + skipped_nodes != source["nodes"]
            or report.get("relationships", 0) + skipped_rels != source["relationships"]):
        raise SetupError(f"Neo4j held {source['nodes']:,} nodes and {source['relationships']:,} relationships; "
                         f"the import copied {report.get('nodes'):,} and {report.get('relationships'):,}, "
                         f"and left out {skipped_nodes:,} and {skipped_rels:,}.")


def summary(report: dict, move: Move) -> str:
    secs = report.get("seconds") or {}
    took = ", ".join(f"{k} {v:.0f}s" for k, v in secs.items())
    back = (f"set GRAPH_TYPE=NEO4J in {os.path.basename(env_path())}" if move.source == "neo4j"
            else f"put back {os.path.basename(report['envBackup'])} as {os.path.basename(env_path())}")
    return (f"  {TICK} Migrated and verified: {report['nodes']:,} nodes in {report['labelGroups']} label groups, "
            f"{report['relationships']:,} relationships of {report['relationshipTypes']} types, "
            f"{report['vectors']:,} vectors, every value compared ({took}).\n"
            + _not_copied(report) +
            f"    The engine now keeps its graph in {move.target}. The {move.source} graph is stopped and untouched.\n"
            f"    To go back: {back} (the old file is {os.path.basename(report['envBackup'])}), "
            f"then `{embabel_command('up')}`.")


def _not_copied(report: dict) -> str:
    """What was left behind because the engine never keeps it past a restart, said out loud."""
    skipped = report.get("notCopied") or {}
    if not skipped:
        return ""
    groups = ", ".join(f"{count:,} {group.strip(':')}" for group, count in sorted(skipped.items()))
    return (f"    Not copied: {groups} — the engine keeps these only while it runs (its query log is not\n"
            f"    durable), so they stay where they were rather than vanish at the next restart.\n")
