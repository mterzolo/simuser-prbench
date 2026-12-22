# Instructions for coding agents

Read `README.md` and the design docs in `docs/design/` (start with
[the index](docs/design/README.md)) first.

## Ground rules

- **Specs are human-owned, and labelled silver or gold.** A silver spec's
  labels come from recorded data and no one has reviewed them; when asked, you
  may draft silver specs from that data. A gold spec names the person who
  promoted it. Never set `quality = "gold"` or write a `[review]`: only the
  reviewer does (docs/design/0007-gold-and-silver-labels.md). Do not invent or
  change vote labels or curator notes unless asked. You may propose a label for
  a human to review.
- **Verifiers are deterministic.** Individual tasks grade an exact vote
  match; distribution tasks grade the distance between predicted and real
  vote counts. Do not add LLM graders unless asked.
- **`tasks/` (gold) and `silver/` are generated.** Change templates or pipeline code, then run
  `uv run simuser-prbench build specs/<rfc>.toml`. Never hand-edit a task.
  Only `tasks/` is committed; `silver/` is gitignored and built locally
  (docs/design/0010-php-rfcs-and-the-wiki-asset.md, "Silver tasks are built locally"). Commit silver specs,
  never silver tasks.
- **Leak-check findings are logged, not used to drop tasks.** They go in the
  task's `issues` metadata by type
  (docs/design/0011-log-task-issues-instead-of-dropping-tasks.md). If a finding
  comes from a bug in the snapshot, persona or template, fix the bug. Only a
  credential blocks: that task is moved to `build/rejected/`.
- **No credentials in task directories.** Anything secret is generated inside
  an image at build time.
- **Cutoffs are strict.** An event at exactly the cutoff is in the future.
- **Builds must be deterministic.** Rebuilding from `data/raw` (not
  committed; `simuser-prbench fetch` fills it) must produce
  byte-identical tasks.

## Comments and docstrings are stateless

Code comments and docstrings describe what the code does and why, as it is
now. They must read correctly to someone who never saw earlier versions.

- No history: not "now", "no longer", "was removed", "we decided", "after the
  refactor", "previously", "for now", "kept minimal for this commit", or
  commit hashes.
- No plans: not "planned", "TODO later", or "future work" in prose. Put open
  work in a design doc's *Open questions*.
- State constraints as facts. Write "GitHub's `author_association` is today's
  value, so it is not shown to the agent", not "we stopped showing the
  association because it turned out to be wrong".
- Point to a design doc when the reasoning is long: `(docs/design/0000-initial-setup.md, "Persona")`.

History, the reasons behind changes, and plans belong in `docs/design/`.
Commit messages carry the change itself. A task's README changelog is
generated release notes for that task, and is the one place in generated
output that records changes.

## Design docs

**When.** Write one before a change that:
- adds or replaces a core component (snapshotting, forge seeding, persona
  building, the verifier, a new RFC source);
- changes a contract others depend on (the spec format, task layout,
  `answer.json`, verifier rewards);
- changes what the agent can see or reach;
- invalidates earlier results, or is hard to reverse.

Bug fixes and behaviour-preserving refactors don't need one. When in doubt,
write a short one.

**Where.** `docs/design/NNNN-short-kebab-title.md`, where `NNNN` is the next
unused zero-padded number. Numbers are never reused. Add one line per doc to
`docs/design/README.md` with its number and title.

**Don't rewrite history.** One doc per decision. When a later change replaces
an earlier design, write a new doc that references it, and add
"Superseded by NNNN" to the old one's Related line. While a change is being implemented, keep its doc in
sync with what is built, and record deviations.

**Template.** Use these sections, as in `0000`:
- the header: Created, Related;
- Summary; Context and problem; Goals; Non-goals; Proposed design;
- Alternatives considered (including "do nothing");
- Evaluation and validation (oracle, probe, lint, leak check, model runs);
- Reproducibility; Risks and mitigations; Rollout and migration (task
  version bumps); Open questions.

Don't invent results: mark unknowns `TBD`. Reference the doc in commit messages.

## Before you finish

```bash
uv run ruff check src tests && uv run ruff format --check src tests
uv run pytest
uv run simuser-prbench build $(grep -l '^quality = "gold"' specs/*.toml)   # regenerate the committed gold tasks
find tasks silver -name task.toml -exec dirname {} + | xargs uv run harbor lint --select ALL
```

Commit any change this makes under `tasks/`. Silver tasks are not committed:
to check a change against them, build the affected specs locally
(`simuser-prbench build specs/*.toml` builds every candidate).

If a change alters what the agent sees in a task, bump that task's major
version; for verifier-only changes, bump the minor version (`TASK_VERSION`
in `taskgen.py` while every task shares one version).

## Commits

Conventional Commits (`feat:`, `fix(<task>):`, `docs:`).
