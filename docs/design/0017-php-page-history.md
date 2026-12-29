# 0017: PHP pages from the wiki's edit history

- **Created:** 2026-12-28
- **Related:** [0010](0010-php-rfcs-and-the-wiki-asset.md) (the wiki source; "History source" in its open questions), [0011](0011-log-task-issues-instead-of-dropping-tasks.md)

## Summary

28 PHP specs leave out 299 voters because no Wayback capture shows the RFC
page at their vote. [ramsey/php-rfcs](https://github.com/ramsey/php-rfcs)
(branch `old-importer`) holds the wiki's own edit history, one commit per
edit, up to November 2021. Reading 7 specs' pages from it restores 105 voters.

## Context and problem

The distribution tasks grade against the spec's voters, so a spec that leaves
some out grades a partial vote: fibers has 24 of 64 voters,
automatic-property-initialization 11 of 18.

## Goals

- Restore every voter whose page the edit history proves.
- Give new PHP specs the same source without a setting.
- Leave the page of every existing spec that captures cover as it is.

## Non-goals

- Votes after the history ends: 185 of the 299.
- Votes cast in the same minute as an edit: 9 of the 299.
- Voters who changed their vote.

## Proposed design

- **Chosen by the build, with no spec field.** A spec uses the source that
  shows the page at the vote of more of its listed voters. Captures win a tie,
  so a spec whose voters all have captures never reads the history. A new spec
  that lists every voter gets the history when it helps.
- **One source per spec**, so its page reads the same way across revisions.
- **Votes are unchanged.** The history has the vote tables' options but no
  votes, so votes and their times still come from the current page, and
  changed votes from captures.
- **Page rule.** The page at a cutoff is the last edit before it. The build
  refuses a cutoff in the same minute as an edit, since vote times have no
  seconds, and one at or after 2021-11-10, the last import.
- **Editors.** An edit's author is their wiki login, from their php.net
  address, or the account name where there is none.
- **Rendering.** The history holds DokuWiki source. `dokuwiki.py` turns it
  into Markdown and rebuilds vote tables as 0010 does.
- **Fetch.** `simuser-prbench fetch` reads the history at a pinned commit and
  caches the page's edits as `history.json`.

The 7 specs:

| Spec | Voters before | Restored | Public voters |
| --- | --- | --- | --- |
| automatic-property-initialization | 11 | 7 | 18 |
| autovivification-false | 13 | 23 | 36 |
| fibers | 24 | 39 | 64 |
| rename-double-colon-token | 68 | 4 | 74 |
| stringable | 24 | 14 | 38 |
| timing-attack | 17 | 6 | 23 |
| tostring-exceptions | 28 | 12 | 42 |

The build also reads preload's page from the history: captures show the page at
none of its 48 listed votes, since it was edited on the day voting opened and
the nearest captures are from before that and after the vote. Its voters and
labels do not change.

5 public voters of the 7 specs stay out: 2 changed their vote and 3 voted in the
same minute as an edit.

## Alternatives considered

- **Do nothing.** The 7 specs keep grading partial votes.
- **Use the history for every page it covers.** More exact, but it changes
  what the agent sees in specs that lose no voter. Left open below.
- **A spec field to opt in.** A curator who does not know it loses voters
  without noticing.
- **Mix sources in one page.** Captures are rendered HTML and the history is
  wiki source, so the page's diffs would show formatting changes as edits.

## Evaluation and validation

- **Against the captures.** All 17 captured revisions of the 7 pages are in
  the history, with the same minute and editor. Their rendered text matches
  the captures' at 98% or more, word for word.
- **Votes.** Each spec's counts equal the public result, less the 5 voters
  above.
- **Build.** The 7 specs build into 290 participant and 14 distribution tasks.
  None is rejected and the leak check finds nothing. 14 are `heavy`: 6 voters
  who had edited the page, and the 8 distribution tasks that include one.
- **Other PHP specs.** preload builds into 48 participant and 2 distribution
  tasks, 6 of them `heavy`, with no leak-check findings. Of the other 57 specs,
  31 vote after the history ends and 26 have a capture for every listed voter,
  so all keep their captures.
- Two builds are byte-identical, `harbor lint` is clean and `pytest` passes.
- **Gold tasks** change only in version and changelog.
- Oracle and model runs: TBD.

## Reproducibility

The history is read at a pinned commit. Builds read only `data/raw`.

## Risks and mitigations

- **The history is a third party's copy.** Its edits are checked against the
  captures of the same pages (above).
- **Results on the 7 distribution tasks are not comparable** with earlier
  ones: the voters change, and often the cutoff. The version bump marks this.

## Rollout and migration

- Task version 0.12.0; 0.11.0 is taken by the CLC voter change. The gold PHP
  tasks change only in version.
- Silver tasks are rebuilt locally after a `fetch`.

## Open questions

- Should every PHP spec the history covers use it?
- The 185 later votes, and new RFCs whose page is not captured in time, need
  another source, such as a dump from PHP's infrastructure team or captures
  requested while a vote is open.
