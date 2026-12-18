# 0006: PHP RFCs, and wiki.php.net as a rewound data asset

- **Created:** 2026-12-18
- **Related:** [0000](0000-initial-setup.md) ("Snapshot", "Environment", "Leak check"), [0004](0004-seed-spec-clc-110.md) (seed RFCs; PHP was ruled out as non-GitHub), [0005](0005-multiple-code-repositories.md) (extra repositories, reused for `php/php-src`)

Status of this doc: a proposal with a working prototype of the wiki asset.
Nothing in `src/` changes yet.

## Summary

PHP RFCs are the most contested ballots in our candidate data. They are
proposed and voted on at wiki.php.net, and discussed on the internals
mailing list. This doc covers three things:

- picks a first PHP RFC, **Short Closures 2.0**
  ([rfc/auto-capture-closure](https://wiki.php.net/rfc/auto-capture-closure),
  declined 27–16 under a 2/3 rule);
- shows that its wiki page can be rewound to any cutoff from public sources;
- shows a mock of the page inside the forge: Gitea's git-backed repository
  wiki, with one commit per known revision and the vote table rebuilt per
  cutoff.

A prototype builds the rewound wiki, and Gitea 28.4.0 (our forge image)
serves it through its wiki API.

## Context and problem

The pipeline reads GitHub only. Its threads are GitHub issues and PRs, its
evidence is a GitHub comment or reaction, and its cutoff is that evidence's
time. A PHP RFC differs in three ways:

1. **Proposal.** A DokuWiki page whose text changes over the discussion. The
   page edited right before voting is what voters read.
2. **Votes.** A table on the same page (the doodle plugin). One row per voter.
3. **Discussion.** The internals list, archived at externals.io. The
   implementation PR on `php/php-src` carries a smaller technical discussion.

The wiki is the asset this doc is about. Two of its properties matter:

- **The agent must see it as of the cutoff.** The page shows status, and the
  vote table shows other people's votes and the result.
- **Old revisions need a wiki login.** Anonymous requests for `?do=revisions`
  get "Permission Denied". The `php/web-wiki` repository holds DokuWiki's
  code and a search index, but no page text, attic or change log.

## Goals

- Rewind a PHP RFC's wiki page to a cutoff, from sources that anyone can
  reproduce.
- Exact per-voter cutoffs, like the GitHub tasks' "strictly before their
  action".
- Show the agent the page, its edit history and the votes cast so far, and
  never the participant's own vote or anything later.
- Reuse the forge. Add no new service.

## Non-goals

- Building PHP tasks in this change. That needs the source and evidence work
  under "Proposed design".
- Mocking the internals mailing list. It is the next asset and needs its own
  doc.

## Findings

### Choosing the RFC

From `rfcs.csv` (the Proposal 3 analysis), PHP ballots with both sides, an
implementation PR on GitHub and no RFC family:

| RFC | Result | Voters | Wayback coverage around the cutoff | Notes |
| --- | --- | --- | --- | --- |
| **Short Closures 2.0** (2022) | declined 27–16 | 43 | 06-16 and 07-02, either side of the 07-01 vote | Your example. Implementation PR php/php-src#8330 (22 comments). List thread externals.io/message/117888 (134 messages from 2022-06-09) |
| Destructuring Coalesce (2022) | declined 14–11 | 25 | last capture 3 weeks before the vote | Every voter deep or moderate. PR #9747 has 4 comments |
| list() Reference Assignment (2017) | accepted 17–7 | 24 | last capture 11 weeks before | Every login resolved. PR #2371 has 62 comments |

Short Closures 2.0 wins on the wiki asset, the reason for this work. It has
the tightest capture bracket, and its final page carries every vote with a
timestamp. Its size, 43 voters, means a spec picks a handful of them, not
all.

**Data-quality note.** In the Proposal 3 analysis, PHP `discussion_urls` are
every externals.io link on the RFC page. That includes prior art: for this
RFC, 2008 and 2015 threads, but not its own 2022 thread. So PHP
`pre_cutoff_comments` in `tasks.csv`/`rfcs.csv` are not reliable.

### Rewinding the page

- **Revisions from captures.** The Wayback Machine holds 47 distinct
  captures of the page. Each capture's footer ("Last modified: 2022/07/01
  14:03 by crell") names the revision it shows. Eight captures before the
  close give **6 known revisions with editor and time**:

  | Time | Editor | Status |
  | --- | --- | --- |
  | 2021-03-25 00:47 | crell | Draft |
  | 2021-03-25 17:58 | crell | In Discussion |
  | 2021-04-16 11:19 | seld | In Discussion |
  | 2021-06-01 20:01 | crell | In Discussion |
  | 2022-06-16 00:06 | crell | In Discussion |
  | 2022-07-01 14:03 | crell | In Voting |

  Edits between captures are missing.
- **The page at the cutoff.** The 06-16 capture is *not* the page voters
  read. The 07-01 edit rewrote the side-effects section and fixed typos.
  The 07-02 capture shows that revision. The next revision is the close on
  07-16 (by lbarnaud). So the 07-02 capture is exact for any cutoff from
  07-01 14:03 to 07-16.
- **Validity rule.** A capture is exact for cutoff T when its revision is
  before T and the next known revision is not.
- **Per-voter cutoffs.** The doodle table stores each vote's time
  (`<img title="2022/07/02 11:54">`). The current public page lists all
  43 votes, 27 yes and 16 no, matching the recorded tally. That gives
  every voter an exact cutoff, and the vote table can be rewound to any
  moment.
- **Vote changes.** The final page keeps only the last vote. The 07-02
  capture shows kalle voting **yes** at 07-01 17:35. The final page has
  kalle **no** at 07-05 15:11. The other 10 votes in that capture match
  the final page exactly.
- **Timezone.** The wiki's times are UTC to UTC+8: a vote stamped 11:56 is
  in a 12:02 UTC capture, and one stamped 20:12 is not. They are probably
  UTC, but this is not confirmed (Open questions).

### The mock

The prototype is
`~/Downloads/Proposal3-Complete/benchmark_candidates/php_wiki_mock/wiki_snapshot.py`;
the captures are cached beside it. It does three things:

- builds a git repository with one commit per known revision before the
  cutoff, authored by the editor and dated at the edit;
- converts each revision's article HTML to Markdown;
- replaces each vote table's rows with the votes cast strictly before the
  cutoff, excluding the participant's own, and recomputes the count row.

Loaded as the wiki of `php/php-src` in `gitea/gitea:28.4.0`, the image
pinned for the forge:

- `GET /repos/php/php-src/wiki/pages` lists the page, last edited by crell
  at 2022-07-01T14:03Z;
- `GET .../wiki/revisions/rfc-auto-capture-closure` returns the 6
  revisions with editors and dates;
- `GET .../wiki/page/rfc-auto-capture-closure` returns the 3,514-word page,
  "Status: In Voting".

Cutoff checks:

| Participant | Cutoff | Votes shown | Count row |
| --- | --- | --- | --- |
| crell | 2022-07-01 14:04, the first vote | 0 | 0 / 0 |
| imsop | 2022-07-02 11:56, their vote | 9 earlier votes | 6 / 3 |

Neither shows anything from after its cutoff, and neither shows the
participant's own vote.

Gitea's wiki branch is `main`. A wiki repository on `master` returns 404.

## Proposed design

1. **Wiki fetcher.** Add a cached source next to `GitHub` that reads Wayback
   captures (CDX listing and `id_` raw pages) and the current page into
   `data/raw/phpwiki/`. Builds stay offline and byte-identical.
2. **Spec.** A PHP spec names the wiki page and adds `php/php-src` as its
   repository. Its evidence is `wiki-vote:<login>`: the voter's row, giving
   the vote and its time. Participants are wiki logins, mapped to GitHub
   logins for the persona and `git log` (php.net commit e-mails resolve
   most of them).
3. **Snapshot.** The wiki page at the cutoff: the latest known revision
   before it, checked by the validity rule. The vote rows come from the
   final page, filtered strictly before the cutoff, minus the participant.
   Captures taken during voting restore earlier states of changed votes.
4. **Forge.** The page and its revisions are a git wiki in the forge seed,
   restored into `php/php-src` as its Gitea wiki, on branch `main`. The
   leak check scans its text like any seed file.
5. **Thread.** Until the list is mocked, the forge's issue tracker holds the
   implementation PR (php/php-src#8330) as the thread.

## Alternatives considered

- **Do nothing.** PHP stays out, along with most of the contested ballots in
  the data.
- **Log in to the wiki, or ask PHP's infrastructure team for a dump of
  `data/attic` and `data/meta`.** Either gives every revision exactly. A
  dump is the better source. Logging in to scrape history is a decision for
  the maintainers, not for this doc.
- **A DokuWiki sidecar.** Faithful rendering and syntax, but a second
  service with its own accounts. It also needs DokuWiki source text, which
  the captures do not have.
- **Static files in the workspace.** Simple, but no history browsing, and no
  link from the forge.

## Evaluation and validation

Done, in the prototype:

- **Revision recovery.** 6 known revisions recovered from 8 captures before
  the close.
- **Vote data.** All 43 vote times recovered; they match the 27–16 tally.
- **Captures against the final page.** The 07-02 capture agrees with the
  final page on 10 of 11 votes; the 11th is kalle's vote change.
- **Gitea.** The wiki API serves the page and its revisions.
- **No leaks.** The two rewound vote tables show nothing after their
  cutoffs and never the participant.

TBD: the leak check on a full PHP task; the oracle; model runs.

## Reproducibility

Captures are immutable by timestamp, so caching them in `data/raw` makes
builds reproducible. The current page changes as the wiki changes, so the
fetch stores the copy it used.

## Risks and mitigations

- **Coverage.** Captures are sparse for older or less-visited RFCs. The
  validity rule detects that, and the spec rejects RFCs without an exact
  capture.
- **Missing intermediate edits.** The shown history has gaps. The page at
  the cutoff is still exact.
- **Pretraining.** Short Closures 2.0 is a well-known 2022 RFC. Run the
  no-context baseline.
- **Rendering.** Markdown from rendered HTML is close to the page but not
  DokuWiki source.

## Rollout and migration

None yet. PHP tasks would be new tasks under a new spec; existing tasks are
unaffected.

## Open questions

- **History source.** Wayback only, or ask PHP infrastructure for a dump of
  the RFC namespace's history?
- **Timezone.** Confirm the wiki's timestamp timezone, from the vote
  announcement's time on the internals list or from PHP infrastructure.
- **Changed votes.** Label the final vote, and set the cutoff before it?
  kalle's earlier yes would then be shown at their own cutoff as their past
  action.
- **Mailing list.** How should the internals thread be mocked: issue
  comments in the forge, or an archive in the workspace?
- **Participants.** Which of the 43 voters? Both sides, resolved GitHub
  logins, light pre-vote activity on the list.
