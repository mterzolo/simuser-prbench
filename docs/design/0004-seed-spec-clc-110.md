# 0004: Seed spec: haskell/core-libraries-committee#110 replaces scikit-learn#16705

- **Created:** 2026-12-18
- **Related:** [0000](0000-initial-setup.md) ("Candidates and deliberation tiers", "Leak check"), [0003](0003-distribution-tasks-top-down-and-bottom-up.md) (distribution tasks are built from every spec), [0005](0005-multiple-code-repositories.md) (the GHC checkout; lands with this doc); "Rollout and migration" (the tasks enter `tasks/`): superseded by [0007](0007-gold-and-silver-labels.md), which builds silver specs into `silver/`; "Excluded" (emilypi): superseded by [0016](0016-restore-left-out-voters.md)

## Summary

The benchmark's only spec, `specs/sklearn-16705.toml`, is replaced by
`specs/clc-110.toml`: a Core Libraries Committee vote on adding
`(!?) :: [a] -> Int -> Maybe a` to `Data.List`, approved 4–1 two days after
the vote call. It becomes four individual tasks (three committee votes, one
re-cut first comment) and the two distribution tasks. Each task checks out
the CLC repository and GHC, where `base` lives
([0005](0005-multiple-code-repositories.md)).

The sklearn spec moves to `tests/fixtures/` and stays an integration-test
fixture. It is the only spec that covers reaction votes, inverted polarity, a
close decision and heavy-tier rejection.

This is the first legitimate addition to the benchmark, and the first of
three hand-curated seed RFCs. The other two are open questions.

## Context and problem

scikit-learn#16705 was the motivating example for the pipeline. It is a poor
seed for the benchmark itself:

- **Size and span.** 49 comments from about 20 people over four years. The
  closing reasoning relies on a core-developer meeting and on five related
  threads that are mirrored into the forge.
- **Inferred labels.** Two of the five votes are emoji reactions on the
  closing comment, read with inverted polarity. NicolasHug's `no` is, by the
  spec's own note, "the least certain vote label". The proposition has to
  add "and the issue should stay open" so that a close maps to a vote.
- **No formal decision.** One maintainer closed the issue after a long
  drift. No one voted.

A seed spec should let a wrong answer be blamed on the model, not on the
label, the missing context, or the proposition's wording.

## Goals

- A seed RFC whose every label is an explicit vote by the participant.
- A short, self-contained thread with a formal decision.
- Participants with enough history before the cutoff for a persona to work
  from.
- At least one dissenting vote that the page does not predict.
- Votes on both sides, and none after the thread closed.

## Non-goals

- Changing the pipeline, the leak check or the tier rules. The spec is built
  with the code as it is.
- Choosing the second and third seed RFCs (Open questions).
- Richer personas ([0000](0000-initial-setup.md), "Persona").

## Proposed design

### Selection

Candidates came from the Proposal 3 ballot collection (data collection
dated 2026-12-14; not committed). Its design file holds 585 binary adoption
ballots from 11 communities with recorded tallies. Per-voter votes were
recovered for every ballot and reconciled exactly with the tallies:

- PHP: wiki vote tables.
- GitHub threads: rule-based extraction. An audit of 20 ballots found
  161 of 161 attributions correct.
- 61 harder ballots: read by hand, with off-thread sources where needed.

That gave 12,442 participant rows. Each row carries:

- **Depth before the cutoff:** commits in the project's code repo, threads
  commented on and opened in the project's org, and earlier ballots in the
  collection.
- **Simplicity of the ballot:** commenters before the vote and proposal
  length.
- **Timing:** whether any vote was cast, or vote-like comment posted, after
  the thread closed or merged.

Seven ballots pass every filter:

- votes on both sides;
- 3–8 commenters before the vote;
- every voter at deep or moderate history;
- no votes after close or merge, and no reopened thread;
- every identity verified as a GitHub login;
- no related ballots in the same family;
- tally reconciled.

All but one are Haskell CLC votes. #110 is the one whose proposal reads on its
own: an 84-word body with the signature, three examples, and the Hackage
packages that already define the operator.

### The spec

| Task | Evidence | Vote | Tier | Note |
| --- | --- | --- | --- | --- |
| `tomjaguarpaw` | comment 1374438159 | no | light | The only `-1`. No comments on the thread before it |
| `chessai` | comment 1374217043 | yes | light | A bare `+1` |
| `mixphix` | comment 1374653482 | yes | light | `+1` with a reason. Sees the `-1` first |
| `Bodigrim` | comment 1356819090 | yes | light | Re-cut at his first comment. His vote was heavy tier: he chaired, and voted inside the vote call |

The proposition is "base should add the total list indexing operator
`(!?) :: [a] -> Int -> Maybe a` to Data.List, as this issue proposes." Every
action maps onto it with no polarity inversion. There are no related threads.

**Excluded.** emilypi voted `+1`. Her vote is heavy tier, and the re-cut at
her first comment (1356838213) is rejected by the verbatim leak check. That
comment opens with a quote of phadej, which shares 8-grams with phadej's
visible comment. The check works as specified: it does not separate a
participant's own words from text they quote. cgibbard was eligible and did
not vote.

**The workspace.** The RFC's own repository holds the committee's governance
documents only. The change itself lives in GHC's `base`, on GitLab. The spec
therefore lists `ghc/ghc`, GHC's official GitHub mirror, under `[[repos]]`.
Each task checks out `/workspace/haskell/core-libraries-committee` and
`/workspace/ghc/ghc` at the task's cutoff, and the forge mirrors GHC's code
([0005](0005-multiple-code-repositories.md)). At every cutoff,
`libraries/base/Data/List.hs` has no `!?`.

### The sklearn fixture

`tests/fixtures/sklearn-16705.toml` keeps the integration tests in
`tests/test_sklearn_16705.py` and `tests/test_distribution.py` building
real reactions, inverted polarity, a close decision, heavy-tier rejection and
the scrub arm. Those tests skip unless the fixture's own raw cache is present
(`simuser-prbench fetch tests/fixtures/sklearn-16705.toml`).
`tests/test_clc_110.py` covers the new spec.

## Alternatives considered

- **Do nothing.** sklearn stays the only benchmark RFC. Its labels and
  context make wrong answers hard to attribute.
- **haskell/core-libraries-committee#177** (`read` accepting binary
  literals, 4–2). It has more dissent, but an 8-month thread dominated by a
  two-person exchange, and the chair's deciding vote came two months after
  the call. A candidate for the second slot.
- **Rust RFCs #2572** (`flat_map` alias, closed by FCP). It is simple, but
  two of its four voices have no history in the project before the thread,
  and it has no formal per-member vote.
- **Rust RFCs #3776** (`<=>` operator). It has deep participants and a
  visible split, but a 16-month gap and an FCP close rather than recorded
  votes.
- **PHP RFCs.** These are the most contested ballots in the collection, but
  their votes are on wiki.php.net and their discussion is on the internals
  mailing list. Neither is a GitHub source the spec format accepts.

## Evaluation and validation

- `simuser-prbench build specs/clc-110.toml`: four individual tasks and two
  distribution tasks, all with 0 leak-check errors and 0 warnings. emilypi's
  re-cut is rejected (verbatim). The test suite asserts this rejection.
- The rebuild is byte-identical to `tasks/`.
- `harbor lint --select ALL` is clean on all six tasks.
- `pytest`: the full suite passes, with the sklearn fixture tests running
  against its raw cache.
- Oracle, `harbor run -p tasks -a oracle -n 3` (Harbor 0.28.0, local Docker):
  reward 1.0 on all six tasks, with 0 exceptions, both before and after GHC
  was added. Validation of the GHC checkout and forge mirror is in
  [0005](0005-multiple-code-repositories.md).
- Model runs, and the no-context baseline: TBD.

## Reproducibility

`simuser-prbench fetch specs/clc-110.toml` fills the raw cache. The build
reads only that cache. The four cutoffs and both repositories' commits
are in each task's README. The CLC repository is at `1b72a7d4c2` for every
task, and GHC is at its own commit per cutoff.

## Risks and mitigations

- **Pretraining.** `(!?)` shipped in base-4.19 (GHC 9.8), so a model may know
  the proposal passed. Knowing that does not give tomjaguarpaw's `no`. Run
  the no-context baseline and the scrub arm before trusting the yes-votes.
- **Skew.** Three yes to one no. The distribution tasks move in steps of 1/4.
- **Small n.** Four individual tasks. The goal is three high-quality RFCs,
  not volume.

## Rollout and migration

The task set changes. `sklearn-16705__*`, `sklearn-16705.topdown` and
`sklearn-16705.bottomup` leave `tasks/` and `tasks/dataset.toml`.
`clc-110__*`, `clc-110.topdown` and `clc-110.bottomup` enter. Results on the
old tasks are not comparable with the new ones. The tasks are version 0.9.0,
set by the workspace layout in [0005](0005-multiple-code-repositories.md).

## Open questions

- **Quoted text in the verbatim check.** Should the check drop markdown-quoted
  lines (`>`) from a participant's ground-truth text before shingling? That
  would admit emilypi, and similar replies that open with a quote. Quoted
  lines are someone else's words, already visible in the thread.
- **Seed RFCs two and three.** Candidates from the same filter:
  - haskell/core-libraries-committee#177 (4–2)
  - haskell/core-libraries-committee#34 (declined 2–3, one abstention)
  - haskell/core-libraries-committee#158 (5–1)
  - conda-forge CFEP-27 (17–1, three abstentions)

  A declined RFC would balance the set.
