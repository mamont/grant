# Managing design documents

A search index might support exact titles today while someone experiments
with synonyms. A contributor reviewing a search change needs to know
which behavior they can rely on, where the proposed change belongs and
which results have known limitations.

## Start with a spec

Write the current behavior, design rationale and a worked example in
`docs/specs/search.md`. Link it from `docs/specs/README.md`. A section
link such as `[Search](search.md#query-rules)` counts if the heading
exists. Use `specs = "design"` in the root `grant.toml` to choose another
directory. All paths below are relative to that directory.

`grant docs list` uses the first level-one heading as the title. It
includes Markdown files in subdirectories, excluding `README.md` files
and the `proposals/` tree. These same spec paths can serve as tracked
task evidence.

Tags describe the proposal on a page. For example, a working index can
have a parked experiment on matching synonyms. `list` shows the
`remaining` text under the tag. `[undeclared]` (`null` in JSON) means
the page has no in-place declaration. Separate proposals can still
target that page. `grant docs proposals --json` lists both forms and
includes paths without in-place metadata in `undeclared_specs`. Check
the examples in a spec for current behavior and open questions.

`grant docs show search.md` accepts a spec-relative or repository-relative
path. For a nested file, include its directory, as in `engine/search.md`.
If tracker records exist, Grant validates them before showing citing tasks,
their specific links and decisions that use the page as a source. Each
[known issue](records.md#known-issues) appears only on a task it limits.
A study that discovered the problem can cite the same spec without
inheriting the warning.

## Follow proposed changes

For a single owner, keep the proposal in its spec. Add YAML before the
title to include the page in `grant docs proposals`.

```md
---
proposal: proposed
remaining: Test synonyms on missed queries.
---
# Search

Today queries match exact titles. The proposed experiment tests synonyms
on queries that missed a relevant page.
```

For a change spanning several specs, put a Markdown file directly in
`proposals/`, such as `proposals/aliases.md`. Use a comma-separated
`lands-in` field to name its destinations. Each must be an existing
spec or explicitly marked `(new)`. For example, the following proposal
targets an existing search spec and a future dictionary spec.

```md
---
status: parked
lands-in: search.md, dictionary.md (new)
reopens-when: A second language needs separate synonyms.
---
# Localized aliases
```

Use `proposed` for a candidate, `in-progress` once part is built and
`parked` for deferred work. Both forms accept a short `remaining`
description. Decisions about sections of the design keep their own
status. A proposal leaves task readiness unchanged.

### Reopening parked work

A parked proposal requires exactly one source for its reopening condition.
Use `reopens-when` as above for a standalone condition. When a deferred
decision already describes the trigger, reference its ID instead. For
example, a project with an `alias-trial` decision can use the following
front matter on its search spec.

```yaml
---
proposal: parked
remaining: Test synonyms on missed queries.
decision: alias-trial
---
```

Stage the epic containing the decision. Grant reads the working copy of
tracked epics under the configured records directory. The decision must
exist and be deferred. Its source may be a different document. `show` and
`proposals` display the current `revisit` text, returned as `reopens_when`
alongside `decision` in JSON. Update the proposal and decision together
when work resumes. Active proposals omit both reopening fields.

When part lands, update the owning specs and describe what remains.
Remove `(new)` as soon as the target exists. When finished, remove the
in-place metadata or delete the separate proposal. Keep durable rationale
and evidence in the specs and rejected alternatives in decisions.

## Review a change

- `grant docs check` checks local Markdown links, images and heading
  anchors throughout the checkout. If there are specs, the design index
  must link to each one. Grant validates YAML front matter on specs and
  proposal pages and rejects unknown fields. It warns if a spec opens
  with bold “Proposed” or “Partially implemented”, or appears under an
  index heading starting with “Proposed” or “Proposals”, without a
  declaration. These hints never assign a status. The command runs
  offline, skips ignored untracked files and includes untracked Markdown
  drafts. Stage the files before sharing. A link can resolve
  locally even if the target has never been committed.
- `grant docs changes HEAD` compares declarations by path using each
  revision’s spec directory. It reports added or removed declarations,
  status changes and edits to remaining work, destinations, inline
  conditions or decision IDs. JSON includes both versions in
  `proposal_changes`. Use `grant changes HEAD` for edits to a linked
  decision’s text.
- The file list includes staged and unstaged Markdown edits and marks
  untracked files with `?`. A rename appears as a deletion and an addition.
  A deletion alone cannot establish whether a proposal shipped. If a
  changed declaration is invalid at either endpoint, the command fails
  and still lists files in text mode. JSON output stays empty on failure.
- `list`, `show`, `proposals` and `changes` accept `--json`. Use
  `grant check` to validate the full set of tracker records.

The checks establish that references resolve. A reviewer still needs to
compare the examples in the spec with actual behavior.
