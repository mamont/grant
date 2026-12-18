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
task evidence. A spec without proposal metadata makes no claim about
implementation status.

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
`parked` for deferred work. Only parked proposals take `reopens-when`,
which must describe a condition for revisiting them. Both forms use
these states. A proposal leaves task readiness unchanged.

When part lands, update the owning specs and describe what remains.
Remove `(new)` as soon as the target exists. When finished, remove the
in-place metadata or delete the separate proposal. Keep durable rationale
and evidence in the specs and rejected alternatives in decisions.

## Review a change

- `grant docs check` checks local Markdown links, images and heading
  anchors throughout the checkout. If there are specs, the design index
  must link to each one. The command also checks proposal metadata. It
  runs offline, skips ignored untracked files and includes untracked
  Markdown drafts. Stage the files before sharing. A link can resolve
  locally even if the target has never been committed.
- `grant docs changes HEAD` compares Markdown paths with a local commit.
  It includes staged and unstaged changes and marks untracked files with
  `?`. A rename appears as a deletion and an addition. A deletion alone
  cannot establish whether a proposal shipped.
- `list`, `show`, `proposals` and `changes` accept `--json`. Only `show`
  consults tracker records. Use `grant check` to validate those records
  separately.

The checks establish that references resolve. A reviewer still needs to
compare the examples in the spec with actual behavior.
