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

Give epics, tasks, decisions and questions distinct lower-case IDs separated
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
