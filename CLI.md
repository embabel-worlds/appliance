# The `embabel` command

The appliance as a verb rather than a directory. Everything here was already
possible — as `cd ~/embabel/worlds && ./worlds.py`, `./setup.py --uninstall`,
`docker compose -f docker-compose-worlds.yml ps` — which asks you to remember
where the product lives and which compose file today's mode uses.

It is installed onto your `PATH` by the installer, as a two-line forwarder to the
checkout's own CLI. Updating the checkout updates the command; there is no second
copy to drift.

```bash
curl -fsSL https://raw.githubusercontent.com/embabel-worlds/appliance/main/install.sh | EMBABEL_MODE=worlds sh
```

The `embabel` command goes in `~/.local/bin`. If that is not already on your
`PATH` — it is not, on macOS — the installer adds it to your shell profile in a
marked block that `embabel uninstall` takes back out. New terminals have the
command; for the one you are in, `exec $SHELL`. Set `EMBABEL_BIN_DIR` to choose
the directory yourself, and the installer leaves your profile alone.

---

Typing `embabel` on its own prints status and the verbs worth knowing next.

## The short version

```bash
embabel up            # start it, and finish setup if it has not been set up
embabel status        # what is running, what is still downloading, where to go
embabel doctor        # why it is not working
embabel open          # the console, in your browser
embabel backup        # everything it knows, copied somewhere safe
embabel export x.tar.gz  # graph, worlds and setup in one file another appliance imports
embabel version       # tag, digest, the commit it was built from
embabel release       # stable, beta, nightly or canary — what you follow, and what runs
embabel bugreport     # one folder to attach to an issue, with no secrets in it
embabel sample add …  # fictional records, marked so they can be taken back out
embabel scenario run … # put the world in a named state, for a demo or a repro
embabel sandbox build  # a code-mode sandbox with your own toolchain in it
embabel embeddings use local  # turn document search on
embabel trust add ca.crt  # trust your company's certificate authority
embabel data add app.war --to jars  # a file a realm reads, into the world's data/
embabel realm validate .  # would this realm checkout load? Nothing needs to be running
embabel realm audit .     # how good is its metadata, against realm-spec REALM_QUALITY.md
```

---

## Reference

### `embabel up`

Start the appliance and complete first-run setup. **Safe to run at any time** —
a running mode is reconciled with the compose file rather than started twice, and
a completed setup says so instead of asking again.

| Flag | |
|---|---|
| `--worlds` | the world runtime and its console |
| `--me` | the personal-assistant door |
| `--fresh` | **delete all data first** (asks), then start over |

With neither flag it starts **the mode this machine is already running, or was last
set up as** — recorded as `EMBABEL_MODE` in `.env` the first time. Without that
record, `embabel down` then `embabel up` handed an assistant user a world runtime
on the same graph and said nothing about it. The installer now opens the Worlds
door too, which narrows the gap without closing it: `EMBABEL_MODE=me ... | sh`
installs an assistant, and this has to come back to one. Worlds is the fallback
for a machine that has set up neither.

The first run pulls roughly 0.8 GB before handing the terminal back, then
continues downloading the rest — the code sandbox, metrics, and structured
document conversion — behind you. `embabel status` says what is still arriving.

### `embabel status`

Splits what is running from what is still on its way, because during the first
quarter of an hour "not everything is up" is the normal state and a flat
container list cannot tell that apart from broken.

It ends with every surface of whichever mode is up: for Worlds the console, the
API, the MCP endpoint, the graph browser and dashboards (when monitoring is on); for Me the assistant
itself, its MCP endpoint and the graph.

### `embabel doctor`

Checks the things that have actually gone wrong for somebody, and says what to do
about each. It prints the appliance directory first, because that is what it is
reporting on.

- Docker installed, running, and Compose v2 present
- **Docker Model Runner** — embeddings run locally and need it
- whether this directory has been set up
- whether realm checkouts are linked, and whether that path is one the appliance
  can actually see (a path outside Docker Desktop's file sharing mounts **empty**,
  with nothing in any log to say why)
- stray code-sandbox containers left by a JVM that died without its shutdown hook

### `embabel logs [service]`

The appliance's own log by default; name a compose service for any other.

| Flag | |
|---|---|
| `-f`, `--follow` | follow |
| `--tail N` | lines of history, default 200 |

### `embabel compose [--me|--worlds] <args…>`

`docker compose` for this appliance, run exactly as `embabel up` runs it: its
project, settings file, compose files and overlays, port block, memory limits
and profiles. `embabel compose ps`, `embabel compose --me up -d assistant`.
Use it instead of a bare `docker compose`, which acts on the default appliance
and starts containers with no memory limits.

### `embabel open [what]`

Open a surface in your browser: `console`, `graph`, `dashboards`, `me`. With
nothing named it opens this appliance's front door — the console on Worlds, the
assistant on Me.

### `embabel realms link <directory>`

Point the appliance at the directory your realm checkouts live **in** — the
parent, so adding another realm is a `git clone` rather than a change to any
config.

The path is checked before it is written: one that does not exist, is not
readable, is a realm rather than a directory of realms, or is somewhere Docker
Desktop does not share, is refused with the reason. What it found is printed.

```
  Realm checkouts: /Users/you/dev
  4 realms visible: realm-esg, realm-github, realm-legal, realm-stripe
```

The mount is **read-only, by design**. You edit on the host — where your editor,
your coding agent and your git remote already are — and the appliance only reads.
A world then loads one by path instead of by repo:

```yaml
# config/realms.yml, in the world
- name: esg
  path: /realms/realm-esg
```

One consequence to know rather than discover: a realm's declared npm/wasm build
runs as part of cloning, so it never fires for a local realm. A declarative realm
needs nothing; a realm with a build step must be built on the host first.

### `embabel realms list`

Which realms the appliance can currently see.

### `embabel realm validate <directory> [--with <dir>]... [--json] [--strict] [--host worlds|shinar]`

Would this realm checkout load? The same checks `realm_validate` runs over MCP — `realm.yml`,
types and their parents, joins, producers and the governance their source can honour, views,
rules, apps, the wasm build — answered with **no appliance running**. It runs the validator
that ships in this appliance's own server image (`ghcr.io/embabel/assistant` at the release it
follows, or a legacy `EMBABEL_VERSION` pin) in a throwaway container, so the answer is the one the server you will
install into would give. `realms validate` is the same command.

```
embabel realm validate ~/dev/realm-java-source-code \
    --with ~/dev/realm-code-model --with ~/dev/realm-java-code
```

- `--with` names a realm installed beside it — a dependency whose types it extends, or whose
  types and producers its joins go through. Its types and producers count as installed; it is
  not itself validated. The default world's types are always known, as they are in every
  world. Repeatable.
- `--json` prints the report as JSON; `--strict` fails on warnings as well as errors.
- `--host` names the host the realm is judged for: `worlds` (the default) or `shinar`. Some
  loader rules are one host's policy — Shinar requires every vendored API server to be a single
  https origin on port 443 and every materialised view to name an `outputLabel` — and are
  applied only when judging for that host. Left out, nothing is passed and the validator judges
  for Worlds; an image older than the flag refuses it.
- `--image` validates with another server image, such as a local build.

The checkout and every `--with` directory are mounted read-only; validation builds into a
copy inside the container. Exit status: `0` passes, `1` does not, `2` could not validate
(a directory that does not exist, Docker not running, or an image older than the command).

For a realm repository's CI, the same image runs directly — see realm-spec's README,
"Validating a realm in CI".

### `embabel realm audit <directory> [--json] [--markdown] [--verbose] [--fail-under <score>]`

How good is this realm's metadata? Validation asks whether a realm loads; the audit asks whether a
model can answer from it and the planner can fetch little: the rules of realm-spec
[`REALM_QUALITY.md`](https://github.com/embabel-worlds/realm-spec/blob/main/REALM_QUALITY.md) that
can be checked from the files. A type's first 320 characters, a property with no unit or no listed
values, a producer that declares no `pushdown:` or no cache, paging left at its defaults, a
list-only producer beside a by-id endpoint in its vendored API document, a view param matched
partially without saying so, a view named for one value of several it counts, and fields the host
drops without a word (`unit:` on a property, `ttlSeconds` for a ttl's `seconds`).

```
embabel realm audit ~/dev/realm-odoo              # its score and every finding
embabel realm audit ~/dev                         # every realm checkout in the directory
embabel realm audit . --json --fail-under 80      # for CI
```

Each finding names its rule (`T2`, `R1`, `V3` …) so the standard says why. The score is a
weighted mean over the rules that apply, MUST weighing three times SHOULD, each rule scored by the
share of its declarations that meet it. A directory of checkouts skips working copies: `-fix…`,
spike and draft directories, and a second checkout declaring the same realm as `realm-<name>`. `--markdown` prints the score table [`docs/realm-audit-baseline.md`](docs/realm-audit-baseline.md)
is made from.

A type is scored where it is declared. An entry for a label that a realm named in `requires:`
declares extends that type, and is not asked for the owner's description, identity or property
descriptions; the owner's own declaration is checked instead, found beside the realm (`realm-<name>`,
`<name>`, or a checkout declaring that name) or under `EMBABEL_REALMS_DIR`, and its findings are
printed as the owner's, outside this realm's score. An owner that is not checked out is said in a
`NOTE`, and the extending entry is left unscored rather than passed or failed.

Nothing runs and no image is pulled: the realm is read from its files, YAML the way the host reads
it and `realm.ts` by evaluating it with Node (22.6 or later). Reading YAML needs PyYAML
(`pip install pyyaml`). Exit status: `0` done, `1` a realm scored under `--fail-under`, `2` not a
realm, or one that could not be read.

### `embabel realm import owl|skos|ossie|okf <file-or-url-or-dir> --out <dir> [--name <realm>] [--mode auto|schema|terminology] [--sparql-endpoint <url>] [--data-url-base <url>] [--term-label <Label>] [--ontology <file>] [--mapping <file>] [--jdbc-url <url>]

An ontology as a realm draft, with **no appliance running**. An OWL or RDFS file (Turtle, RDF/XML,
N-Triples or JSON-LD; a path, or an `http(s)` URL) becomes `realm.ts`, DERIVE rule sets under
`rules/`, `ontology/alignment.yml` recording which IRI every name came from, and `IMPORT-REPORT.md`,
in which every class, property and axiom lands as exact, inferred, noted or refused by name. The
contract is realm-spec's `OPEN_STANDARDS.md`; the converter is the one in this appliance's own
server image, beside `realm-validate`, so what it writes is what the server loads.

```
embabel realm import owl retail.ttl --out ./realm-retail --sparql-endpoint http://host.docker.internal:7878/query
embabel realm import owl https://current.geneontology.org/ontology/go-basic.owl --out ./realm-gene-ontology \
    --term-label GoTerm --data-url-base https://raw.githubusercontent.com/me/realm-gene-ontology/main/
embabel realm import owl schemaorg-current-https.ttl --out ./realm-catalogue \
    --root Product --root Offer --root Organization         # a subset of a wide vocabulary
embabel realm validate ./realm-retail
```

- A domain ontology (`--mode schema`, the default for a few dozen classes): classes are types,
  properties are properties and edges, defining axioms are rules. Instances are **not copied**: each
  producer is a SPARQL query keyed by IRI against `--sparql-endpoint`, or a placeholder the report names.
- A vocabulary (`--mode terminology`, the default past a thousand classes): one type whose rows are
  the terms, `IS_A` and the ontology's relationships as edges both ways, served from CSV files under
  the draft's `data/` at `--data-url-base`. The Gene Ontology imports in seconds.
- `owl:imports` are followed, transitively: from `--catalog` (a directory of ontology files, or a
  Protégé `catalog-v001.xml`, which must be the file's own directory) first, then fetched by IRI.
  Terms an ontology reuses from another vocabulary without importing it (PKO names PROV-O and
  Dublin Core terms this way; FIBO names OMG Commons) are defined from that vocabulary's document,
  and only those terms. `--imports catalog` never fetches; `--imports none` reads the file as it is.
  Every document resolved, and every one that was not, is a row in the report.
- A class's restrictions (`Party ⊑ ∃hasName.Name`), which is how FIBO and most Protégé-written OWL
  declare their schema, are read as the edge or property they declare on the class, never as a rule.
- `--root CLASS` (repeatable; a local name or an IRI) imports a subset of a vocabulary too wide to want
  whole: each root, its subclasses and its ancestors, so a Schema.org `Product` is still a `Thing` and
  inherits `name`. An edge whose range falls outside the subset is refused by name with the `--root`
  that would keep it, so the report is the list of what to add. Schema.org whole is a thousand classes
  and imports as a terminology; cut at `Product`, `Offer` and `Organization` it is 207 types.
  `schema:domainIncludes` and Dublin Core's `dcam:domainIncludes` count as domains.
- `skos`: a concept scheme (a Collibra or Atlan glossary, EuroVoc) is always a terminology: one type
  of terms with `BROADER`, `RELATED` and the mapping relations as edges.
- `ossie`: an Apache Ossie semantic model, or its mapping document (which brings the ontology and the
  model it references, from the same directory), or a semantic model with `--ontology` and `--mapping`
  beside it. Datasets are types read by `sql` producers from a datasource the draft declares with a
  placeholder `jdbcUrl` (or `--jdbc-url`); relationships are edges both ways; metrics and `derived_by`
  aggregates become views with SQL's null semantics. `ai_context` lands in `ontology/ai-context.yml`,
  never in a description.
- `okf`: an Open Knowledge Format bundle (Google's context-set format: a directory of Markdown with
  YAML frontmatter, as Knowledge Studio exports). Table concepts with a `# Schema` become types read
  by `sql` producers from the bundle's warehouse (`--jdbc-url`); join references become edges; every
  concept (metric, policy, computation, skill) is a queryable `OkfConcept` record with its trust tier,
  status and links; an Attested Computation is kept verbatim, never rewritten as a view.
- **A large realm is written in the YAML layout.** Past 512 KiB of `realm.ts` (FIBO Business Entities
  is 1.7 MB of it) the draft is `realm.yml` with `types/`, `producers/` and `views/` beside it, which
  the server reads file by file with no evaluation cap. A small realm stays one `realm.ts`.
- **The source travels with the realm.** Whatever was imported is copied, byte for byte, under
  `ontology/source/` (the ontology, each `owl:imports` document, the Ossie files, the bundle), and
  `ontology/SOURCE.md` says what it is: its own title, version, licence and publisher as it declares
  them, the hash and size of each document, the import closure, and the command that regenerates
  the realm. A document over 32 MB is described rather than copied.
- Exit status: `0` done, `1` done with refusals (read the report), `2` could not run.

### `embabel realm export owl|okf <directory> --out <file.ttl | bundle-dir> [--base <iri>]`

A realm checkout as OWL in Turtle: types as classes, properties with domain and range, edges as
object properties, and the rule sets whose bodies OWL can state (a threshold, an existential, an
inverse, a chain) as the axioms they came from. With `ontology/alignment.yml` present, every name
goes out under the IRI it was imported with. `<file>-EXPORT-REPORT.md` names what has no OWL form:
producers, views, verbs. That list is what a realm says that an ontology cannot.

Or as an OKF bundle: each type a concept with a `# Schema` table and its joins, each saved view an
`Attested Computation` whose runtime is the appliance and whose `# Computation` is the Cypher, each
DERIVE rule set a derivation concept, with `index.md`, `log.md`, provenance on every document and
the executor skill the computations point at. Import the directory into Knowledge Studio as a
context set and a Gemini agent finds the realm's views as governed assets.

### `embabel version`

Which appliance this is, in the four layers that can actually differ between
two installs. There is no single number, and printing one would be a lie:

| | |
|---|---|
| **Checkout** | this repo's commit — the pin for everything in files rather than images: the compose files, `setup.py`, the skills |
| **Release** | what the appliance follows — `stable`, `beta`, `nightly`, `canary` or one build — and a legacy `EMBABEL_VERSION` pin, if one outranks it. `embabel release` says more |
| **Server** | the image **tag** as compose resolves it, and the **digest** that tag currently means. A release names a stream, so the tag is a name; the digest is the artifact |
| **Built from** | the commit the server's jar was built from, read out of `git.properties` inside it — with the branch, the subject line, and whether the build carried **uncommitted changes** |
| **Graph** | the Neo4j image and its digest — or, on the Embabel engine, that the graph is inside the server, whose version is its version |

A build from a dirty tree says so, loudly, because its commit names where the
build *started* rather than what is in it. A build old enough to carry only an
abbreviated SHA is marked `(abbreviated only)` rather than printing seven
characters as though they were an answer.

**It does not call the server.** `/actuator/info` carries the same build and git
blocks, but it is authenticated, and the moment anyone needs the version is the
moment the appliance will not boot, is wedged, or is halfway through an upgrade
— when an endpoint answers nothing. This reads the image and the jar instead,
and works with the container stopped (a little slower: it starts a throwaway
container to read from the image).

Reading the jar is cheap despite the jar being ~400MB: the zip index lives at
the end of the file, so it takes the tail, finds one entry's offset, and reads
a couple of hundred bytes.

| Flag | |
|---|---|
| `--json` | the same four layers, as JSON |

`embabel backup` records exactly this in each backup's `manifest.json`, so a
year-old backup can still say what wrote it.

### `embabel sample`

Fictional records, loaded into a live world and removable in one move.

```bash
embabel sample add hubspot-demo      # a name, a file, or gh:owner/repo
embabel sample list                  # what is loaded, and what is mixed with real records
embabel sample remove hubspot-demo   # that set, and nothing else
embabel sample clear                 # everything fake, before somebody sees the screen
```

The appliance marks every node a set loads, so removing it is exact rather than a
best guess at what came from where. **Sample data is the only thing this product
deletes** — removing a realm leaves its records, and so does deleting a world — which
is what makes `remove` and `clear` safe to run without reading anything first.

A bare name resolves only inside the `embabel-worlds` org, the same rule realms follow:
a short name in a mailed instruction must not be squattable. `owner/name` and full URLs
work too, and show whose data you are about to load before you load it.

Sets are JSON: this client is stdlib-only and runs on whatever `python3` you have, and a
YAML dependency would be a package to install before the first command works. A `.yml`
set is read when PyYAML happens to be installed, and says so plainly when it is not.

```json
{ "name": "hubspot-demo", "realm": "hubspot",
  "nodes": [
    {"label": "Company", "id": "acme", "displayName": "Acme Pty",
     "properties": {"website": "https://acme.example", "revenue": 84000}}
  ],
  "edges": [] }
```

`realm` is required. It is how a set refuses to load when the realm that gives its types
meaning is absent, instead of creating records nothing can interpret.

Loading the same set twice merges rather than duplicates, so a set is safe to re-run when
something did not land and there is an audience.

### `embabel sample export`

Records back out, as a set somebody else can load.

```bash
embabel sample export --source hubspot-demo --realm hubspot -o demo.json
embabel sample export --labels Company,Deal --realm hubspot -o case-1174.json
embabel sample export --source hubspot-demo --realm hubspot --with-values -o real.json
```

**Select by `--source` where you can.** `--labels Company` takes every Company in the
world — the three you assembled for a demo and every real account beside them. Shape-only
redaction limits what leaks, not how much noise comes with it, and ten thousand blanked
companies is a useless reproduction. `--source` names exactly what one set loaded, which
is what makes "I fiddled until the demo looked right" capturable.

An export with neither is refused: it would be the whole world.

**Truncation is reported.** A caller who asks for 500 and receives 500 cannot otherwise
tell a complete answer from a cut-off one, and an export that looks finished and is not is
worse than one that failed — somebody sends it and then wonders why the reproduction will
not reproduce.

```
✓ Wrote 1 node(s) to t.json
TRUNCATED: 3 record(s) matched, 1 written.
Narrow it with --source <set>, or raise --limit.
```

**Shape-only by default**: labels, property keys and edges are kept, and the values are
replaced with blanks of the same type — a number stays a number, so a query that sorts or
counts still behaves in whoever's world it lands in. Ids are replaced too, because they
are routinely email addresses.

That default is the point. Most support reproductions need the shape and the query rather
than the content, and the safe choice should not be the one you have to remember to make.
`--with-values` gives the real thing and says so; read that file before sending it
anywhere.

What comes out is exactly what `embabel sample add` takes, so there is no conversion step
between exporting and loading, and therefore none to get wrong.

### `embabel run-view [name]`

Run a saved view by name. Bare, it lists what there is to run and what each one wants
passed.

```
embabel run-view
embabel run-view risky_dependencies --arg minScorecard=4
embabel run-view triage_dependencies --arg policy='no unpatched CVEs' --json | jq '.data'
```

A saved view is a named, parameterised, server-owned query — validated when it was
saved, and cached where it can be. Every typed client generated against an appliance is
a nicer way to make this same call; the shell is the consumer that will never have a
generated client, and it is the one CI, cron and a person at a terminal actually are.

| Flag | |
| --- | --- |
| `--arg NAME=VALUE` | one parameter; repeat for more |
| `--args-json JSON` | all of them as one object. `--arg` wins over it |
| `--json` | the whole result envelope, for a pipe |

Values go up as typed. The appliance coerces each to the parameter's **declared** type
and refuses what it cannot, naming the parameter — so there is no second, disagreeing
copy of that rule here. A parameter listed as `required` declares no default and must be
supplied.

**It reads the envelope before the rows, and so should you.** The verb distinguishes an
honest empty from a failure, because a client that prints `0 rows` for both teaches you
to believe the second one:

- `EMPTY` — the view ran and there is genuinely nothing. Exit 0. This is an answer.
- `SOURCE_UNAVAILABLE` — a backing source could not be reached. Exit 1. **Not** "no data".
- `PARTIAL` — a source capped its result; treat any count as a floor.
- Warnings print above the rows whatever the outcome, because a full-looking table drawn
  from a degraded source is the failure worth catching.

With `--json` the exit code still follows the outcome, so `embabel run-view … --json` is
safe to put in a CI step without parsing what it printed.

Running goes through the appliance's **calling tier** (`/api/v1/views/{name}/invoke`),
which never returns the underlying query and resolves identity from the authenticated
principal alone. Listing uses the admin path, because discovery needs each view's
declared parameters — a question an operator may ask and an application may not.

An intelligence view — one whose body carries an `{ai: {…}}` directive — can take its
steer as an ordinary parameter, so the judgement is yours at the point of calling:

```
embabel run-view triage_dependencies \
  --arg policy='Tolerate unmaintained packages, never an unpatched CVE.'
```

Such a view cannot be materialised (a cache is keyed per user, not per argument tuple),
so every call is a fresh model hop. Expect it to be slow and to cost something.

### `embabel diagram`

The world as an entity-relationship diagram, in Mermaid: every entity with its
typed columns and keys, every view as its own shape, a relationship wherever a
column carries another entity's key, and a mark on every column a model made.

```
embabel diagram                       # prints Mermaid; paste it where Mermaid renders
embabel diagram --out world.mmd       # or write it to a file
embabel diagram --door http://host:15480
```

It is **re-derived from the world's declarations on every read**, so it cannot
rot the way a drawn diagram does, and a diff of two runs is a diff of what
changed in the world. A view appears when it projects an entity's declared key,
dashed, because a view is a reading about that entity rather than a record of
it; a producer-backed label, which has no extent, is listed at the bottom rather
than drawn as a table that would fan out.

The drawing is done by the world-graphql sidecar, the same one that serves the
world as GraphQL, because the catalog it is drawn from lives in the doors rather
than in this installer. `--door` or `EMBABEL_GRAPHQL_DOOR` says where it is;
the default is a sidecar on this machine at port 15480, and the verb says how
to start one when none answers. Your appliance login is forwarded to it, the
way every door forwards a login: `EMBABEL_USER` / `EMBABEL_PASSWORD`, or the
password is asked for.

### `embabel contract generate --view <name>`

Draft an ODCS v3.1 data contract describing what one of your saved views returns.

```
embabel contract generate --view account_health
```

That reads the view's declaration, runs nothing, writes nothing, and prints the contract
for you to read. Three further flags each buy one more step, and none of them is on by
default:

| Flag | What it adds |
|---|---|
| `--sample` | runs the view once, under a row cap, to infer column types |
| `--save` | writes the draft into the world's `config/contracts` |
| `--bind` | pins the view to it in `observe` mode (implies `--save`) |
| `--output <file>` | writes the YAML to a file instead of printing it |

The listing marks every column with where its entry came from, because that is the
distinction the whole thing turns on:

```
    ~ account                      string       sampled  suggests required, unique
    ✓ last_seen                    —            declared
```

`✓ declared` was read from the view as written and is true of it. `~ sampled` was inferred
from one run and might not hold tomorrow — which is why an inferred type is written into
the contract but an inferred *constraint* is not. "This column was never null in 500 rows"
becomes a suggestion a person confirms, never a promise the appliance starts enforcing.

Nothing this command does can withhold anybody's rows. A generated contract is `draft`
and a binding it creates is `observe`, which records verdicts and returns every row.
Moving either to `active` / `enforce` is an edit you make by hand, once you believe it.

It refuses rather than guesses. A view that returns `*`, a bare node, or two columns with
the same name comes back as a refusal naming what to change — because a contract that is
wrong and later enforced is worse than no contract at all.

### `embabel scenario`

Put the world in a named state, from wherever it is now.

```bash
embabel scenario list                     # what exists, and which one you are in
embabel scenario run pipeline-at-risk     # bring the world to that state
embabel scenario next                     # the one after the one you are in
embabel scenario capture pipeline-at-risk # freeze the world as it is now
embabel scenario run … --dry-run          # say what would change, change nothing
```

A scenario **declares** what should be loaded rather than listing steps:

```json
{ "name": "pipeline-at-risk", "order": 2, "description": "a deal has stalled",
  "wants":   ["accounts-base", "deals-at-risk"],
  "without": ["pipeline-healthy"] }
```

Running it works out the difference and does the minimum — adds what is missing, removes
what should not be there, leaves everything else alone.

Declared rather than scripted, because `sample add X && sample remove Y` works right up
until somebody is watching. Then a question from the room means a step gets skipped, or
re-shown, or half-applied, and every later line of a script of CHANGES assumes a state its
predecessor no longer produced. A declaration asserts the state, so jumping straight to
the fourth scenario from anywhere lands correctly, and re-running one that is already
current does nothing.

There is no saved position. `next` works out where you are by looking at what is loaded,
because a remembered "you are on step 3" is a second source of truth that goes wrong the
moment somebody loads a set by hand — and goes wrong silently.

**`capture` is how scenarios actually get made.** Nobody writes one first: you load a set,
load another, remove the one that was wrong, look at the screen, and only then know what
you wanted. Capture turns that arrangement into something repeatable.

```
✓ Wrote scenarios/pipeline-at-risk.json
   wants:   accounts-base, deals-at-risk
   without: pipeline-healthy
```

`without` is inferred, and it is the part that matters: every set the OTHER scenarios name
that is not loaded here, so this one knows what to clear away when somebody arrives from a
sibling. Recording only `wants` would give a scenario that adds correctly and never
removes anything — which shows up as yesterday's data still on screen halfway through a
demo. A captured scenario is ordered after everything that exists, so it appends to the
walk rather than inserting itself into somebody's sequence, and it refuses to overwrite an
existing file without `--force`.

Scenarios are `.json` files in `./scenarios`, ordered by their `order` field and then by
name. A set named in `wants` is looked for beside the scenario (`scenarios/sets/<name>.json`)
before the ordinary rules apply, so a scenario and the data it needs travel together.

This is not only for demos, which is why the verb is not `demo`: the same move puts a
world into a fixed state to evaluate a realm before connecting an account, to reproduce a
support case, or to start a test from somewhere known.

### `embabel embeddings`

Whether documents can be indexed, and with what.

```bash
embabel embeddings show          # on or off, and why
embabel embeddings use local     # ~1.1GB, runs here, nothing leaves the machine
embabel embeddings use hosted    # uses the provider key you already gave
embabel embeddings off           # no model; document features go off
```

**An appliance ships without an embedding model.** The local one is about 1.1GB and needs
Docker Model Runner, which is a Docker Desktop feature — so requiring it made every first
run pay for a capability many people never touch, and ruled out plain Docker Engine
entirely, where `docker model` is not a command at all.

So document features are **off, not broken**, and the difference is the point: upload
answers `409` with one sentence naming the command that fixes it, rather than accepting a
document it cannot index or returning an empty search that looks like an empty world.
Everything else — the graph, realms, views, handlers, chat — works untouched.

First-run setup **offers** this and defaults to **no**, so knowing the capability exists
costs nothing.

**The choice is sticky.** Vectors already stored were made by whichever model made them,
and a vector index is built at that model's width — so changing the model re-embeds
everything already indexed. The appliance does that properly (drop the indexes, re-embed
each store, rebuild at the new width, roll back on failure), but it is not free, and a
first choice on an empty appliance is the cheap moment to make it.

`use local` composes in `embeddings-local-<mode>.yml`, which is the only thing that
requires Model Runner. Without it, nothing in the compose files mentions it.

`use hosted` writes a ROLE, not a model name, and the difference is load-carrying. The
appliance image ships no provider starters, so a model name like `text-embedding-3-small`
matches nothing registered and resolves to the setup-required placeholder — document
features would stay off with nothing saying why. A role is resolved per call against
whichever key the appliance holds, so it means "embed with the key I gave you" and keeps
meaning that if you later swap providers. `use openai` still works and sets the same role;
so does typing a known hosted model name.

### `embabel data`

Files a realm reads by path — a jar or a war for the `jar` kind, a folder of compiled
classes, a `-sources.jar`, a CSV — put into the world's `data/` folder.

```bash
embabel data add target/shop-1.0.war --to jars          # data/jars/shop-1.0.war
embabel data add target/shop-1.0-sources.jar --to jars  # its source, beside it
embabel data add target/classes --to jars --as shop-classes
embabel data add ~/code/shop --to src                   # a whole project: sources and target/classes
embabel data ls jars
```

| Flag | |
|---|---|
| `--to FOLDER` | a folder under `data/`; made if it is not there |
| `--as NAME` | the name it gets there (one file or folder at a time) |
| `--world NAME` | which world; `default`, or your only one, unless named |

What it prints after **Added** is the path a realm reads it by — `jars/shop-1.0.war` is
the key a `jar` producer takes, and `Jar {path: 'jars/shop-1.0.war'}` the node a query
pins. The world is the appliance owner's, found from the appliance itself; you never
need to know that its folder is named after your email. `EMBABEL_USER` names another
account, as it does for `sample`.

**Adding a name that is already there replaces it**, folder and all. That is the point
for a recompiled `target/classes`: copied over the old one, the class files of classes you
deleted would stay, and the world would answer for code that no longer exists.

A folder arrives without `.git`, `.hg`, `.svn`, `.idea`, `.gradle`, `node_modules` and
`__pycache__`, which for a checkout is most of it. Adding a whole project (`--to src`) is
how a folder of classes gets its source with nothing to configure: the `jar` kind reads
`src/shop/target/classes`, and finds the source in `src/shop/src/main/java` beside it. A
war or jar finds its `-sources.jar` beside it the same way, and the command says so when
there is one next to the file you added.

It is a client of docker, as `backup` is, and asks for no password: whoever can run
docker on this machine can already reach the appliance's disk.

### `embabel trust`

Certificate authorities the appliance trusts in addition to the public ones.

```bash
embabel trust add ~/Downloads/company-root-ca.crt   # trust it, and restart the app
embabel trust list                                  # what is trusted, with fingerprints
embabel trust remove company-root-ca                # stop trusting it, and restart the app
```

You need this when an address works from your terminal and not from the appliance,
and the console says *a secure connection could not be established*. Your company
signs with its own authority: a model gateway on an internal address, or a network
that inspects outbound traffic and re-signs everything. Your machine trusts that
authority because somebody installed it in the system keychain. The appliance runs in
a container, which has only the public list.

Hand it the **authority** — the root, or the whole chain as exported — in PEM or DER.
A server's own certificate is refused: it says who the server is, not who vouches for
it, and trusting it stops working the day it is renewed. From a chain, only the
authorities are kept.

Two ways to get the file, if nobody has handed you one:

```bash
security find-certificate -a -c "<authority name>" -p > company-ca.crt          # from the macOS keychain
openssl s_client -connect <host>:443 -showcerts </dev/null > company-ca.crt     # from the server itself
```

The second yields whatever your network presents, which on an inspected network is
exactly the authority wanted — and is why the fingerprint is worth checking. Every
refusal of a file prints these two commands.

`add` prints each authority's name and SHA-256 fingerprint. Check the fingerprint
against the one your IT team publishes: whoever adds an authority decides whose word
the appliance takes for every connection it makes.

The certificates live in `certs/` in the appliance directory, and that folder is the
whole of the state — nothing is written to `.env`, and an upgrade leaves it alone.
`add` and `remove` recreate the app container (your data is untouched) and then check
that the running app holds the certificate. If it does not, the image predates
certificate import and `embabel upgrade` is the fix.

### `embabel sandbox`

The container code-mode runs in, and how to make it yours.

```bash
embabel sandbox show     # which image, why, and where it came from
embabel sandbox build    # build sandbox/Dockerfile and use it
embabel sandbox reset    # back to the shipped image
```

The shipped sandbox carries the runtimes code-mode executes — Python with the data
stack, Node and TypeScript, git, jq, sqlite, graphviz — and nothing else. Every
appliance downloads it before anybody has run a line of code, so a JDK, Maven, Prolog
and PlantUML were removed: roughly 900MB that most installs never used.

If your work needs them, the appliance builds a sandbox for you:

```bash
cp sandbox/Dockerfile.example sandbox/Dockerfile
$EDITOR sandbox/Dockerfile          # uncomment the JDK block, add what you need
embabel sandbox build
embabel down && embabel up
```

**Extend, do not rewrite.** The example starts `FROM` the shipped image, so you inherit
whatever it gains — a new runtime, a security update — instead of maintaining a fork
that quietly falls behind. A full rewrite is still yours to make; it is just not what
this encourages.

The build writes `EMBABEL_SANDBOX_IMAGE` into `.env`, which is the one name that moves
**both** halves: the pre-pull in `infra.yml` and the container the app launches for a
session. Setting one without the other pulls a sandbox nobody uses and then fetches a
different one mid-chat.

Nothing is pushed anywhere — the image is tagged locally and stays on your machine.

A single world can override this further with `sandboxDockerimage` in its
`config/world.yml`, which wins over the appliance-wide setting: the narrower scope means
it.

### `embabel backup [directory]`

Everything the appliance knows, copied to a folder on the host: a cold tarball
of each volume the appliance's graph engine keeps data in (the data volume, and Neo4j's on a Neo4j appliance), this machine's `.env`, `secrets.env` and mounts
override, and a manifest recording when it was taken, from which images, at
which checkout commit.

Backups go under `~/embabel-backups` unless you name a directory — deliberately
**outside the install folder**, because `embabel uninstall` deletes that folder and
a backup an uninstall removes is not a backup. Each run makes its own timestamped
folder, so backing up twice never overwrites the first one.

**The copy is cold.** Whichever mode is running stops for it and starts again
afterwards — including on a failure, so a backup that goes wrong is never the
reason your assistant is down. This is not caution: a graph copied while it is
live restores as a corrupt graph — Community Neo4j has no online backup, and the
Embabel engine's SQLite file is torn the same way mid-write.

The volume bytes never cross a bind mount — a helper container tars them to
stdout and the CLI streams that to the file — so Docker Desktop's file-sharing
list has no opinion about where a backup may live, and an external disk works.

| Flag | |
|---|---|
| `--list` | what backups are already in that directory, newest first |

The folder holds credentials: the database password, provider keys, realm
tokens. Treat it like the keys it holds — the `README.txt` written beside them
says so too.

### `embabel restore <directory>`

Put a backup back, **replacing what is on this machine**: the graph, the worlds,
the documents, and this machine's configuration. Everything added since the
backup was taken is gone. It asks first, and names the backup's date rather than
its folder — the date is what you are actually confirming.

What gets replaced is set aside rather than deleted: one `.before-restore` file
per config file, kept until the next restore overwrites it. A
`docker-compose.override.yml` the Me app did not write is a **refusal**, not a
set-aside — a hand-written override is somebody's work and a restore does not
eat it.

Restoring onto a machine with no volumes yet works, and is slow the first time:
compose has to create them, which means pulling the images.

| Flag | |
|---|---|
| `--yes` | skip the confirmation |

### `embabel graph migrate --to embabel|postgres|oracle`

Move this appliance's knowledge graph to another store, check it, and switch the appliance
over. Every node, relationship, label, property, vector and index comes across; the store it
comes from is not changed, and going back is the old `.env` and `embabel up`.

| `--to` | The engine keeps its graph in |
|---|---|
| `embabel` | its SQLite file on the data volume, `/data/graph/graph.sqlite` (what a new appliance runs) |
| `postgres` | a Postgres server: one bundled with the appliance, or yours with `--url` |
| `oracle` | an Oracle server: Oracle Database 23ai Free bundled with the appliance, or yours with `--url` |

It moves a graph from **Neo4j** (an appliance installed before the Embabel engine was the
default) into any of them, and between them: SQLite to Postgres, Postgres to Oracle, Oracle
back to SQLite, and so on.

**An appliance whose `.env` names no engine** and whose graph is in Neo4j is moved with this
verb automatically, by the `embabel upgrade` (or `embabel up` from stopped) that starts a server
able to do it (0.4.5 on). Only a verified copy writes `GRAPH_TYPE=EMBABEL`; anything else leaves the appliance
on Neo4j with nothing written, says what failed, and the next start tries again (put
`GRAPH_TYPE=NEO4J` in `.env` to stay on Neo4j for good). On a server from before 0.4.5, it is
pinned `GRAPH_TYPE=NEO4J`, as before. An appliance whose `.env` already says `GRAPH_TYPE=NEO4J`
is never moved without this verb. A server started by hand with no engine declared can make the
same move itself as it starts; it records that in `/data/embabel/assistant/admin/graph.env`
and keeps the graph in `/data/.embabel/graph/`, and the CLI reads both: such an appliance is
pinned `GRAPH_TYPE=EMBABEL`, with its store settings pointing where the graph is. While an
earlier copy is still marked unverified (below), that start does not move it: it says how to
recover, and stays on Neo4j.

**One at a time.** A move, the start that decides whether to make one, `embabel backup`,
`embabel restore` and `embabel import` of a full bundle each hold a lock on the appliance's graph (`.graph-lock` in the install folder;
the lock goes with the command that holds it, even one that was killed). A second one — another
terminal, a cron backup during an upgrade — says what it is waiting for and waits up to 30 minutes,
then looks again: a graph the first one moved meanwhile is not moved twice. Past 30 minutes it stops
without having changed anything.

**The server does the copy, as its engine opens.** The verb stops the app (a source server —
Neo4j, or the old Postgres or Oracle — stays up), keeps `.env` and `secrets.env` beside the new
ones as `*.before-graph-migrate-<time>`, readies the target, writes it into `.env`, and starts
the app once with the import switched on. Before anything else in the server runs:

- **From Neo4j**, it reads every node and relationship over Bolt and writes them into the
  engine as they were (a vector as the same doubles, a date-time with its zone), copies the
  constraints and indexes, and compares the engine with what it read.
- **From another of the engine's stores**, it restores that store exactly as a boot of it would
  (its rows, then anything it journalled since), writes the whole graph into the empty target in
  one checkpoint, which keeps every id, and compares the target's rows with the graph, and with the
  source's own rows when those are the whole graph.

Each comparison is a count and a checksum of every value for each combination of labels and each
relationship type. It has to happen then: the server's own boot writes into its graph (the store
identity each world is stamped with, schema markers, reference data), and the user records a
sign-in checks are themselves in the graph being moved.

Progress prints as it goes. The report is kept on the data volume at
`/data/graph/neo4j-import.json` or `/data/graph/store-import.json`. When the report is verified,
and from Neo4j the counts also match the ones the verb took before it began, the app restarts
without the import and the source server stops cleanly, its volume kept. Anything else (a
difference, a target that already holds a graph, a server too old to import, an app that stops,
Ctrl-C) puts both files back, removes or sets aside what the attempt made, and starts the appliance
on the store it had. In a server it did not create, the tables it wrote are dropped when their
prefix held nothing before the attempt; a prefix that held a graph is never touched.

A copy into the SQLite file is marked unverified (`/data/graph/migrate-unverified`) before
anything in `/data/graph` is set aside — the mark records what was in place, so whatever is there
later and was not then is the attempt's — and the mark comes off only once the copy verified, or
once a rollback has set the copy aside and put back what it moved. If the rollback is cut short (Docker stops, a second Ctrl-C), the
half copy stays marked, and the CLI never takes it, or a file it set aside, for the appliance's
graph. A stop just as the mark comes off a copy that verified (Ctrl-C, or Docker's answer lost)
marks it again and rolls back the same way; if Docker is gone by then, the message says the copy
may still be in place unmarked. `.env` and `secrets.env` are put back however the rollback ends. A rollback also puts back
the SQLite or journal files it set aside in `/data/graph` as `*.before-migrate-<time>`.

While the mark is there, `embabel graph migrate` and `embabel import` refuse before they stop or
move anything: a second run would set the half copy aside as if it were the appliance's graph and,
failing too, put it back as one. They refuse too when Docker does not answer the look for the mark.
The refusal names the graph files the unfinished run set aside (`*.before-migrate-<time>` or
`*.before-import-<time>`, the worlds' too after an import) and prints the three steps that recover:
`embabel down`; one `docker run … sh -c "…"` against the data volume that sets the half copy aside
as `*.failed-<verb>-<time>`, puts those files back (when the run set none aside, the appliance's
graph is in the store `.env` names) and removes the mark; `embabel up`. Past the mark, the command only
moves files, the same line works in PowerShell, and it can be run again: cut short, it carries on where it
stopped, and once finished it changes nothing. Then run the verb again.

**The bundled servers.** Without `--url`, the target is a server the appliance runs itself:
`graph-postgres` (Postgres 17) or `graph-oracle` (Oracle Database 23ai Free, a several-GB image
that wants about 2 GB of memory), each with a volume of its own that `embabel backup` copies with
the rest. Its password is generated into `secrets.env` (`GRAPH_EMBABEL_POSTGRES_PASSWORD`,
`GRAPH_EMBABEL_ORACLE_PASSWORD`), never `.env`. With `--url`, the target is your server: the URL
and `--username` go into `.env`, and the password, asked for or read from
`EMBABEL_GRAPH_STORE_PASSWORD`, goes into `secrets.env`. The target must be empty.

**Oracle's layout.** On 23ai the engine keeps the graph in its property-graph layout: JSON labels
and properties under a SQL property graph, which SQL/PGQ can query too.
`GRAPH_EMBABEL_ORACLE_LAYOUT=rows` in `.env` keeps the engine's own rows instead, for a server
before 23ai; `auto`, the default, asks the server.

**What stays behind.** The query log (`VcQueryLog` nodes, kept 14 days): the engine holds it only
while it runs and never writes it to a store, so it is counted, the summary says how many, and it
stays where it was.

**Going back.** Put the kept `.env.before-graph-migrate-<time>` (and `secrets.env`) back and run
`embabel up`. From Neo4j, `GRAPH_TYPE=NEO4J` alone does it. The store you left holds the graph as
it was when you migrated; anything written since went to the new one.

| Flag | |
|---|---|
| `--to` | `embabel`, `postgres` or `oracle` |
| `--url` | a server of your own (a JDBC URL), instead of the bundled one |
| `--username` | the user on that server (default `embabel`) |
| `--yes` | skip the confirmation |
| `--worlds` / `--me` | which door, when it cannot be told from what is running |

### `embabel export <file>` and `embabel import <file>`

One file that holds an appliance — its graph, its worlds and its setup — and that any other
appliance can take, whatever either keeps its graph in: Neo4j, the engine's SQLite file or
snapshot journal, Postgres, Oracle.

```bash
embabel export my-appliance.tar.gz                 # the whole appliance
embabel import my-appliance.tar.gz --login ann     # on the other one: replace its graph and worlds, verified
embabel export support.tar.gz --world ann --no-private   # one world, nothing private: a support bundle
embabel export setup.tar.gz --setup                # realms, apps, lenses, preferences; no data
embabel import setup.tar.gz                        # add that setup to this appliance's world
```

**What a bundle holds.** One `.tar.gz` — which Finder, Windows' own `tar` and any Linux open
without anything installed:

| Entry | |
|---|---|
| `manifest.json` | what made it and when, the store it came from, live or cold, the embedding model and the widths of the vectors, counts and checksums for every combination of labels and every relationship type, and what was **left out** and why |
| `graph/graph.sqlite` | the graph in the Embabel engine's own format, checkpointed — the same file whatever the source was |
| `graph/graph.json` | the figures the graph is checked against on the way in |
| `data/users/…` | the worlds: each user's configuration, documents, apps, realms written there |
| `data/chat-attachments/…` | files attached in chat (not with `--no-private`) |
| `data/admin/…` | what every world on the appliance shares: which realms' code was admitted, and custom themes (not with `--world`) |

It is written as a stream: the graph is copied once, into the engine's format, and everything
else goes from the data volume through the compressor into the file without a second copy
anywhere. The size before and after compression is printed at the end — an appliance holding a
350,000-node graph with 31,000 vectors makes a 2.3 GB stream and a bundle of about 530 MB.

Why gzip: measured on that bundle, gzip wrote 527 MB in 46 seconds; xz saved a quarter of the size
and took eight minutes; zstd is as fast and a little smaller, but neither macOS's nor Windows'
built-in archive tools open it, and the CLI would need a tool most machines do not have.

**Never a secret.** Not the credential file (password hashes, API keys, provider keys, the licence),
`providers.env`, the setup token, `.env`, any world's `secrets.env`, or any file named like a key
or a credential. Then every file that *is* selected is scanned for the shapes credentials take — a
password hash, a provider or GitHub key, a private key, an OAuth token, a password inside a
connection URL — and one match stops the export, naming the file and the kind of secret, never its
value. Before anything is written, the export prints what goes in, what was left out, and the
size, and asks.

**Live or cold.** An appliance on the engine's SQLite file (every new one) exports **live**: SQLite's
online backup is a consistent copy of the graph as of one instant, so the app keeps running. Neo4j,
the snapshot journal, Postgres and Oracle are read across many statements, and a write landing
between two of them would export a graph that never existed — so for those **the app stops while
the graph is read** (its database stays up) and starts again before the worlds are copied. The
manifest says which it was and for how long.

**Scoping.**

| Flag | Leaves out |
|---|---|
| `--world ann` (or `ann/default`) | every other user's records in the graph and their worlds on disk; records that belong to nobody — reference data, the shared catalogue — stay |
| `--no-private` | anything labelled `Private`, chat sessions, messages and attachments, memories (propositions and their mentions), email and calendar signals, the server's summaries of email threads, notebooks and tool traces |

The manifest counts what each one removed, by label group.

**Import.** `embabel import` reads the manifest first and refuses a bundle of a format this
appliance does not read. It unpacks the bundle onto the data volume, checks the graph against the
manifest's checksums (a damaged or altered file is refused here, before anything changes), shows
what it holds, and asks. Then:

1. The app stops. `.env` and `secrets.env` are kept beside the new ones.
2. The graph store is readied, empty: the SQLite file is set aside as `*.before-import-<time>`; on
   Postgres or Oracle the import writes under a new table prefix, so the tables already there are
   untouched; a Neo4j appliance moves onto the engine's SQLite file (its Neo4j volume is kept, and `GRAPH_TYPE=NEO4J` goes back).
3. The worlds, chat attachments and shared setup are set aside as `*.before-import-<time>`, and the
   bundle's put in their place. They travel together because each world is stamped with the graph
   it was made with, and the server will not start on a world from another graph.
4. The app starts once with the server's store import switched on — the same copy `embabel graph
   migrate` uses — writes the bundle's graph into the store and compares every value with it.
5. When the report is verified and its counts are the manifest's, the app restarts normally.
   Anything else, Ctrl-C included, puts every file back, the SQLite file set aside in step 2
   included, and starts the appliance as it was; the failed copy is kept as `*.failed-import-<time>`.
   On Postgres or Oracle the tables the attempt wrote under its new prefix are dropped (only when
   that prefix held nothing before it); if the drop cannot be made, the message names the prefix to
   drop by hand. A SQLite copy is marked unverified, as a migration's is, until it verifies or is
   set aside; while a cut-short one is still marked, the import refuses to start and says how to
   recover (see `embabel graph migrate`), a stop just as a verified copy is unmarked included.

This appliance's settings, keys and credentials are kept. A bundle carries no passwords, so the
imported users have none here: `--login ann` sets one for `ann` (asked for, or read from
`EMBABEL_IMPORT_PASSWORD`) through the server's own credential store, or use `embabel reset-password`.

**Embedding drift.** Vectors made by one model and searched with another answer nonsense, even
when the two models share a width. The server records the model that made the vectors — name,
provider and width — in the graph beside them, so it travels with the bundle; the manifest carries
it with the widths. The import compares it with this appliance's model by name, not by width, and
says when they differ; the server compares it again as it starts and reports a difference under
`drift.model` in `GET /api/v1/admin/embedding/status`. The repair is to re-embed everything as an
administrator:

```bash
curl -u admin -X POST -H 'Content-Type: application/json' -d '{"force": true}' \
  http://localhost:11042/api/v1/admin/embedding/reindex
```

— or `embabel embeddings use <model>` to search with the model that made them.

**Setup only (`--setup`).** How somebody set their world up, without anything it learned, read
through the running app (sign in as yourself: `EMBABEL_USER` / `EMBABEL_PASSWORD`, or asked):

| What | How it travels |
|---|---|
| realms | as references: the repository, the ref and the commit; installed again on the other side through the server's own install, so admission runs there. A realm written in the world travels as its files. One linked from a folder on this machine (`embabel realms link`) travels by name only and is reported |
| apps built here | `data/apps` |
| lenses, watches | from the graph, through the API; a watch's delivery secret and headers are not carried |
| views, actions and handlers, skills, agents, schedules, commands, personalities and prompts, tours, focuses, goals, connections | the world's own files under `config/` — what git says changed since the world was cloned from its template |
| model role assignments, active personality, notification routing, world settings | `config/world.yml` |
| console preferences: the chosen theme and its rotation, wallpaper, window style and layout, pinned apps and the dock | `config/console.json`, which the server keeps for the console (`/api/v1/profile/console`) |
| custom themes | `admin/themes/*.css` |
| embedding model | recorded and compared, never switched |

Never in it: credentials; the persona the server writes from email and calendar; caches. A file
or lens that holds a credential's shape is **withheld** and named in the manifest — re-create that
connection on the other side. `embabel import` of a setup bundle *adds* to a world on a running
appliance (`--world USER/WORLD`, default the signed-in user's): replaced files are kept under
`.setup-import-<time>`, realms already installed are left alone, the world is rebuilt, and the report
lists what was installed and what failed.

**What only the browser knows.** The console's view options, sound and tours completed stay in the
browser's `localStorage`. No appliance has them, so no bundle carries them. A browser that was open
during an import shows the imported theme, layout and pins once it is reloaded.

| Flag | |
|---|---|
| `--world USER[/WORLD]` | export: one world only; import of a setup: the world to add it to |
| `--no-private` | export: leave private content out |
| `--setup` | export: the setup only |
| `--login USER` | import: set a password for this imported user |
| `--yes` | skip the confirmation (and replace an existing file on export) |
| `--worlds` / `--me` | which door, when it cannot be told from what is running |

### Sending a support bundle

When support asks to see the problem on your data, send the smallest bundle that shows it:

```bash
embabel export support.tar.gz --world ann --no-private
```

That is one world, without chats, memories, email or calendar content or anything marked private,
and never a credential. Read the summary it prints — it lists what is in the file and what was left
out — before you send it. `tar -tzf support.tar.gz` lists what is inside.
`embabel bugreport` is the other half: logs and diagnostics, no data at all.

### `embabel ps`

What this appliance has on the host, in the three groups that fail differently:
its own containers, the deferred extras (allowed to be missing for the first
quarter of an hour, and not a fault), and **code sandboxes**.

Sandboxes are the reason this verb exists. They are created by the server
through the docker socket as *siblings* of the appliance rather than as compose
services, so `down` does not take them and `docker compose ps` cannot see them.
Until now they were visible only as one line inside `doctor`.

| Flag | |
|---|---|
| `--json` | the same, as JSON |

### `embabel prune`

Remove code-sandbox containers left on the host. Asks first, and says the thing
that makes it safe to answer: **if you run an assistant from an IDE, its
sandboxes are in this list too.** They carry the same label and nothing here can
tell an orphan from a live session, so it names them and lets you decide.

Sandboxes only — deliberately not `docker system prune`, and not dangling
images. This runs on developer machines where most of what Docker considers
garbage belongs to somebody else's work, and a cleanup verb that reaches beyond
its own project is one people learn not to run.

| Flag | |
|---|---|
| `--yes` | skip the confirmation |

### `embabel bugreport [directory]`

One folder to attach to an issue, instead of six rounds of "and can you also
send…". It holds `doctor`, `status` and `version` exactly as they printed,
`versions.json`, the container list, what Docker says about itself and its disk,
and per-container logs.

**What is deliberately not in it.** This appliance holds someone's email,
contacts and documents, so a diagnostic bundle is an exfiltration shape if it is
careless. Two rules, both enforced in code rather than left to a warning:

- **`.env` values are never copied.** `env-keys.txt` lists the keys and whether
  each holds anything — "is `OPENAI_API_KEY` set" is a real diagnostic question;
  "what is it" never is. A key that is empty and a key that is absent are
  different bugs, so both are reported.
- **Logs are filtered to warnings, errors and stack traces.** An INFO line from
  this server can carry a document title, a contact's name, or the text of a
  query somebody typed.

The bundle is left unpacked beside its `.zip` so it can be read before it is
sent. A bundle you cannot inspect is one people send blind, or not at all.

| Flag | |
|---|---|
| `--all-logs` | full logs, not just warnings and errors — the bundle's `README.txt` then says so in the first paragraph |

### `embabel reset-password`

Forgot the password. Recreates the operator account and **keeps every byte of
data** — the account lives in two small files under the volume's admin
directory, and this deletes exactly those two. The appliance refuses to reopen
setup over its API by design, permanently; whoever controls Docker on the host
already has this authority, which is why it is sound rather than a back door.

Was previously reachable only as `setup.py --reset-password`, so someone locked
out had to know to go around the CLI.

### `embabel completion <bash|zsh|fish>`

Tab completion, **generated from the parser** rather than written beside it — a
hand-maintained completion script is a list of verbs that quietly stops matching
the ones that exist, which is worse than none, because it teaches people the
command lacks a verb it has.

```bash
source <(embabel completion bash)                       # ~/.bashrc
embabel completion zsh > "${fpath[1]}/_embabel"         # zsh
embabel completion fish > ~/.config/fish/completions/embabel.fish
```

Verbs, their flags, and positional choices (`open console`, `realms link`) all
complete. Flags hidden from `--help` stay hidden here too.

### `embabel upgrade [--release <release>] [--allow-downgrade]`

Onto the newest published build of **the release this appliance follows** — the
checkout and the images. Your data is untouched — this is the opposite of
`up --fresh`. `--release` moves the appliance to another release first, exactly as
`embabel release <release>` does.

Both halves, because for a long time this moved only the images while the Me
app's menu moved both, and the two doors meant different things by the same
word. `setup.py` owns it now, so they cannot drift again.

- **`--ff-only`, always.** A dirty or diverged checkout is reported and left
  alone; the images still update. It names what changed, and tells you to run
  `npm --prefix me-app run build` when the pull touched `me-app/`, since nothing
  in the run path rebuilds `dist/`.
- **It verifies.** The image digest is read before and after, then the
  container's actual image id is checked — "pulled" and "the container is
  running it" are different claims.
- **The guides follow.** The appliance keeps its own documentation indexed in
  your world: it reads `guides.json` from the repository this checkout follows
  when it starts and once a day after, indexes guides that are new or changed,
  and removes ones that were withdrawn. It only ever removes documents it put
  there, so nothing you added is touched. No command, and no password.
- **It builds nothing.** The compose files are pull-only by design.
- **It never steps back without being told.** The target is pulled and compared
  with the running build before anything is recreated: by release number when
  both are `X.Y.Z`, by build time (`org.opencontainers.image.created`) otherwise.
  An older target stops here with both builds named — the running server stays,
  and `.env` still says what it said. `--allow-downgrade` goes ahead; take
  `embabel backup` first, because an older server may not read what a newer one
  wrote.

### `embabel release [<release>] [--allow-downgrade] [--json]`

Bare, which release this appliance follows and what is actually running: the
release and the tag it resolves to, then the running container's image — its
version, revision and build time from the image's own labels, and its digest. Read
by the container's image id, not its tag, so it is the build that is serving rather
than wherever the tag has moved since.

Given a release, it follows that one from now on and upgrades onto it — the same
move as `embabel upgrade --release`, with the same refusal to step back.

| Release | |
|---|---|
| `stable` | the release most people should run (the image tag `latest`) |
| `beta` | release candidates — try what is coming next |
| `nightly` | yesterday's main, built once it passed CI |
| `canary` | every merge to main as it lands; it may break (`edge` is its old name) |
| `X.Y.Z`, `X.Y.Z-rc.N`, `sha-xxxxxxx` | one exact build, kept until you choose another |

The choice is `EMBABEL_RELEASE` in `.env`, written at install (`--release`, or
`EMBABEL_RELEASE` in the installer's environment; `stable` when neither says) and
by this verb — never by a later install or `up`, which say how to change it rather
than changing it. Compose gets the tag through the environment the CLI runs it
with, and the server is told the release it follows. A legacy `EMBABEL_VERSION`
pin still outranks it; choosing a release here comments that line out.

### Working with more than one appliance

**You will not meet this until you install a second one.** With one appliance
there is no `--instance` in `embabel --help` and no `instances` verb — the flag
exists and works, but it stays out of the help until it means something.

```bash
embabel --instance client up      # a second appliance, on the next port block
embabel instances                 # every one installed here, and its ports
EMBABEL_INSTANCE=client embabel logs -f
```

An instance is a compose project (`embabel-<name>`), a settings file (`.env` for
the default, `.env.<name>` beside it), and a block of sixteen ports allocated
when it is created. With two installed, any verb that could act on either
**asks** instead of guessing.

You choose the name: lowercase letters, digits, `-` and `_`, starting with a
letter or digit. It becomes a Docker project name and a filename, so anything
else is refused rather than mangled. The default is `appliance`.

Everything scopes: `backup` writes `embabel-backup-<instance>-<timestamp>` and
records the instance in its manifest, `restore` says so when a backup came from
a different one, `uninstall` removes only the instance you name (and keeps the
`embabel` command, the install folder and the images while any other remains), and `prune` touches only the current
instance's sandboxes. Every compose command run on an instance's behalf, including
the services that finish downloading in the background after the first `up`,
carries that instance's project, settings file and ports, so installing or
working on one never recreates another's containers.

### `embabel down`

Stop the appliance, keeping everything. `embabel up` brings it back.

| Flag | |
|---|---|
| `--wipe` | also **delete all data** (asks first) |

### `embabel uninstall`

Take Embabel off this machine: everything the installer put here goes, and what you made
stays. Before anything is touched it lists both — what will be removed, and what will be
kept and why — and asks you to type `yes`.

| Flag | |
|---|---|
| `--yes` | do not ask — for scripts that have already decided |
| `--keep-images` | keep the Docker images and the local embedding model, to install again soon |
| `--keep-dir` | keep the install folder |

What goes: the appliance's containers and volumes, sandbox containers it started, `.env` and
the shared-folder override (with the `.env` copies a graph move or a restore kept, and the graph
lock), the MCP registration that points at this appliance (and its marked
token block in your shell profile), **the `embabel` command** and the PATH line setup added for
it, the Docker images it downloaded and the local embedding model, and the install folder — with
`~/embabel` too, if that held nothing else.

What stays, named with its reason: a git repository you cloned into the realms folder; the
install folder when it is a git working tree (a clone you develop in, which the installer did
not create); `~/embabel-backups`; images and the model while another Embabel appliance on this
machine still uses them, or while a container that is not ours does; and any other program
called `embabel`. That last one only ever removes the launcher THIS installation wrote —
`embabel` is not a rare name, and uninstall reads the file before deleting it. If another
`embabel` still answers afterwards, it says so, so the next `which embabel` does not look like
a failed uninstall.

It needs nothing from the appliance itself, so it works from any state: setup never finished,
the container stopped, unhealthy or missing, an image pull that failed halfway. It refuses only
when Docker is installed but not running — the data is still in Docker then, and removing the
settings would orphan it — and says so before touching anything.

**When `embabel` is not this command** — another program by that name comes first on your
`PATH` — the installer says so at the end of the install and prints every command by its full
path. Run it that way, or use the installer's own way out, which needs neither:

```bash
~/embabel/worlds/embabel uninstall
curl -fsSL https://raw.githubusercontent.com/embabel-worlds/appliance/main/install.sh | sh -s -- --uninstall
```

The one-liner downloads nothing. It finds the install already here — `EMBABEL_HOME`, else
`~/embabel/worlds`, else wherever the `embabel` launcher says it forwards to — and runs that
install's own uninstall, asking on your terminal even through `curl | sh`. `--yes` after
`--uninstall` answers in advance; `EMBABEL_INSTANCE=<name>` before `sh` picks a named instance.
On Windows:

```powershell
& ([scriptblock]::Create((irm https://worlds.embabel.com/install.ps1))) --uninstall
```

### `embabel where`

Print the appliance directory.

---

## Working on a realm

The loop the CLI exists to make short:

```bash
embabel realms link ~/dev        # once
```

then, from a coding agent connected over MCP:

```
install_realm_from_path("realm-esg")   # once — by reference, nothing is cloned
… edit the files in ~/dev/realm-esg with your own tools …
realm_validate_path("realm-esg")       # would it load?
realm_refresh()                        # the world re-reads it
kg_query(…)                            # does it answer?
```

and `git push` from the checkout, to your own GitHub. Nothing in that requires the
appliance to write to your files, which is why the mount is read-only.

`embabel realm audit ~/dev/realm-esg` says how far its metadata is from the standard, from the
files alone. `realm_brief` over MCP explains the realm format and points at the
`realm-authoring` skill that walks through building one.

---

## Platforms

| | |
|---|---|
| **macOS** | Supported. `embabel` lands in `~/.local/bin`, which macOS does not put on `PATH` — so the installer adds it to `~/.zshrc` (or your shell's profile) in a marked block, and uninstall removes it. Docker Model Runner is a Docker Desktop feature and optional: without it, `embabel embeddings use hosted`. |
| **Linux** | Supported. Model Runner needs the `docker-model-plugin` package rather than a Desktop toggle. `~/.local/bin` is usually already on `PATH`. `embabel open` uses `xdg-open`; on a headless box it prints the URL and opens nothing, which is the useful behaviour over ssh. |
| **Windows** | **WSL2 only** — see below. |

### Windows, specifically

Run the installer and `embabel` inside a **WSL2** distribution — Microsoft's Linux
environment for Windows — with Docker Desktop's WSL integration enabled for it.
Docker Desktop already uses WSL2 as its engine by default, so anyone running
Docker on Windows almost certainly has it.

This is not Windows support so much as Linux support that Windows users can
reach: the installer is a POSIX shell script and the CLI assumes POSIX paths, so
neither runs in PowerShell. A native port would mean a PowerShell installer and a
CLI that understands Windows paths — a piece of work, not a flag.

Two things that will bite otherwise:

- **Keep the appliance inside the Linux filesystem** — `~/embabel/worlds`, not
  `/mnt/c/...`. Crossing the Windows/Linux filesystem boundary is dramatically
  slower, and it costs most where it hurts most: realm checkouts, which a coding
  agent reads and rewrites in a tight loop. Clone your realms under your WSL home
  directory too, and point `embabel realms link` at that.
- **`localhost` forwards through to Windows**, so `http://localhost:11044` opens
  the console in an ordinary Windows browser. `embabel open` tries `wslview` for
  exactly this.

Two things that are macOS-specific by nature rather than by neglect:

- **Docker Desktop's file sharing.** `embabel realms link` warns when a path is
  outside the shared list, because such a mount resolves **empty** with nothing in
  any log to explain it. Linux has no equivalent restriction, so the check does not
  run there.
- **The Me app**, the menu-bar sensor, is macOS today. The appliance itself runs
  anywhere Docker does, including a Linux server.

---

## Environment

The CLI reads the same `.env` as everything else. The variables it cares about:

| Variable | |
|---|---|
| `EMBABEL_REALMS_DIR` | the parent of your realm checkouts, mounted read-only at `/realms` |
| `EMBABEL_MODE` | `me` or `worlds` — the installer reads it, and `embabel up` returns to it |
| `EMBABEL_HOME` | where the installer puts the appliance, default `~/embabel/worlds` |
| `EMBABEL_BIN_DIR` | where the installer puts `embabel`, default `~/.local/bin` |

Everything else is in [`.env.example`](.env.example), which is the reference for
ports, provider keys, and tuning.
