# Grant

Project memory and navigation for coding agents. Grant reads work, dependencies
and evidence from a Git working tree. Start with `grant brief`, then follow
the sources behind a claim before acting on it.

Grant is experimental. You choose the project's priorities in YAML records
that live alongside your code. Grant uses those records to show which tasks
are ready, what blocks the others and where to find the evidence.

## Run locally

From the Grant source tree, with Git, just and uv installed, run the CLI
against a checkout that has project records.

```sh
just grant help
just grant -C ../my-project brief
just grant -C ../my-project check
just check
```

For a standalone installation use `uv tool install .` or build the Nix flake.
The Python package requires Python 3.12 or newer. From a Git checkout,
Nix includes files added to Git. For an unstaged local copy, use an explicit
path input on a clean source directory.

```sh
nix build
./result/bin/grant -C ../my-project summary
```

The executable uses the current working tree from any subdirectory.
`grant -C PATH` chooses another checkout. GitHub access is opt-in via
`--include-github` and requires an authenticated `gh`. Local queries work
offline. Only `grant gantt` writes a file, at `build/project-gantt.html`.

## Browse documentation

You can use [documentation commands](docs/documentation.md) in a Git
checkout before adding any tracker records. Start with `grant docs check`
to check local links, heading anchors, the design index and proposal
destinations. Specs live in `docs/specs/` by default.

```sh
grant docs list
grant docs proposals
grant docs show search.md
grant docs changes HEAD
```

`list` shows each in-place proposal and its remaining work. An
`[undeclared]` page can still have open questions or a separate proposal.
`show` connects a spec to citing tasks, their known limitations and
decisions sourced from the page. `changes` reports edits to proposal
metadata alongside the Markdown files that changed.

## Start a project

If you have a reproducible problem before you have a plan, start with a
[standalone issue](docs/records.md#standalone-issues). You can add links
to work later.

### Track planned work

Create `docs/research/roadmap.md` with a heading and a link.

```md
# Search quality

[Search experiment](../project/search.yaml)
```

Add the following record at `docs/project/search.yaml`.

```yaml
id: search
state: active
focus: true
capability: Search
scope: Can readers find the right design from a symptom?
roadmap: docs/research/roadmap.md#search-quality
tasks:
  - id: collect-cases
    title: Collect five representative symptoms
    lane: research
    status: planned
    depends_on: []
    acceptance:
      - Each symptom links to a reviewed answer.
```

Stage the files with `git add docs/research/roadmap.md docs/project/search.yaml`.
Run `grant check` and `grant brief`. Change the record alongside the work.
Read the [record guide](docs/records.md) for handoffs, evidence, decisions
and PR scope. If someone discovers a limitation, add a [known issue](docs/records.md#known-issues)
under `docs/project/issues/`. Grant can warn readers about an affected
result even when nobody has scheduled a fix.

An optional `grant.toml` in the repository root can override any of these defaults.
Use paths relative to that root and commit the configuration with the records.

```toml
records = "docs/project"
roadmap = "docs/research/roadmap.md"
specs = "docs/specs"
```

## Queries

| Command | Use |
| --- | --- |
| `grant docs check` | Validate documentation offline |
| `grant docs list`, `grant docs proposals` | Find specs and proposed changes |
| `grant docs show SPEC` | See proposals, citing tasks and decisions for a spec |
| `grant docs changes REV` | Compare proposal declarations and Markdown edits with a local revision |
| `grant brief` | Read the main question, findings, blockers and next steps |
| `grant summary` | See progress grouped in roadmap order |
| `grant ready all --include-github` | Review available work and possible PR overlap |
| `grant show TASK` | Inspect acceptance criteria and evidence |
| `grant status PATH` | Find tasks citing a file |
| `grant issues`, `grant issues all` | List known issues in Git, optionally including resolved ones |
| `grant issues search` | Filter by epic, question or task ID |
| `grant issue ID` | Read the observation, extent, impact, diagnosis, linked tasks and evidence |
| `grant deps TASK` | Trace dependencies and external actions |
| `grant question`, `grant decisions`, `grant evidence` | Explore research questions, choices and evidence quality |
| `grant findings diff LEFT RIGHT` | Compare two current task conclusions |
| `grant changes REV`, `grant findings since REV` | Compare a local Git revision with the tracked working copy |
| `grant health`, `grant check` | Review advisories and validate records |

Use `grant help` or `grant COMMAND --help` for options. Commands offering
`--json` emit a versioned object on success. Check the exit code first.
A successful validation means the recorded structure is sound. It cannot
establish the truth of a claim or grant approval to start work.

## Share a pinned installation

To fetch Grant only when someone runs `just project`, add this recipe to
your project's `justfile`. Replace `<commit>` with the full Git SHA of the
revision you reviewed. The first run downloads Grant and its dependencies.

```just
[positional-arguments]
project *args='brief':
    @uvx --from 'git+https://github.com/mamont/grant.git@<commit>' grant "$@"
```

Run `just project` for the brief or `just project check` to validate the records.

To install Grant as part of a shared Nix environment, add the flake input
to your project's `devenv.yaml`.

```yaml
inputs:
  grant:
    url: git+https://github.com/mamont/grant.git
```

Include the package in `devenv.nix` and commit the consumer's `devenv.lock`.

```nix
{ pkgs, inputs, ... }:
{
  packages = [ inputs.grant.packages.${pkgs.system}.default ];
}
```

## License

[MIT](LICENSE)
