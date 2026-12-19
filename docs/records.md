# Working with Grant records

An epic groups work on a capability. A task records a reviewable outcome.
Keep the reasoning in the linked document and the underlying results in the
report. Grant checks links and required fields. Reviewers judge the claims.

## Evidence

This completed tooling task links the implementation, usage and check.

```yaml
- id: check-design-index
  title: Detect specs missing from the design index
  lane: tooling
  status: done
  depends_on: []
  acceptance:
    - Report the missing path when an indexed spec loses its entry.
  evidence:
    code: [tools/check_docs.py]
    usage: [tools/docs.just]
    tests: [tests/test_docs_check.py]
```

| Lane | Evidence required for completion |
| --- | --- |
| research | findings |
| design | spec |
| implementation | code, spec and tests or verification. A task-level `no_contract` explanation can replace spec. |
| evaluation | report and a task-level conclusion, including negative or inconclusive results |
| tooling | code, usage and tests or verification |

Evidence lists contain Git-tracked repository-relative paths with optional
Markdown headings. The spec role refers to a Markdown file directly in
the configured specs folder, excluding its README. Use `grant status PATH`
to find tasks that cite a file.

## Focus and dependencies

Give epics, tasks, decisions, questions and issues distinct lower-case IDs separated
with hyphens. Keep each ID stable across edits so comparisons can match it.

An epic can be `planned`, `active`, `paused` or `completed`. Set `focus: true`
on at most one active epic. Record a `pause_reason` when pausing one.
Task states are `planned`, `in_progress` and `done`. A planned task becomes
ready once its prerequisites are done and external dependencies are resolved.
`grant ready` shows active work. `grant ready all` includes planned epics.
A ready list cannot tell who has started work privately.

For an in-progress handoff, set `progress` and `next_step` together with
evidence. Record outside input on the task when it prevents completion.

```yaml
external_dependencies:
  - kind: review
    description: Two examples still need independent review.
    action: Record the reviewed revisions in the report.
```

With `--include-github`, the brief and ready views inspect open PRs using
the caller's GitHub CLI. In a PR body, use separate lines such as
`Completes:` followed by backtick-quoted task IDs separated by commas,
and `Follow-up:` for work left open. Other mentions are hints.
Only explicit record changes update task state.

## Research and decisions

A done task can state a `conclusion`. Pair `basis` and `limits` to explain
what was measured and how far the result travels. Sample `maturity` requires
all three notes. For example, `{origin: real, review: unreviewed, split: development}`
describes a development sample with no review. Reopening the task withdraws
its conclusion from current results until it is revalidated.

Use epic-level questions to connect findings across epics. A decision can
give the condition for revisiting a choice. The following example assumes
a task called `check-design-index` and a tracked document at the cited path.

```yaml
questions:
  - id: discoverability
    prompt: Can readers find the design for each component?
    tasks:
      check-design-index: experiment
    unknowns:
      - Can readers choose the right spec when several names overlap?
decisions:
  - id: use-index
    status: accepted
    choice: Maintain a single design index.
    rationale: Readers need a starting point for component work.
    revisit: Readers repeatedly open the wrong spec.
    source: docs/specs/README.md
    questions: [discoverability]
    tasks:
      check-design-index: related
```

Question roles include `experiment`, `context`, `supports` and `challenges`.
The last two require an explicit hypothesis. Decisions can be proposed,
accepted, deferred or rejected. Use `grant health` for review reminders.
Comparisons inspect the records themselves. An edit within a linked report
alone does not change the recorded conclusion.

## Known issues

Suppose a search index finds every exact title in a test. Later, someone
searches for “sign-in” and misses the guide titled “Sign in”. The original
test still describes exact matches. A reader deciding whether to reuse the
index needs the new evidence too.

Record a demonstrated problem in a method, dataset or feature people still
use. Keep unanswered questions in `unknowns` and the reasons for rejecting
an alternative in a decision. Plan a fix as a task when appropriate.
An issue alone never changes a task's readiness, completion or conclusion.
If a problem invalidates an evaluation, reopen the task as well.

## Standalone issues

You can reproduce the failed search today, before anyone has planned
a fix. Record the evidence while it is available. You can start with
one issue and no roadmap, epics or tasks.

Use one `.yaml` or `.yml` file directly under the `issues/` subdirectory of
the configured records directory. Grant rejects YAML files in subfolders
of `issues/` when reading the checkout or a past revision.

Save this example as
`docs/project/issues/hyphenated-queries.yaml`. It cites a test case under
the “Examples” heading in `docs/search-report.md`.

```yaml
id: hyphenated-queries
title: Search misses titles when the query contains a hyphen
kind: design
status: open
observation: Searching for "sign-in" misses the guide titled "Sign in".
impact: Readers can miss the right guide when punctuation differs.
evidence: [docs/search-report.md#examples]
```

Stage the issue and the report, then run `grant check`, `grant issues`
and `grant issue hyphenated-queries`. An issue with no links to work
appears in the general list and stays out of filtered lists and focus
warnings. Keep its ID when you add links so `grant changes REV` can
follow the same issue.

## Linking issues to work

When work begins, edit the existing file. This version assumes an epic
named `search`, three tasks and a new “Tokenization” section in the report.

```yaml
id: hyphenated-queries
title: Search misses titles when the query contains a hyphen
kind: design
status: mitigated
affects: [search]
tasks:
  index-pages: limits
  review-queries: observed_in
  expand-terms: mitigated_by
observation: Searching for "sign-in" misses the guide titled "Sign in".
extent: Two of six hyphenated queries in the sample. Other punctuation is untested.
impact: Readers can miss the right guide when punctuation differs.
diagnosis: The query parser keeps hyphenated words together while the index splits them.
diagnosis_evidence: [docs/search-report.md#tokenization]
evidence: [docs/search-report.md#examples]
mitigation: Try both spellings when a query contains a hyphen.
```

Stage the issue and any new evidence before running `grant check`. The
ID must be unique across all records. Use `implementation`, `design`,
`data`, `model` or `evaluation` for `kind`. Include at least one tracked
path in `evidence`. Evidence and verification paths can include Markdown
headings.

Both `affects` and `tasks` are optional. Use `affects` for epic or question
IDs. Omit it or use `affects: []` if none apply. Assign each linked task
one role.

| Role | Effect |
| --- | --- |
| `limits` | Warn readers on the task and its finding. |
| `observed_in` | Identify the study that demonstrated the problem. Its individual finding shows a neutral `Documents` link. |
| `mitigated_by` | Identify work that provides a workaround. |

`grant issues` finds all three roles. Filter by task, question or epic.
Questions include the tasks they cite, even across epics. Epics include
their tasks and questions. Only `limits` links carry a warning from a task
to those views. Direct links in `affects` warn on the specified scope
without attaching the problem to every finding in it.

```sh
grant issues search
grant issue hyphenated-queries
grant findings index-pages
grant issues review-queries --json
grant issues all search
```

Use optional `extent` to describe where and how often the problem occurs.
Give the denominator and gaps in coverage when available. Omit it if unknown.

Once you can explain the cause, add `diagnosis` and `diagnosis_evidence`
together. Cite at least one tracked file or heading supporting the explanation.
The same report can support both the observation and the diagnosis. In this
example, the missed queries establish the symptom. Comparing the tokens
explains why the queries failed.

These fields apply in any status. Adding or removing a diagnosis leaves
the status and warnings unchanged. Use each field below only for its
listed status.

| Status | Required additional fields |
| --- | --- |
| `open` | None |
| `mitigated` | `mitigation` explaining the workaround and its limits |
| `accepted` | `rationale` explaining why the limitation is acceptable |
| `resolved` | `resolution` describing the fix and `verification` listing at least one tracked test or documented check |

Keep resolved records for future comparisons. Use `grant issues all` or
`grant issues --all` to include them. Use `id:all` for a scope named `all`.
`grant issue ID` shows any status. Grant checks the verification links.
A reviewer checks that the evidence demonstrates the fix.

`grant brief` lists unresolved issues affecting the focus. `grant changes REV`
compares records by ID, so a rename alone has no effect. If a new,
reopened or newly linked issue limits an otherwise unchanged finding,
`grant findings since REV` reports the warning separately from changes
to results. For scripts, `--json` puts these warnings in `issue_notices`.
Grant classifies each warning by finding. For example, suppose a workaround
fails and the issue returns from `mitigated` to `open`. If it still
limits `index-pages` and now also limits `review-queries`, Grant reports
`reopened` for `index-pages` and `linked` for `review-queries`.

Each finding and question lists applicable warning IDs in `issues`, while
the issue commands return full records with task roles. All of these
queries work offline.
