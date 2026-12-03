# llm-wiki target specification

**Reader:** the agent that maintains this llm-wiki repo and the wikis that run on it, including the Brain.
**Purpose:** bring this repo, and every wiki that runs on it, to the target state that this document describes. Work from this document and from your own repo only.

## 0. How to use this document

1. **This document describes the target state as behaviour.** It gives contracts, file formats, tool inputs and outputs, error codes and acceptance checks. It gives no code. Write your own implementation.
2. **Audit before you build.** For each work package, compare the package with your repo and write down three lists: already done, done differently, missing. Build only what is missing or different. When your repo already gives the same result to the user in a different way, keep your design and record why in an ADR.
3. **The target replaces the old behaviour.** Section 2 lists behaviour that is not part of the target. If your repo has it, remove it after your wikis are migrated (WP9).
4. **Write one ADR for each work package** that changes a decision. Use your own numbering.
5. **Keep the runtime separate from the agent host.** Some behaviour needs the agent host to do something: a hook, a dialog that only the user can see, a session id, an actor name. Section 13 lists these. The runtime must not hard-code a host.
6. **A work package is done** when its acceptance checks pass as automated tests, your existing test suite still passes, and one real wiki of yours lints and renders correctly.

## 1. Work packages

| Package | What it delivers |
| --- | --- |
| WP1 | Graph provider off by default; lint, render and eval run from the installed package; structural eval only |
| WP2 | Page record shape: OKF 0.2 and later read natively, new wikis at OKF 0.3, base and type schemas, closed pages, `x-llmwiki-` field prefix, `stamp`, the prefix migration, trust and staleness on read, the scaffold |
| WP3 | MCP write tools for wikis that opt in, including `wiki_confirm_page` |
| WP4 | Write ledger and the user-only access dialog |
| WP5 | Opt-in ontology with typed relations |
| WP6 | Render views: trust and staleness, Ontology view, Relations graph, 2D/3D toggle |
| WP7 | Recall eval |
| WP8 | Optional: bitemporal knowledge store |
| WP9 | Migrate your existing wikis, including the Brain, to the target |

The target has no external index provider and no graph backend other than the built-in link graph. Retrieval uses only the local providers `seed`, `frontmatter`, `text`, `source` and, when a wiki lists it, `graph`.

## 2. Not part of the target

Remove each of these if your repo has it. Remove the ones that existing wikis still depend on only after WP9 has migrated those wikis.

- **Reading pages that have no OKF metadata** (OKF v0.1). A wiki that does not declare `okf_version` 0.2 or later is refused.
- **Rules that apply only to exactly OKF `0.2`.** The rules apply to 0.2 and later, and new wikis are scaffolded at 0.3.
- **The old frontmatter fields:** `timestamp`, `last_reviewed`, `source`, `source_mode`, `evidence` and similar. The OKF fields in section 4.2 replace them.
- **A `created` frontmatter field.** Git history and the log's **Creation** line give the creation date.
- **Unprefixed tool fields** (`owner`, `category`, `mentioned_in`, `knowledge_state`, `temporal_claim_revisions`). The target uses the `x-llmwiki-` names. The old names stay only as deprecated schema entries, so that an old page lints with a clear message.
- **Open frontmatter.** A page may carry only the fields that its schemas declare (section 4.3).
- **The `self-model` page type** in the default layout.
- **The LLM-judge eval:** its metrics, judge adapters, call planner, call cap and lock.
- **An actor grammar that allows only `human`, `team` and `process`.** Any scheme is valid.

## 3. WP1: Runtime packaging and eval

### 3.1 Graph provider off by default

- The default providers are `seed`, `frontmatter`, `text` and `source`. `graph` stays a known provider, and a wiki opts in when it lists `graph` in `[compiler].providers`.
- The scaffold's `.llm-wiki.toml` does not list `graph`. The default config that `migrate` writes does not list it either. `migrate` keeps an explicit provider list as written.
- `doctor` reports graph `disabled` when the wiki does not list it, including when there is no config.
- A relationship-shaped question on a wiki without graph reports the `bridge` role as uncovered, and the compiler never marks that answer sufficient.
- Reason: the built-in link graph had no relevance gate. Any page that matched one term of the question became an anchor, so on a real wiki almost every page was an anchor, and the graph returned unrelated "bridge" evidence and marked the answer sufficient. If you measure your graph provider on a real wiki and show that it does not have this failure, you may keep it on by default. Record that measurement in the ADR.

**Acceptance checks**
1. A wiki with no config: `doctor` shows graph `disabled`.
2. A relationship question returns no graph evidence and is not sufficient.
3. When `"graph"` is in the provider list, graph evidence comes back.
4. The scaffold template's provider list has no `graph`.

### 3.2 Lint, render and eval run from the installed package

- Put lint, render and eval in the package, for example `llm_wiki_core.wiki_scripts.{lint,render,eval}`. Each module exposes `main(argv=None, wiki_root=None)`.
- In each wiki, `scripts/lint.py`, `scripts/render.py` and `scripts/eval.py` become thin adapters, the same shape as your `query.py` adapter. Each adapter:
  - carries the marker line `# llm-wiki-adapter runtime_contract=N`;
  - imports the package's `main`, or exits with "install or upgrade llm-wiki to use this wiki adapter";
  - passes `wiki_root` as the parent of the adapter's own folder.
- The adapters live in `_templates/adapters/`, beside `query.py` and `wiki_graph.py`. Remove the full copies at the repo root.
- Render imports the package's graph code, not a `wiki_graph.py` from the same folder.
- The scaffold copies all five adapters and installs the package **editable** (`uv pip install -e <repo root>`), so that a change to the checkout reaches every new wiki without a reinstall.
- The commands do not change: `scripts/lint.py [--json]`, `scripts/render.py [--output wiki.html]`, `scripts/eval.py [--gate] [--json]`.
- Reason: each wiki ran a frozen copy of the runtime from the day it was installed, so wikis ran different versions of lint. `doctor` called them compatible because it checked only the query and graph adapters.
- If your repo checks wiki adapters for drift, extend that check to the three new adapters.

**Acceptance checks**
1. A scaffolded wiki's `scripts/*.py` files are each about 20 lines and carry the marker.
2. Each adapter works when you run it from any working folder.
3. An edit in the checkout reaches the wiki with no reinstall.
4. When the package is not installed, the adapter exits with the install message.

### 3.3 Structural eval only

Remove the LLM judge. `eval.py` keeps:

- One metric, `structural_validity`. Let `n` be the number of lint issues whose check is in a fixed structural set (all `schema_*` and `okf_*` checks, `missing_section`, `broken_body_link`), and `pages` the page count. The score is `1.0` when `n` is 0, else `1 - n/(n+pages)`.
- Thresholds: the default is `{"structural_validity": 1.0}`, with `.eval/thresholds.json` laid over it.
- A run record at `.eval/runs/<timestamp>.json`, and an entry appended to `.eval/history.json`.
- A markdown report. `--json` prints `{overall_passed, metrics:[{name, score, threshold, passed, rationale, insights}]}`.
- `--gate` exits 1 on a fail.
- The removed flags (`--judge`, `--runs`, `--metric`, `--max-judge-calls`, `--plan-judge-calls`, `--changed-since`) give an argparse usage error (exit 2).
- Remove every judge reference from SKILL.md and the CONVENTIONS template.

Reason: the judge could not run usefully on wikis with large sources. Grounding refused any page whose text plus cited sources was too large, and one such page made the whole metric score 0. The contradiction check joined all page bodies and silently cut the text, so pages after the cut were never compared. Nothing replaces the semantic check for now; design a new one later instead of adapting this one.

**Acceptance checks**
1. `eval.py --judge x` exits 2.
2. A clean wiki gives score 1.0, a pass, and a run file.
3. One broken body link makes `--gate` exit 1.
4. A threshold of 0.5 in `thresholds.json` changes the verdict.

## 4. WP2: Page record shape (OKF 0.2+, scaffold at 0.3)

### 4.1 Which rules a wiki gets

- The root `index.md` frontmatter declares `okf_version`. A wiki that declares 0.2 or later gets these rules. Any other wiki is refused with `OKF_VERSION_UNSUPPORTED` and `{path, found, supported: ">=0.2"}`. Switch this gate on only after WP9 has migrated your existing wikis, because a wiki that declares 0.2 but still uses the old fields fails lint until it is migrated. When the gate refuses a wiki:
  - lint exits 2;
  - render, the compiler, snapshot and the migrations raise;
  - the write tools refuse.
- At 0.3 or later:
  - `log.md` has no frontmatter;
  - the root `index.md` carries only `okf_version`, `title`, `description`, `license` and `x-*` keys;
  - an `index.md` that is not at the root carries no frontmatter.
- New wikis are scaffolded at `okf_version: "0.3"`. Pin `docs/okf/SPEC-0.3.md` beside your SPEC-0.2, taken from the upstream OKF repository.

### 4.2 Base schema

The base schema ships in the package (for example `schemas/base.yaml`), and a wiki cannot change it.

| Field | Type | Required | Notes |
| --- | --- | --- | --- |
| `type` | string | yes | Also names the page's template and type schema |
| `title` | string | yes | |
| `description` | string | yes | One line |
| `resource` | string | no | |
| `tags` | list of string | yes | Each tag matches `[a-z0-9_-]+` |
| `status` | `draft` / `stable` / `deprecated` | yes | A reader treats a missing value as `stable`, and returns an unknown value lowercased, never as stable |
| `generated` | `{by: actor, at: datetime}` | yes | Who wrote the content, and when |
| `verified` | list of `{by, at}` | no | A single mapping counts as a list of one |
| `stale_after` | datetime | no | |
| `sources` | list of `{id, resource (required), title, author, usage_count, last_modified, usage_window}` | no | Ids are unique. The first entry is the main source |
| `usage_window` | `{from, to}` | no | |
| `superseded_by` | string | no | Must name a `.md` page in the wiki (error). Warn when the page is not `deprecated` |
| `x-llmwiki-owner` | actor | yes | |
| `x-llmwiki-category` | string | yes | The `index.md` section that lists the page |
| `x-llmwiki-mentioned_in` | list of path | no | Each path must exist |
| `x-llmwiki-knowledge_state` | `current` / `historical` / `superseded` / `contradicted` / `weak` / `inferred` / `unspecified` | no | |
| `x-llmwiki-temporal_claim_revisions` | list of map | no | Your temporal parser checks the contents |
| `x-llmwiki-kind`, `x-llmwiki-aliases`, `x-llmwiki-relations` | | no | Ontology fields, see WP5 |

- Deprecated entries stay in the base schema, because schemas only grow. Each of `owner`, `category`, `mentioned_in`, `knowledge_state` and `temporal_claim_revisions` has `replaced_by` set to its prefixed name. `created` is deprecated with no replacement. A page that uses any of them gets `schema_deprecated_field`.
- `x-llmwiki-identity` (`{project_id, aliases, remotes}`) is declared in the `project` type schema. Only the top-level key carries the prefix. The keys inside it do not.
- Tool output keeps the bare names `category` and `owner`. They are output fields, not frontmatter.

**Datetimes.** A datetime has an explicit UTC offset, or is a date only, which means midnight UTC. A datetime with no offset is invalid (`okf_datetime`).

**Actors.** An actor is `<scheme>:<id>`, where the scheme matches `[a-z][a-z0-9+.-]*`. `human`, `team` and `process` are OKF's own schemes, and other schemes are valid. Only `human:` counts as human. An agent is written `<tool>/<version>`, for example `codex/<model>`.

**Trust tier.** Only "current" verifications count. A verification is current when its `at` is at or after `generated.at`. With no `generated`, all verifications count. With an unreadable `generated.at`, none count.
- No current verification gives `unverified`.
- Any current `human:` verification gives `human-reviewed`.
- Otherwise the tier is `machine-confirmed`.

**Staleness.**
- A page is stale when now ≥ `stale_after`.
- A page with no `stale_after` is never stale.
- Staleness is computed when the page is read and is never stored. `wiki.html` computes it in the browser at view time.

**Other lint rules.**
- Every `[^id]` footnote in a page body names a `sources` id. Footnotes inside code are ignored, and files under `sources/` are exempt.
- A body larger than 120 KiB gives a warning.
- A markdown file under `sources/` is checked against the base schema only. It needs only `type` (by convention `Reference`), `title`, `resource` and `generated`. After you save a source, never change its content.
- The log has one `## YYYY-MM-DD` heading per day, newest day first. Under each heading there is one bullet per change, newest first: `* **Update**: path — note (actor)`. Lint checks the headings and their order.
- Index entries have the form `* [Title](link) - description`.
- The in-place OKF check must accept the upstream OKF v0.3 sample bundles. Keep them as test fixtures.

### 4.3 Type schemas

- **Location.** `_templates/<type>.schema.yaml` in the wiki. The file name must match `type:`, otherwise the error is `schema_invalid`.
- **Top-level keys:** only `type`, `directory`, `fields` and `stale_after_days`.
- **Field keys:** only `index`, `name`, `type`, `required`, `description`, `values`, `items`, `fields`, `deprecated` and `replaced_by`.

```yaml
type: policy
directory: policies
fields:
  - {index: 1, name: policy_state, type: enum, values: [proposed, in_force, retired], required: true, description: Where the policy is in its life}
stale_after_days: 180
```

**Parse rules.**
- Field types are `string`, `int`, `double`, `bool`, `datetime`, `enum`, `array`, `map` and `record`.
- An array needs `items`, and an item cannot be an array. A map may have `items`.
- An enum needs `values`, with no repeats.
- A record needs `fields`.
- `index` is a whole number from 1 and unique at its level. Names are unique.
- `replaced_by` is allowed only on a deprecated field.
- `directory` is one folder name that matches `[a-z0-9][a-z0-9-]*`.
- `stale_after_days` is a whole number of 1 or more. A type without it never goes stale. The package has no default windows; the scaffold sets one window for each type.
- A string field accepts an unquoted YAML date as text.

**How lint uses them.**
- Pages are closed. A page is checked against the base fields plus its own type's schema. A type with no schema allows only the base fields.
- The codes are `schema_unknown_field`, `schema_missing_field`, `schema_type`, `schema_enum` and `schema_deprecated_field`.
- When a type schema declares a base field again, lint reports `schema_conflict`.
- When a schema issue and a record issue name the same field, lint reports only the schema issue.

**Schemas only grow.** Lint compares each schema with its committed version (`git show HEAD:<path>`). It reports:
- `schema_field_removed`;
- `schema_index_changed`;
- `schema_type_changed` (type or items), checked recursively into records;
- `schema_enum_value_removed`.

When lint cannot check growth (no git, never committed, or the committed copy does not parse), it reports `schema_growth_unchecked` at severity `info`.

**Folders for the write tools.**
- A wiki with no schema files gets the default layout: `project` in `projects`, `pattern` in `patterns`, `entity` and `concept` in `entities`, `work-history` in `work-history`.
- A wiki with schema files has exactly the types those files declare. Each type lives in the folder its `directory` names, or in its default folder when `directory` is missing.
- A type is "unplaced", and the write tools neither create nor edit its pages, when:
  - it has no folder;
  - its folder is reserved (`sources`, `scripts`, `evals`, the meta folders, or the configured source folder);
  - it is `project` and its folder is not `projects`.

**Concept fallback.** When a wiki has neither `concept.md` nor `concept.schema.yaml`, the write tools give concept pages the entity folder, template, window and fields. Lint does not apply this fallback, so a concept page with no concept schema is checked against the base fields only.

### 4.4 Issue shape

A lint issue is `{file, check, detail, field?, severity?}`. The severity defaults to `error`; the others are `warning` and `info`. Lint exits 0 even when it finds issues, with two exceptions: temporal-history issues exit 1, and an unsupported wiki exits 2.

### 4.5 `stamp`

`llm-wiki stamp --wiki <root> --by <actor>` sets the record fields on pages that a person or agent changed by hand, outside the write tools.

- **Pages it looks at.** Bundle `.md` pages that differ from `HEAD`, plus untracked pages. It leaves out:
  - `index.md` and `log.md`;
  - operating files (`wiki-agent.md`, `CONVENTIONS.md`, `README.md`, `CLAUDE.md`, `AGENTS.md`, `GEMINI.md`, `_templates/`, `scripts/`, `evals/`, paths that start with a dot);
  - symlinks, and paths that resolve outside the wiki.
- **Pages it skips, each with a reason:**
  - sources;
  - pages with no frontmatter;
  - pages whose body did not change (a frontmatter-only change);
  - pages whose `generated` already changed since the last commit;
  - new pages that carry their own `generated`, different from the template's;
  - pages whose type schema is invalid.
- **A stamped page** gets `generated: { by, at: <file mtime, local offset> }` on one line, and `stale_after` set to that time plus the type's window. It never touches `verified`.
- **Locking.** It takes the same write lock as the write tools. When the lock is held, it fails with `WIKI_BUSY`.
- **Output.** It prints `{ran, reason, stamped:[{page, at, stale_after|null}], skipped:[{page, reason}]}` and exits 0. On a wiki that is not OKF 0.2+, or not in git, it gives `ran: false` with a reason. A bad actor gives `INVALID_INPUT`.

Reason: on a real wiki, the old timestamp moved in only a small fraction of the commits that edited a page's body. Hand edits do not stamp themselves, so stamp needs a hook that runs it (section 13).

**Acceptance checks**
1. A hand-edited body gets `generated.at` equal to the file mtime, and `stale_after` equal to that time plus the window.
2. A frontmatter-only change is skipped. A source file is skipped.
3. A folder that is not in git gives `ran: false`.
4. `verified` is never changed.

### 4.6 `migrate --to x-prefix`

The command is `llm-wiki migrate {inspect|dry-run|verify|apply --plan-hash H} --wiki <root> --to x-prefix`. Use your existing receipt, backup and rollback flow.

- **The plan.** `inspect` and `dry-run` return `{kind: "prefix_migration_plan", plan_hash, renames, blockers, counts{pages, sources, templates, schemas, config}, operations[{path, action, before_sha256, after_sha256}]}`.
- **Blockers:**
  - the wiki is not in git;
  - target files have uncommitted changes;
  - a page carries both the old and the new name;
  - a schema file is not laid out as `fields:` followed by `  - index:` blocks.
- **Page, template and source frontmatter.** The migration renames old keys in the text and deletes `created:` lines. It keeps values, quoting, comments and key order, and it never touches the body of a source.
- **Schemas.** The old field stays at its index, loses `required`, and gets `deprecated: true` and `replaced_by`. The new field is appended at the next free index.
- **`.llm-wiki.toml`.** `[state] field = "knowledge_state"` becomes `"x-llmwiki-knowledge_state"`.
- **`verify`.** For each changed file:
  - when you put the old names back, the result equals the file from before, byte for byte, without the dropped `created` lines;
  - the parsed YAML values equal the values from before.

  It also checks that no page still has an old or dropped name, and that lint reports nothing above `info`.

Wikis that still use the old fields of section 2 (for example `timestamp` or `source`) need a different migration first. WP9 covers it.

**Acceptance checks**
1. After `apply`, pages have the prefixed keys and no `created`.
2. A schema keeps the old field as deprecated, and the new field is at the next index.
3. `verify` passes, and `rollback` restores the files byte for byte.
4. A page that carries both names blocks the plan.

### 4.7 Trust and staleness on read

- `wiki_get_page` and the `wiki_query` rows add `trust`, `last_changed` (`generated.at`), `stale_after` (an ISO string, or `""`) and `stale` (a bool, computed at read time).
- `scripts/query.py --stale N` lists the pages that are N or more days past `stale_after`. N = 0 lists every stale page.
- Render puts `trust`, `last_changed`, `stale_after` and `stale_after_malformed` on each page.
  - The page view shows a trust badge, "changed <date>", and then one of: "stale since <date>", "stale_after is unreadable" or "fresh until <date>".
  - The home list shows a "stale" badge, which the browser computes when the page is viewed.

**Acceptance checks for WP2 overall**
1. A `human:` verification dated before `generated.at` gives `unverified`. One dated after it gives `human-reviewed`. Only `process:` verifications after it give `machine-confirmed`.
2. A page with no `stale_after` is never stale. A date-only value means midnight UTC.
3. A datetime with no offset gives `okf_datetime`.
4. An unknown key gives `schema_unknown_field`. A bad enum value gives `schema_enum`. A missing `x-llmwiki-owner` gives `schema_missing_field`.
5. When you delete a field from a committed schema, lint reports `schema_field_removed`.
6. A file `x.schema.yaml` that declares `type: y` gives `schema_invalid`.
7. A wiki at OKF 0.1, or with no version, makes lint exit 2.
8. The upstream v0.3 sample bundles pass the in-place OKF check.

### 4.8 What the scaffold creates

The scaffold skill asks for the wiki's purpose, its primary page types, and the actor who answers for its pages (`human:<id>` or `team:<id>`). For each type it also decides the type's own fields (only fields that pages will be filtered or searched on) and its staleness window (days for pages about current state, months for reference material, none for records that do not age, such as decisions or history). It then creates:

| File | Content |
| --- | --- |
| `index.md` | Root frontmatter `okf_version: "0.3"`, `title`, and a one-sentence `description`. Then one empty catalog section for each primary type and one for entities, with a commented example entry |
| `log.md` | A `## YYYY-MM-DD` heading for today, with one `* **Initialization**: Created wiki: <files> (<actor>)` bullet |
| `CONVENTIONS.md` | The conventions template, adapted to the wiki's types |
| `wiki-agent.md` | The operating manual: purpose, type and folder map, required sections, and the boundaries (sources never change, every content change sets `generated` and `stale_after`, a write never adds `verified`) |
| Agent pointer file | Only the current host's: `AGENTS.md` for Codex, `CLAUDE.md` for Claude Code, `GEMINI.md` for Gemini CLI. Append to an existing file and keep its content |
| `README.md` | Purpose, folder map, and a quick start with the installed commands |
| `.llm-wiki.toml` | From the template (section 3.1) |
| `_templates/<type>.md` | One page template for each primary type, plus `entity.md` |
| `_templates/<type>.schema.yaml` | One schema for each primary type and one for `entity`. Each schema names its `directory`, lists its own fields (`fields: []` when it adds none), and sets `stale_after_days` unless the type does not age. A type schema never declares a base field again |
| Content folders | One for each primary type, plus `entities/` and `sources/`, each with a `.gitkeep` |
| `scripts/` | The five thin adapters (section 3.2) |

**Template frontmatter order:** `type`, `title`, `description`, `tags`, `status: draft`, `x-llmwiki-owner`, `x-llmwiki-category`, `generated` (with the scaffold's own time), then the type's own fields with a sensible starting value. A template leaves out `verified`, `stale_after` and `sources`; a page gets them when it is checked, written or derived. A template's `##` headings are the page type's required sections.

**The entity template** has `type: entity`, `x-llmwiki-category: Entities & Concepts` and `x-llmwiki-mentioned_in: []`. Its required sections are `What It Is`, `How We Use It` and `Where It Appears`. Concept pages use the same template with `type: concept`.

**Acceptance check.** A new wiki that a fresh agent scaffolds lints clean on the first run, and its render, eval and query adapters all run.

## 5. WP3: MCP write tools

Before WP3, WP2 must be done: the write tools need the record parser, the actor grammar and the type schemas.

### 5.1 Opt-in and the caller

- **Opt-in.** A wiki opts in with `.llm-wiki.toml`:
  ```toml
  [writes]
  enabled = true
  ```
  A value that is not a bool makes the config invalid. The default is off.
- **The caller.** The server takes the caller from its own working folder, and no tool argument names a project. So the client must start one stdio server for each session, in the session's workspace folder.
  1. The repo root is `git rev-parse --show-toplevel`, or the folder itself outside a repo.
  2. The remotes come from `git config --get-regexp '^remote\..*\.url$'`.
  3. Each remote is normalised to `host/path`. This drops the scheme, the user, the port and `.git`, accepts scp-style addresses, and lowercases the result. Local paths are ignored. Cap the number of remotes and the alias length.
  4. The directory alias is the repo root's folder name.
- **Matching.** The caller is matched against the project pages' `x-llmwiki-identity`: remotes first, then the alias against identity `aliases`. More than one match is `ambiguous`, which counts as no project. The status is `matched`, `ambiguous` or `unknown`.
- **The writer.** `project:<id>` when matched, else `folder:<alias or "unknown">`.

### 5.2 Who may write what

The server checks these rules in order:

1. `index.md` and `log.md` are server-only (`server_only`). Only the write pipeline changes them.
2. The path must be relative, end in `.md`, contain no `..`, be exactly one folder deep, and be in a type folder or in `review-feed/` or `hygiene-log/`. Anything else is `not_writable`. So `sources/`, `scripts/`, `evals/` and `_templates/` have no write tool, and they stay hand edits.
3. Creating a page in `projects/`:
   - is allowed (`new_project_page`) for a session with no project;
   - is refused for a project session (`project_session_cannot_create_project`).
4. A page's owners are found from:
   - the project identity that the page holds;
   - the page's `projects:` list;
   - for a page in `projects/` that does not parse, the owner `unknown`, so nobody may write it;
   - for `review-feed/<id>.md` and `hygiene-log/<id>.md`, the project whose id is the stem with `-` changed to `_`, if that project exists. `_global.md` is shared.
5. The rule that applies:
   - `shared_page` when the page has no owner;
   - `own_project` when the caller's project owns it;
   - otherwise `no_project` (the caller has no project) or `other_project`.

   A ledger grant (WP4) can override only `no_project` and `other_project`.

### 5.3 The write pipeline

Every write tool runs the same steps:

1. Check the opt-in, the log note, the OKF version and the model. Take `now` once.
2. Take an exclusive `flock` on `<wiki>/.llm-wiki/write.lock`, and wait up to 30 seconds (`WIKI_BUSY`).
3. Resolve the caller and decide. On a refusal, check the ledger.
4. Check `PAGE_EXISTS` or `PAGE_NOT_FOUND`.
5. Run lint (`--json`) and keep the issue set.
6. Keep the bytes of the page, `index.md` and `log.md`.
7. Apply the change, and stamp `generated: { by: <actor prefix>/<model>, at: now }` and `stale_after = now + window`. A write never adds `verified`.
8. Refuse a change to `type`, `x-llmwiki-identity` or `projects` (`OWNERSHIP_FIELD_CHANGED`).
9. Write the page.
10. Update the index line `* [title](./path) - description`:
    - change it only when the title or description changed;
    - put a new page in sorted order under its folder's heading, else a default heading for the folder, else its category, else "Other".
11. Insert the log line at the top of today's `## YYYY-MM-DD` section, and open that section above older days. The line is `* **Update|Creation|Verification**: <page without .md> — <note> (<actor>, from <writer>[ via grant <hash12> on <target>])`.
12. Run lint again. If there is any issue that was not there before, restore every kept file byte for byte (delete the page if it was new) and fail with `LINT_REGRESSION`. Any other exception restores the files too.
13. Render, still under the lock. The result's `rendered` is the exit status.

The pipeline does not commit to git. Committing is the host's job (section 13).

### 5.4 Tools

**Result shapes.**
- On success the text content is a fixed marker, and `structuredContent` holds the payload with a `kind`. Say in each tool's description that `structuredContent` is authoritative.
- On failure `isError` is true, the text is `CODE: message`, and `structuredContent` is `{error:{code, message, details}}`.
- An unexpected exception gives `UNEXPECTED_ERROR` with `details.type`.

**Write result** (`kind: write`): `page`, `action` (`update` | `create` | `confirm`), `writer`, `rule` (`own_project`, `shared_page`, `new_project_page` or `ledger_grant`), `log_line`, `lint_before`, `lint_after` (issue counts) and `rendered`.

**Common inputs.** Every write tool takes:
- `alias`: the wiki;
- `log_note`: one line, 1 to 300 characters;
- `model`: required. It must not contain `/`, and the actor it makes must parse as an agent actor.

**`wiki_write_scope(alias)`** (`kind: write_scope`) answers even when writes are off. It returns:
- `writes_enabled`;
- `writer`;
- `project`: the resolution, with its candidates when ambiguous;
- `project_page` and `project_page_sections` (the `##` headings);
- `may_edit`: every existing page the caller may edit as its own project, or through a live ledger grant. A broken ledger allows none.
- `shared_dirs`;
- `may_create`;
- `page_types` (type to folder);
- `unplaced_types` (type to reason).

**`wiki_edit_page(alias, page, old_text, new_text, log_note, model)`** replaces exactly one occurrence. It fails with:
- `EDIT_NO_MATCH` when the text is not there or is empty;
- `EDIT_AMBIGUOUS` when the text occurs more than once (`details.matches` gives the count).

**`wiki_append_section(alias, page, section, text, log_note, model)`** adds a paragraph at the end of `## section`, before the next `## `, after it trims trailing blank lines. Empty text gives `INVALID_INPUT`. A missing section gives `SECTION_NOT_FOUND`, with `details.sections`.

**`wiki_create_page(alias, type, title, description, body, log_note, tags?, model, fields?, sources?)`**
- **Path.** `<type folder>/<slug>.md`. The slug is lowercase, each run of characters other than `[a-z0-9]` becomes `-`, and the slug is at most 80 characters.
- **Frontmatter order:**
  1. `type`, `title`, `description`, `tags`, `status: draft`;
  2. the owner field if the template has one, then the category field;
  3. `generated`, and `stale_after` when the type has a window;
  4. `sources`, then the other template fields, then `fields`.
- **`fields`** may hold only the fields the type schema declares, plus the ontology fields when the wiki has an ontology. Anything else gives `INVALID_INPUT` with the list of allowed fields.
- **The body** must hold every `##` heading of the type's template, otherwise `MISSING_SECTIONS` (`details.missing`).
- **A project page** gets its identity from the caller: `project_id` is the folder name in snake case, `aliases` is `[folder]`, and `remotes` is the normalised remotes.
- **Errors:**
  - `TYPE_HAS_NO_FOLDER`;
  - `INVALID_INPUT` for an unknown type (`details.types`), or for a title or description that is empty or longer than one line;
  - `PAGE_EXISTS`;
  - `TYPE_SCHEMA_INVALID`.

**`wiki_confirm_page(alias, page, log_note, model)`** records that the agent checked the page against live evidence and found it still true.
- It appends `{ by: <actor>, at: now }` to `verified`. If the page has no `verified` list, it inserts one after `generated`.
- It renews `stale_after` from the type's window.
- It does not change `generated` or the body.
- The action is `confirm` and the log verb is **Verification**.
- A page with no frontmatter gives `NO_FRONTMATTER`.

**`wiki_relate`** is in WP5.

**Refusals that every write tool shares**
- `WRITES_DISABLED`. The message tells the user to set `[writes] enabled = true`.
- `OKF_VERSION_UNSUPPORTED`.
- `MODEL_REQUIRED`.
- `INVALID_INPUT`.
- `PAGE_NOT_FOUND`.
- `WIKI_BUSY`.
- `OWNERSHIP_FIELD_CHANGED` (`details.fields`).
- `LINT_REGRESSION` (`details.new_issues`).
- `LINT_FAILED`: lint did not return JSON.
- `WRITE_FORBIDDEN`. Its details hold `rule`, `writer` and `owner_projects`.
  - When the rule is one that a grant can override, the details also hold `ledger_target` and `next_step`, and the message repeats the next step. The target is `project:<owner>` when there is exactly one known owner, else `page:<path>`.
  - When the ledger is broken, the message adds the ledger's problem.

### 5.5 Acceptance checks

**Opt-in and caller**
1. A wiki without the opt-in refuses every write with `WRITES_DISABLED`. `wiki_write_scope` still answers, with `writes_enabled: false`.
2. `git@Host:Grp/Repo.git`, `https://user@host/grp/repo.git` and `ssh://git@host:2222/grp/repo` all normalise to `host/grp/repo`.
3. A folder whose remote matches project X resolves to `project:X`. A folder that matches two projects is ambiguous and writes as `folder:<name>`.

**Ownership**
1. A project session can edit its own page and shared pages. On another project's page it gets `WRITE_FORBIDDEN`, which names the owner and the `ledger_target`.
2. A session with no project can create a project page, and the page's identity is filled from the repo. The same session cannot edit an existing project page.
3. `index.md`, `log.md` and `sources/` are always refused.
4. An edit that changes `type` or the identity gets `OWNERSHIP_FIELD_CHANGED`.

**Pipeline**
1. A write that deletes a required section returns `LINT_REGRESSION`, and the page, the index and the log are byte-identical to before.
2. Two processes that write different pages at the same time both succeed, and the index and the log hold both entries.
3. After a write:
   - `generated` and `stale_after` are renewed, and `verified` did not change;
   - there is one log line under today's date, naming the actor and the writer;
   - the index line changed on a create or a new title;
   - `lint_after` ≤ `lint_before`;
   - `rendered` is true.
4. `wiki_confirm_page` adds a `verified` entry and changes neither `generated` nor the body.
5. `wiki_create_page` with an undeclared field, or with a template section missing, is refused.

## 6. WP4: Write ledger and the access dialog

A refused write names a target. The agent then asks for access, and **the user** answers in a dialog that the model cannot see or answer. When the user accepts, a grant goes into an append-only ledger that is hash-chained, and that grant covers later writes too.

### 6.1 Files

All the files are in `<wiki>/.llm-wiki/`:
- `write-ledger.jsonl` holds one event per line, and each event is fsynced on append.
- `write-ledger.head` holds `{"events": N, "head": "<last hash>"}`. It is written to a temporary file, then moved into place with `os.replace`.
- `write-ledger.lock` is an `flock`: shared for reads and exclusive for appends. The wait is 30 seconds, then `LEDGER_BUSY`.

### 6.2 Events

An event has these fields:
- `seq`, counted from 1;
- `event`: `grant` or `revoke`;
- `writer`, `target`;
- `at`: local ISO time with its offset, to the second;
- `approved_by`;
- `approval`: `elicitation` or `cli`;
- `reason`;
- `prev`: the previous event's hash. The first event uses 64 zeros.
- `hash`: SHA-256 of the canonical JSON of every other field (keys sorted, compact separators, no ASCII escaping).

**Verification.** Each line must:
- parse;
- have `seq` equal to its line number and `prev` equal to the previous hash;
- have a known event kind and string fields;
- have a matching hash.

The head file must also match the line count and the last hash. This catches a removed last line, which the chain alone misses. A failure gives status `broken`, with the line and the problem. When both files are missing, the status is `absent`.

**Folding.** A grant sets the (writer, target) edge, and a revoke removes it. A second grant of a live edge returns the existing edge and appends nothing.

**Values.**
- The writer is `project:<id>` or `folder:<name>`, printable, at most 200 characters.
- The target is `project:<id>` for a project that exists, or `page:<folder/file.md>` for an existing page other than the index and the log.
- The reason is one line of 1 to 300 characters (0 to 300 for a revoke).
- A grant allows a write when its target is `page:<page>`, or `project:<one of the page's owners>`.

### 6.3 Tools

**`wiki_request_write_access(alias, target, reason)`** (`kind: write_access`) returns:
- `outcome`: `granted`, `already_granted`, `declined` or `cancelled`;
- `writer`, `target`;
- `edge`: `{writer, target, approved_by, approved_at, reason, approval, grant}`;
- `next_step`: a fixed sentence for each outcome.

It refuses with:
- `ELICITATION_UNSUPPORTED`. The message holds the terminal command for the user, and the details hold the writer, the target, the command and the protocol.
- `ACCESS_NOT_NEEDED`. The base rules already allow the write.
- `ACCESS_NOT_GRANTABLE`.
- `INVALID_TARGET`, `INVALID_INPUT`, `LEDGER_BROKEN` and `WRITES_DISABLED`.

**`wiki_ledger(alias)`** is read-only (`kind: write_ledger`). It returns `status`, `events`, `edges[]`, `problem` and `line`.

### 6.4 The dialog

- Use MCP **form elicitation** with no fields. The dialog's own Accept and Decline are the answer. The question text is "Allow <writer> to write <target>?\nReason given: <reason>".
- Use the MCP Python SDK v2's resolve/elicit route. That route sends a mid-call elicitation on protocol `2025-11-25`, and puts it inside the tool result (`inputRequests` / `requestState`) on `2026-07-28`. It is known to work on `mcp` 2.3.0. Check the version in your venv, and upgrade if the route is missing or behaves differently.
- The server asks nothing when a live edge already exists, when the request is refused, or when the client cannot do form elicitation. In those cases it returns `already_granted`, the error, or `ELICITATION_UNSUPPORTED`.
- On Accept, the server checks the request again and appends the grant, with `approval: elicitation` and `approved_by` set to the OS user.
- **A late answer.** The SDK seals the request state for 10 minutes and then rejects an answer as `invalid_request_state`. For this one tool, catch that rejection and run the call again with a fresh dialog. Put this note before the dialog text: "Your answer to the last dialog couldn't be used, most likely because it was open for more than 10 minutes. Nothing was granted, so here is the same question again." Nothing is granted without a fresh Accept.
- **The model must not be able to answer the dialog.** Before you rely on it, confirm in your client that the user sees the dialog and the model does not. If your client cannot do this, use only the CLI route below.

### 6.5 CLI

Every command needs `--wiki`. Errors go to stderr as JSON `{error:{...}}`, with exit code 2.

- **`ledger list`** prints the ledger with its edges.
- **`ledger verify`** prints the same without the edges. Both commands exit 3 when the ledger is broken, else 0.
- **`ledger grant --writer W --target T --reason R`**
  - It checks the target, then requires a TTY. With no TTY it fails with `NEEDS_TERMINAL`.
  - It asks "Grant W write access to T? Type <name> to confirm: ", where `<name>` is the part of the target after the colon. A wrong answer gives `NOT_CONFIRMED`.
  - It writes `approval: cli`.
- **`ledger revoke --writer W --target T [--reason R]`**
  - An unknown edge gives `NO_SUCH_GRANT`.
  - `approved_by` is the OS user when a person runs the command. When an agent session runs it, `approved_by` names that session (section 13).

### 6.6 Tamper handling

- A broken ledger refuses only the writes that rely on a grant. Writes under the base rules still work.
- `doctor` reports: "write ledger failed verification at line N: …; every ledger-based write is refused until it is repaired".
- The hash chain only **detects** tampering. To **prevent** it, the host must stop agents from editing the ledger files and from running `ledger grant` (section 13).

### 6.7 Acceptance checks

1. Grant, then revoke, then grant again gives one live edge.
2. In each of these cases `verify` reports broken and exits 3: you edit a line, remove a line (including the last), or insert a line. Writes that rely on a grant are then refused, writes under the base rules still work, and `doctor` reports the break.
3. Elicitation, on both protocol routes:
   - Accept writes a grant, and a retried write succeeds with `rule: ledger_grant` and "via grant" in the log line;
   - Decline or Cancel leaves the ledger unchanged;
   - a client without elicitation gets `ELICITATION_UNSUPPORTED` with the command.
4. An answer after the state expires gets the question again with the note, and nothing is granted.
5. `ledger grant` with no TTY fails with `NEEDS_TERMINAL`. A wrong typed name fails with `NOT_CONFIRMED`.

## 7. WP5: Opt-in ontology with typed relations

### 7.1 The ontology file

- **Opt-in.** A wiki opts in when it has `_templates/ontology.yaml`. When the file is missing, lint, render, the graph and the tools behave as before. The one exception is `ontology_missing`, below.
- **Top-level keys:** only `version` (must be 1, defaults to 1), `description`, `classes` and `predicates`. `classes` and `predicates` are non-empty lists.
- **Class keys:** `id`, `label`, `description`, `parent`, `types`, `deprecated` and `replaced_by`.
  - The id is snake_case (`^[a-z][a-z0-9_]*$`).
  - The root class is `thing`, with no parent. Every other class has a declared parent, and the parent chain has no loop.
  - `types` lists the page types whose pages default to this class. Only one class may claim a page type. A page type that no class claims defaults to `thing`.
  - `label` defaults to the id with spaces for underscores.
- **Predicate keys:** `id`, `label`, `description`, `inverse`, `inverse_label`, `domain`, `range`, `cardinality`, `symmetric`, `fields`, `deprecated`, `replaced_by` and `examples`.
  - A predicate has an `inverse` (snake_case) or `symmetric: true`, but not both.
  - `cardinality` is `many` (the default) or `one`.
  - `domain` and `range` name declared classes. Empty means any class.
  - Predicate ids and inverse names are unique across the whole file.
  - `replaced_by` names a declared term.
  - `fields` names type-schema fields whose path values count as statements of the predicate. For example, a `supersedes` list can count as `replaces`.

**Starter ontology** for the scaffold. Scaffolding it into new wikis is not built yet (section 14).

- **Classes:** `thing` (the root). Under it, one class for each page type: `project`, `record` (work-history), `pattern`, `concept`, `entity`. Under `entity`, with no default page type: `tool`, `system`, `data`, `policy`, `person`, `team`, `event`.
- **Predicates:**

| Predicate | Inverse | Domain → range |
| --- | --- | --- |
| `part_of` | `has_part` | thing → project, tool, system, team |
| `uses` | `used_by` | project, tool, system, team, person, pattern → tool, system, data, project, policy |
| `replaces` | `replaced_by` | thing → thing |
| `derived_from` | `source_of` | thing → thing |
| `follows` | `followed_by` | project, tool, system, team, person → pattern |
| `constrained_by` | `constrains` | project, tool, system, data, pattern → policy, system |
| `owned_by` (cardinality one) | `owns` | project, tool, system, data, policy → person, team |
| `informs` | `informed_by` | thing → project, pattern, concept, tool |
| `broader` | `narrower` | pattern, concept → pattern, concept (not transitive) |
| `about` | `subject_of` | record → thing |
| `contrasts_with` | symmetric | thing ↔ thing; the note says how they differ |
| `related_to` | symmetric | any → any; the fallback |

**The file only grows.** Lint compares it with `git show HEAD:_templates/ontology.yaml`. These are errors:
- removing a class or a predicate (`ontology_term_removed`);
- moving a class to another parent, or changing a predicate's inverse or symmetry (`ontology_term_redefined`);
- deleting the file.

Domain and range may change. When lint cannot check, it reports `ontology_growth_unchecked` at `info`.

### 7.2 Page fields

- **`x-llmwiki-kind`** names a class. With no kind, a page's class is its page type's class. A kind must be that class or below it, otherwise `kind_not_allowed`. A kind that is not a class gives `kind_unknown`, with up to 3 suggestions.
- **`x-llmwiki-aliases`** is a list of strings.
- **`x-llmwiki-relations`** is a list of `{predicate, target, note?, since?}`. `since` is a date (YYYY-MM-DD). For example:
  `- { predicate: replaced_by, target: /tools/new-tool.md, note: "for search, from 2026-09-15" }`
- **How statements are read.**
  - A relation is stated once, on either page, and `predicate` may be the inverse name.
  - Each statement folds to one canonical `subject predicate object`. A symmetric predicate puts its two pages in sorted order.
  - A target resolves the same way as a body link: a leading `/` means the wiki root.
  - Only pages inside a folder are in the model. Files at the root and under `sources/` are not.

**Lint errors**
- `ontology_invalid`: the detail lists every problem.
- `ontology_missing`: there is no ontology file, and a page sets a kind or relations. Aliases alone do not cause it.
- `ontology_term_removed`, `ontology_term_redefined`.
- `kind_unknown`, `kind_not_allowed`.
- `relation_malformed`: the entry is not a mapping, lacks a string predicate or target, or has extra keys.
- `relation_unknown_predicate`: with suggestions.
- `relation_target_missing`, `relation_self`.
- `alias_malformed`.

**Lint warnings**
- `relation_domain`, `relation_range`. Symmetric predicates never get them.
- `relation_cardinality`: lint reports it on each page that states one of the extra objects.
- `relation_duplicate`: the same canonical statement twice, including once from each end. The second copy is dropped.
- `kind_deprecated`, `relation_deprecated`: with the replacement.
- `alias_collision`: the alias equals another page's title or alias, with case, punctuation and spacing ignored.

Each issue carries `field`, and its detail names the entry by position (`relations[N]`).

**Graph.** Each statement adds an edge `relation:<predicate as written>` with weight 3.0, from the page that states it. It sits beside `body_link` (1.0) and `mentioned_in` (2.0), so the link tools and the compiler see it.

### 7.3 Tools

Each tool takes `alias`.

**`wiki_ontology(alias)`** returns `{kind: "ontology", enabled, ontology: {source, description, classes[], predicates[]}, coverage, issues[]}`.
- With no file it returns `enabled: false`, and `ontology` and `coverage` are null. It does not refuse.
- An invalid file gives `ONTOLOGY_INVALID {problems}`.

**`wiki_relations(alias, page)`**
- `page` is a path, or a name with exactly one exact match. Otherwise the tool refuses with `PAGE_NOT_FOUND {suggestions}`.
- It returns `{kind: "relations", page, title, page_class, class_path, aliases, relations[], untyped_links[], issues[]}`.
  - A relation is `{predicate, label, page, title, class, direction: outgoing|incoming, stated_on, note?}`, read from this page's end. So an incoming relation shows the inverse name.
  - An untyped link is a body link to a page that has no statement with this page in either direction. It is `{page, title, context}`, where `context` is the line that holds the link, cut to 300 characters.
- Without an ontology it refuses with `ONTOLOGY_MISSING`, and a hint to use the link tools.

**`wiki_resolve(alias, name)`** returns `{kind: "resolve", name, matches[], close[]}`. Use it before you create a page, so that you do not make a second page for the same thing.
- An exact match compares the folded name (case, punctuation and spacing removed) with the title, the aliases, the identity's `project_id` and aliases, and the file name. Each match is `{page, title, class, matched, on}`.
- Close matches are computed only when there is no exact match: difflib with cutoff 0.6, plus any title that contains the name when the name has 4 or more characters. At most 5.
- It needs an ontology (`ONTOLOGY_MISSING`).

**`wiki_relate(alias, page, log_note, add?, remove?, kind?, aliases?, model)`** returns the normal write result and runs the WP3 pipeline. It refuses, in this order, with:
- `ONTOLOGY_INVALID`, `ONTOLOGY_MISSING`;
- `INVALID_INPUT`, when none of `add`, `remove`, `kind` and `aliases` is given;
- `PAGE_NOT_FOUND {suggestions}`;
- for an `add` item:
  - `INVALID_INPUT` for stray keys (the message suggests quoting a note that holds a comma);
  - `UNKNOWN_PREDICATE {predicate, suggestions, allowed}`;
  - `DEPRECATED_PREDICATE {replaced_by}`;
  - `TARGET_NOT_FOUND {target, suggestions}`;
  - `INVALID_INPUT` when the target is the page itself;
  - `ALREADY_STATED {stated_on}`, also when the relation is stated from the other end or twice in one request;
- for a `remove` item: `NOT_STATED {stated}`. A remove must match the predicate as it was written.
- `UNKNOWN_KIND {kind, allowed}`, where `allowed` is the classes that are not deprecated, at or below the page type's class;
- `INVALID_INPUT` when `aliases` is not a list of non-empty strings.

What it writes:
- each relation on one line, as a flow mapping, with whitespace in notes made normal;
- `kind: ""` removes the field;
- `aliases` replaces the whole list, and `[]` removes the field;
- an empty relations list removes the key.

A new domain, range or cardinality warning comes back as `LINT_REGRESSION`, and the write is undone.

**Other surfaces**
- `wiki_create_page` accepts the three ontology fields in `fields` only when the wiki has an ontology.
- CLI: `llm-wiki ontology show|check|coverage|relations|resolve --wiki <path>`. `check` exits 1 on any error.

### 7.4 Coverage and the missing-predicate signal

`coverage()` returns:
- `pages`, `statements`, `by_predicate`, `unused_predicates`, `by_class`;
- `fallback_share`. Keep it, but document that it is not a signal by itself.
- `fallback_groups`: the `related_to` statements grouped by the sorted pair of the two pages' classes. Each group is `{classes: [a, b], count, notes: [sorted non-empty notes]}`, largest first. **This is the signal for a missing predicate**: a class pair that keeps falling back to `related_to` for the same reason needs its own predicate.
- `pages_stating_relations`, `pages_in_relations`;
- `body_links`, `untyped_links`, `untyped_link_share`;
- `pages_with_generic_class`: pages whose class has child classes and that set no kind;
- `pages_with_aliases`;
- `issues`, counted by check.

Coverage appears in `wiki_ontology`, in `llm-wiki ontology coverage`, and in the Ontology view (WP6).

### 7.5 Acceptance checks

1. A wiki with no ontology file lints and renders byte-identical to before. `wiki_ontology` gives `enabled: false`. A page with relations and no ontology file gives `ontology_missing`.
2. Each of these gives `ontology_invalid`: an undeclared parent, a missing inverse without `symmetric`, a duplicate name, a parent loop, a page type claimed twice.
3. After a commit, deleting a predicate gives `ontology_term_removed`, and changing an inverse gives `ontology_term_redefined`.
4. `replaced_by X` stated on page A appears on X, in `wiki_relations`, as incoming `replaces A`. If you state it again from X, you get `relation_duplicate`, and `wiki_relate` refuses with `ALREADY_STATED`.
5. An object outside the range gives a warning. Through `wiki_relate` it gives `LINT_REGRESSION`, and the page does not change.
6. On an entity page, `kind=tool` is accepted. `kind=project` gives `UNKNOWN_KIND` with `allowed`.
7. Two pages that share an alias give `alias_collision`. `wiki_resolve` finds a page through an alias, with case and punctuation ignored.
8. Three `related_to` statements between tool pages and system pages give `fallback_groups[0] = {classes: [system, tool], count: 3, notes}`.

## 8. WP6: Render (`wiki.html`) views

### 8.1 What is always there

These parts do not depend on an ontology:
- The trust and staleness display from section 4.7.
- Render reads the `x-llmwiki-` owner and category fields, and does not show `created`.

### 8.2 What an ontology adds

These parts appear only when the wiki has a valid ontology. An invalid ontology renders as if there were none. With no ontology, the output is byte-identical to the output from before.

- **Embedded data.** The data goes in as `window.WIKI_DATA_ONTOLOGY`, escaped for a `<script>` element: `<`, `>`, `&`, U+2028 and U+2029 become `\uXXXX`. It holds:
  - the ontology;
  - `coverage`;
  - `statements[]` (`{subject, predicate, object, stated_on, stated_as, origin, note?, since?}`);
  - a record for each page (`{page_class, class_path, aliases, relations}`).
- **Page rail.**
  - An "Is a" block shows the class path from the root down, joined with "›", and then "also: <aliases>".
  - A "Relations (n)" list shows each predicate from this page's end, a link to the other page, and the note.
- **Ontology view** (a new navigation button) shows:
  - a stat row: statements; pages that state one / all pages; % of links still untyped; % that fell back to `related_to`; entities with no kind;
  - the "related_to by class pair" table, with a hint line;
  - the class tree, with page counts;
  - the predicates table: id, "⇄ inverse", "domain → range" with a "one" badge, meaning, and use count;
  - the statements table.
- **Relations graph view** (a new navigation button):
  - It draws only the typed statements as a d3 force graph. Nodes are coloured by class and sized by degree. Edges are coloured by predicate, carry arrowheads, and have the title "predicate — note".
  - The right-hand panel has a 3D checkbox, then checkbox legends for predicates and classes that filter the graph.
  - **A click on a node selects it. It does not open the page.** The "Selected" block then shows:
    - the name and the class;
    - each relation as "pred →" or "← pred", with a link to the other node. A click on that link selects that node.
    - an "Open page →" link;
    - a "Hops" slider from 1 to 4.
  - With a node selected, the nodes within the hop range stay at full strength and the others fade. The edges that touch the selected node are drawn thicker.
  - A click on the background (not a pan), or a second click on the selected node, clears the selection.
  - Hovering shows the label and the class. Zoom, pan and drag work, and the graph fits itself to the view when the layout settles.
  - With no statements, the view shows "No typed relations yet."

### 8.3 2D/3D toggle

The existing Graph view and the Relations graph both get a 2D/3D toggle.
- The 3D graph replaces the SVG, and it is built the first time a user switches 3D on.
- It uses `3d-force-graph` 1.80.2 and `three` 0.187.0, loaded lazily as ES modules from esm.sh, with `deps=` pinning one build of three.
- Both renderers share the same style functions. Filters, selection, hops, labels, arrows and the Graph view's sliders behave the same way in both.
- Labels are text sprites, and drawing pauses while the view is hidden.
- d3 v7 and minisearch@6 stay as before, loaded from CDNs and not vendored.

### 8.4 Known faults to avoid

- The error text for a failed 3D load must name the CDN that the libraries really come from (esm.sh).
- The older `WIKI_DATA` embed is not escaped for `<script>`, so a page body that holds `</script>` can break `wiki.html`. Escape both embeds.
- Put the ontology parts into the page through real template slots, not by exact string replacement on the finished HTML.

### 8.5 Acceptance checks

1. With an ontology, the HTML has the `ontology` and `relations` navigation buttons and views, and the rail blocks. A note that contains `</script>` does not break the page.
2. The Graph view has the 3D toggle and the pinned esm.sh URLs.
3. In the Relations graph, a click on a node lists its relations and does not navigate.
4. Without an ontology, the render is byte-identical to the render from before.

## 9. WP7: Recall eval

The command is `llm-wiki recall-eval --wiki W --questions Q.jsonl --ranker NAME [--ranker ...] [--split dev|test|all] [--k 5] [--json]`. `--ranker` is required and can repeat.

- **The questions file** has one JSON object per line.
  - Required: `id` (unique), `prompt`, and `pages`, a list of wiki-relative paths that may be empty.
  - Optional: `folder`, `split` (`dev` or `test`), `session`, `ts`.
  - A bad line gives `RECALL_EVAL_QUESTION_INVALID` with its line number. `k < 1` gives `RECALL_EVAL_K_INVALID`. An unknown ranker is also an error.
- **Rankers.** A ranker is a function `(question, folder, wiki_root, k) -> [page paths]`, held in a registry so that you can add more. The built-in rankers are:
  - `oracle`: returns the labels;
  - `alphabetical`: the first k content pages, without `sources/`, `_templates/` and `scripts/`;
  - `compile`: the context compiler, with the question's `folder` as the workspace directory alias.
- **Scoring.**
  - A label that names a missing page goes into `label_errors`, and its question is left out of the score (it is not a miss).
  - Each ranker gets `answerable`, `top1`, `topk`, `top1_rate`, `topk_rate`, `mrr`, `no_page`, `no_page_any_result` and `items` (`id`, `split`, `labels`, `ranked`, `rank`).
  - `disagreements`: with two or more rankers, the questions where some rankers found a right page and some did not.
  - The text report shows counts and question ids, never the prompt text.
- **Keep the question set out of the repo.** Real prompts can be private.
- Add one ranker for each recall path that your agent host really uses, so that the eval measures what the agent gets.

**Acceptance checks**
1. `oracle` scores 100%.
2. `alphabetical` on a fixture gives the score you predict.
3. A label for a missing page is reported and left out of the score.
4. `--split dev` filters the questions, and the JSON has the fields above.

## 10. WP8 (optional): Bitemporal knowledge store

Build this only if you want the capability. The target has it as a library with an inspection CLI. No other feature writes to it yet.

- **The store.** A local git repo with no remote, holding three kinds of markdown file:
  - `subjects/<id>.md`: a kind, a name, aliases, and changing **values**;
  - `docs/<id>.md`: documentation whose section ids are stable anchors that stay the same when a heading is reworded;
  - `memories/<id>.md`: a point of at most 600 characters, with `applies_when`, `about`, a required `because` link to a doc section, and an optional `replaces`.
- **Values.**
  - Each value entry holds the fact, the value, whether it is exact, when it became true (possibly unknown), when it was recorded, and the entry it replaces. Nothing is deleted.
  - Text refers to a value as `{{subject.fact}}` (filled in as of the view) or `{{subject.fact@date}}`, and does not copy the value.
  - Writing an exact value out literally is refused, including variants in case and URL encoding.
- **Writes.**
  - Each write is checked and becomes exactly one commit, with both git dates set to the recorded time rounded up to the next second, and a `Knowledge-Store-Write` trailer.
  - Times only move forward.
  - A lock allows one writer at a time, with a 60-second wait.
  - Opening the store fails on a hand edit or on residue from a crash. `recover` discards the residue.
- **Reads.** `at(T)` reads commits only, never the working tree. `build_replay` builds a fresh store from timed writes and stops at the first write that is refused.
- **CLI.** `llm-wiki knowledge init [--replay] | show | list [--kind] | history | recover`, with `--at <ISO time>` on reads.

**Acceptance checks**
1. With writes at T1 < T2 < T3, `at(T2)` equals the state just after T2, and any time before T1 is empty. A reader that reads the working tree must fail this test.
2. A write recorded at 10:00:00.4 is not visible at 10:00:00.5.
3. A replaced value stays listed. A second current value with no `replaces` is refused.
4. When you reword a heading, its section id stays the same. Deleting a section that a memory links to is refused.
5. A hand commit makes `open` fail. `recover` restores a store that a crashed write left behind.

## 11. WP9: Migrate your existing wikis, including the Brain

Every wiki that runs on this repo must reach the target shape. The Brain matters most.

1. **Make a list** of every registered wiki, with its `okf_version`, the frontmatter fields its pages use, its scripts, and its `.llm-wiki.toml`.
2. **Build a migration command** from your current page shape to the shape in section 4. Use the same pattern as section 4.6:
   - `inspect` and `dry-run` show a plan with a `plan_hash`, blockers, counts, and each file's hash before and after;
   - `apply --plan-hash` applies exactly that plan;
   - `verify` checks the result;
   - `rollback` restores every file byte for byte from a receipt.

   The migration must map each old field to its new field, create type schemas from the wiki's templates and from the fields its pages really use, set `okf_version` in `index.md`, convert `log.md` to the dated form, and never change the body of a file in `sources/`. When an old value has no clear new value, the migration reports a blocker. It does not guess.
3. **Rehearse on a copy** of each wiki. After the migration, the copy must lint clean, render, keep every log entry, and keep every source file unchanged.
4. **Migrate the real wiki** in one commit, and keep the receipt.
5. **Update each wiki's own files** so that they match the target: the five script adapters (section 3.2), the `.llm-wiki.toml` providers (section 3.1), `CONVENTIONS.md` and `wiki-agent.md` (the record rules, the write tools, `stamp`, and `wiki_confirm_page`).
6. **For the Brain**, also decide which type schemas and staleness windows it needs. Use short windows for pages about current state, and no window for records that do not age. Opt the Brain in to MCP writes (section 5.1). Give each project page an `x-llmwiki-identity`, so that the write tools can find the caller's project. Add the starter ontology from section 7.1 if you want typed relations.
7. **Switch on the OKF gate** (section 4.1) only when every wiki that you still use is migrated.

**Acceptance checks**
1. On a copy of each wiki, `migrate dry-run` lists every change, and `apply` with the plan hash makes exactly those changes.
2. After the migration, lint reports nothing above `info`, render works, and the number of log entries is the same as before.
3. Every file in `sources/` is byte-identical to before.
4. `rollback` restores the wiki byte for byte.
5. The write tools work on the Brain: `wiki_write_scope` resolves the caller's project, and an edit to a shared page succeeds and is logged.

## 12. Out of scope

Research tools that read one agent host's session transcripts or telemetry are not part of the target. Two generic ideas are worth reusing if a later feature needs them:

- **A judgment cache keyed by a fingerprint of the input**, so that a rerun pays only for new or changed items.
- **A shell-command scanner** that splits a command into commands and words, keeps each word's raw text beside its unquoted value, marks unquoted globs, and reports a command as "cut" when it ends where no whole command can. It matches with a restricted regex subset: literals, classes and anchors, at most one repeat, and no groups or alternation.

## 13. What the agent host must supply

The runtime must not depend on a particular host. Each row below is the host's job.

| Need | What the runtime expects | What the host must supply |
| --- | --- | --- |
| Actor name on writes | Every write tool takes a required `model` input, and the runtime writes the actor as `<prefix>/<model>`. The prefix is a setting | Set the prefix, for example `codex`, and pass the session's model id |
| Caller identity | The server takes the caller from its own working folder | Start one stdio MCP server for each session, in the session's workspace folder |
| User-only grant dialog | MCP form elicitation, which the client must show to the user and not to the model | Confirm that your client does this. If it does not, the runtime returns `ELICITATION_UNSUPPORTED`, and the user grants with the TTY command `ledger grant` |
| Stop agents tampering with the ledger | The hash chain detects tampering. It does not prevent it | A guard that stops the agent from editing `write-ledger.(jsonl|head|lock)`, from running shell commands that name those files, and from running `ledger grant`. If the guard fails, it lets the call through and logs the failure |
| Who revoked | When an agent session runs `ledger revoke` with no TTY, `approved_by` is `<prefix>:<session id>` | An environment variable that holds the session id, and a setting that names it |
| Stamp hand edits and commit | `llm-wiki stamp --by <actor>` stamps hand edits, but something must run it | An end-of-session step that runs `stamp` and then commits the wiki. Known fault: when two sessions overlap, the first to end stamps the other's edits as its own |
| Agent reads the wiki's manual first | Each wiki has a `wiki-agent.md` manual | Make sure the agent loads the manual before its first call to a wiki, for example from the agent's global instructions |
| Scaffold skill | The scaffold writes the host's pointer file and registers the wiki (section 4.8) | The `wikime` skill installed for your host |

## 14. Known limits and open items

These are known limits of the target design. Fix them in your build if that is cheap.

- **Issue positions are fragile.** Lint names ontology issues by position (`relations[N]`). When you remove an earlier entry, the later ones renumber, an old warning looks new, and the write is undone. Key issues by (predicate, target).
- **Narrow domain or range blocks true statements**, because writes roll back on any new warning. The fix is to widen the ontology.
- **Untuned numbers.** The relation edge weight 3.0 and the close-match cutoff 0.6 have no measurement behind them. Three starter predicates (`owned_by`, `broader`, `about`) had no evidence when they were proposed.
- **Similar names.** People confuse the predicate `replaced_by` with the base field `superseded_by`, which marks a retired page. Explain the difference in CONVENTIONS.
- **The ontology was deferred in parts:**
  - inference and transitivity;
  - relations extracted by a model;
  - relations that are valid over time intervals;
  - a JSON-LD export;
  - scaffolding the starter ontology into new wikis;
  - checking temporal-claim predicates against the ontology.
- **Not designed yet: recall gate.** The recall eval has no agreed bar that a new ranker must beat.
- **Not designed yet: precision measure.** A recall measure that also penalises wrong or extra pages was designed but never built.
- **Not proven: agents filling in relations.** It is not shown that agents fill in relations during normal work. The only evidence is one demo, with one agent on one wiki.
- **Possible cleanups.** Check whether your repo has these, and fix them if it does:
  - five separate frontmatter parsers;
  - dead `[compiler]` budget settings;
  - response shapes defined twice;
  - a 330-line `compile_context`;
  - a header splitter that ignores code fences;
  - a ranking without IDF or length normalisation, whose second pass lets any one-term match back in.

## 15. Suggested order

1. **Audit** your repo against every work package (section 0, item 2).
2. **WP1:** small, and it makes every later lint and render change reach all wikis.
3. **WP2:** the record shape. Everything after it depends on this.
4. **WP3:** the write tools, including `wiki_confirm_page`.
5. **WP4:** the ledger and the dialog. First check your client's elicitation (section 13).
6. **WP5, then WP6:** the ontology, then render.
7. **WP7:** the recall eval, at any time after WP1.
8. **WP8:** only if you want it.
9. **WP9:** migrate each existing wiki as soon as WP2 is done, and before you switch on the OKF gate. Run WP9 again for each later package that adds files to a wiki (for example the adapters of WP1, and the ontology of WP5).

After each package, run your full suite and the package's acceptance checks. Lint and render one real wiki of your own, and compare the output with the output from before the change.
