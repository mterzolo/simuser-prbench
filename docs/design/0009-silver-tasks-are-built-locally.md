# 0009: Silver tasks are built locally, not committed

- **Created:** 2026-12-21
- **Related:** [0007](0007-gold-and-silver-labels.md) (gold and silver labels; this doc replaces its "silver tasks are generated and committed" part), [0008](0008-heavy-tier-as-a-ranking-signal.md) (the first silver selection), [0006](0006-php-rfcs-and-the-wiki-asset.md) (PHP specs, proposed in an open PR)

## Summary

Only gold tasks are committed. Silver specs stay in `specs/`. Their tasks
build into `silver/`, which is gitignored:

```bash
uv run simuser-prbench fetch specs/<rfc>.toml   # once per spec, fills data/raw
uv run simuser-prbench build specs/*.toml       # every spec; silver to silver/, gold to tasks/
uv run harbor run -p silver/<task> -a <agent>   # try candidates locally
```

A reviewer who trusts an RFC's labels promotes its spec (`quality = "gold"`
and a `[review]`, as in 0007), rebuilds, and opens a PR with the spec edit
and the new `tasks/` directories. `build` accepts several specs, so
`specs/*.toml` builds the whole candidate pool in one command.

## Context and problem

0007 committed silver tasks to `silver/` so they could be run without a
build. With the first two silver batches that cost:

- **Size.** The first silver batch is 9,890 files. The PHP batch proposed in
  0006 adds 17,176 files and 74 MB, most of it per-task copies of the same
  wiki history.
- **Churn.** Any template or pipeline change regenerates every silver task.
  The PHP source changed one file (`build_forge.sh`) in all 412 existing
  silver tasks.
- **A capped candidate pool.** Committing every candidate is too expensive,
  so batches pick a subset (50 RFCs, 15 PHP RFCs). The specs already hold
  everything needed to build the tasks, and builds are deterministic, so the
  committed tasks add no information the specs lack.

## Goals

- Commit specs for every candidate RFC; commit generated tasks only for gold.
- One command builds every candidate locally.
- Promotion is unchanged: a spec edit plus a rebuild, reviewed in a PR.
- Built silver tasks are byte-identical to what 0007 committed.

## Non-goals

- Changing the gold and silver rules, the spec format or task contents.
- A shared, prebuilt asset that replaces the per-task wiki data (discussed
  separately and deferred).
- Hosting silver tasks anywhere else (a registry, a release artefact).

## Proposed design

- `.gitignore` lists `silver/`, and the committed `silver/` tree is removed.
  `tasks/` stays committed.
- `build` is unchanged in what it writes. Gold specs go to `tasks/` and
  silver specs to `silver/`, which gets its own `dataset.toml` for
  `harbor run -p silver`. `-o` still writes anywhere. Promotion still removes
  the RFC's tasks from the other root.
- `build` takes one or more spec paths and builds them in turn. It exits
  non-zero if any task in any spec fails the leak check. A rejected task
  still goes to `build/rejected/`.
- AGENTS.md and the README describe the local flow and the promotion PR.
- A test asserts that `.gitignore` lists `silver/` and not `tasks/`.

### The promotion PR

It holds the spec with `quality = "gold"` and a `[review]` written by the
reviewer, plus the RFC's tasks in `tasks/` and the updated
`tasks/dataset.toml`. The diff shows what the agent sees in each task, and
that is what the reviewer signs off.

## Alternatives considered

- **Do nothing.** Every new batch and every template change grows the repo by
  thousands of files, and candidates are capped by what is worth committing.
- **Commit a small silver sample.** Still churns, and it leaves the choice of
  sample to whoever builds a batch.
- **Publish silver tasks elsewhere** (a release tarball or registry). That
  adds a publishing step and a second source of truth for content the specs
  already determine.
- **Drop silver specs too, and keep candidates only in the selection data.**
  Spec drafting (participants, evidence, dropped voters) is the work a
  reviewer checks. Keeping it in `specs/` keeps it reviewable and versioned.

## Evaluation and validation

- `pytest`: the routing test (0007) still passes. New tests cover building
  several specs in one call and the `.gitignore` rule.
- `build specs/*.toml -o <dir>` rebuilt the 50 specs (413 entries) in one
  call. Every file is byte-identical to the committed `silver/`. The only
  differences are 15 empty `comments/` directories, which git does not
  store, and `dataset.toml`'s name, which differs under `-o`.
- Model runs: none needed. Task contents do not change.

## Reproducibility

A silver task depends on its spec, the pipeline code and `data/raw`, which
`fetch` fills from GitHub (and wiki.php.net and the Wayback Machine for PHP
specs). `data/raw` was already uncommitted, so rebuilding needs network
access once, as before. The upstream data can change or disappear. A gold
task is committed, so it does not depend on that.

## Risks and mitigations

- **A silver task differs between machines** if `data/raw` was fetched at
  different times. Builds are deterministic for a given cache. Gold is
  the reference, and a promotion PR commits what the reviewer saw.
- **Results reported against silver tasks** cannot be traced to a commit.
  Report the spec's git revision with the run, or promote first.
- **Stale local `silver/`** after a pipeline change. Rebuild; `build` rewrites
  an RFC's directories.

## Rollout and migration

- The committed `silver/` tree is removed from git. Its 50 specs stay in
  `specs/`, and a local rebuild produces the same tasks.
- No task version bump, because no task's contents change.
- Open PRs that add silver tasks (the PHP batch in 0006) keep their specs and
  drop the generated `silver/` files.

## Open questions

- Should CI build every spec, so leak-check failures in candidate specs are
  caught without committing their tasks?
- Should the cost of building the full pool (images per task) be addressed
  with the shared-asset idea, now that every user builds locally?
