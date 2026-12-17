# Grant

Project memory and navigation for coding agents. Grant reads work, dependencies
and evidence from a Git working tree. Start with `grant brief`, then follow
the sources behind a claim before acting on it.

Grant is experimental. It was extracted from Doomguy's `just project` at
`494c5d895b303336e78d5911633fd98785564967`. Existing epic files work with the
default layout. The tool does not infer a project's priorities from its history.

## Run locally

From the Grant source tree, with Git, just and uv installed, run the CLI
against a checkout that has project records.

```sh
just grant help
just grant -C ../doomguy brief
just grant -C ../doomguy check
just check
```

For a standalone installation use `uv tool install .` or build the Nix flake.
The Python package requires Python 3.12 or newer. From a Git checkout,
Nix includes files added to Git. For an unstaged local copy, use an explicit
path input on a clean source directory.

```sh
nix build
./result/bin/grant -C ../doomguy summary
```

The executable uses the current working tree from any subdirectory.
`grant -C PATH` chooses another checkout. GitHub access is opt-in via
`--include-github` and requires an authenticated `gh`. Local queries work
offline. Only `grant gantt` writes a file, at `build/project-gantt.html`.

## Start a project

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
and PR scope.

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
| `grant brief` | Read the main question, findings, blockers and next steps |
| `grant summary` | See progress grouped in roadmap order |
| `grant ready all --include-github` | Review available work and possible PR overlap |
| `grant show TASK` | Inspect acceptance criteria and evidence |
| `grant status PATH` | Find tasks citing a file |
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

After the source is available on the configured remote, add a flake input
in the consuming project's `devenv.yaml`. For private access with an SSH key
use the Git URL.

```yaml
inputs:
  grant:
    url: git+ssh://git@github.com/mamont/grant.git
```

Include the package in `devenv.nix` and commit the consumer's `devenv.lock`.

```nix
{ pkgs, inputs, ... }:
{
  packages = [ inputs.grant.packages.${pkgs.system}.default ];
}
```

A project can choose its own just shortcut. This wrapper keeps both
`just project brief` and `just p brief` available.

```just
alias p := project

[positional-arguments]
project *args:
    @grant "$@"
```
