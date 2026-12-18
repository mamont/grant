import json
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

from grant.project import main, run


def write(root: Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(text, encoding="utf-8")


def git(repo: Path, *args: str) -> None:
    _ = subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args], cwd=repo, check=True
    )


SPEC = "docs/specs/search.md"
PROPOSAL = "docs/specs/proposals/spelling.md"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q")
    write(tmp_path, "README.md", "[Design](docs/specs/README.md)")
    write(tmp_path, "docs/specs/README.md", "[Search](search.md#search)")
    write(tmp_path, SPEC, "# Search\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "Initial design")
    return tmp_path


def test_proposals_and_promotion_without_tracker(repo: Path, capsys: pytest.CaptureFixture[str]):
    write(repo, SPEC, "---\nproposal: in-progress\n---\n# Search\n")
    write(
        repo,
        PROPOSAL,
        """---
status: parked
lands-in: search.md, synonyms.md (new)
reopens-when: A second language is supported.
---
# Spelling
""",
    )
    git(repo, "add", "docs")
    assert run(repo, "docs-check") == 0
    assert run(repo, "docs-list") == 0
    out = capsys.readouterr().out
    assert f"{SPEC} [in-progress]  Search" in out and "Spelling" not in out
    assert run(repo, "docs-proposals") == 0
    out = capsys.readouterr().out
    assert "synonyms.md (new)" in out and "Reopens when  A second language" in out
    assert run(repo, "docs-show", "search.md") == 0
    assert capsys.readouterr().out.count("Proposal  ") == 2
    write(repo, SPEC, "# Search\n")
    write(repo, "docs/specs/synonyms.md", "# Synonyms\n")
    git(repo, "add", "docs")
    assert run(repo, "docs-check") == 1
    assert "already exists" in capsys.readouterr().err
    write(repo, "docs/specs/README.md", "[Search](search.md) [Synonyms](synonyms.md)")
    (repo / PROPOSAL).unlink()
    assert run(repo, "docs-check") == 0
    _ = capsys.readouterr()
    assert run(repo, "docs-proposals", as_json=True) == 0
    assert cast(dict[str, object], json.loads(capsys.readouterr().out))["proposals"] == []
    assert run(repo, "docs-show", "../search.md", as_json=True) == 1
    assert not capsys.readouterr().out


@pytest.mark.parametrize(
    ("fields", "error"),
    [
        ("status: shipped\nlands-in: search.md", "status"),
        ("status: parked\nlands-in: search.md", "reopens-when"),
        ("status: proposed", "lands-in"),
        ("status: proposed\nlands-in: missing.md", "unknown lands-in"),
        ("status: proposed\nlands-in: ../outside.md (new)", "invalid lands-in"),
        ("status: proposed\nlands-in: README.md", "invalid lands-in"),
        ("status: proposed\nlands-in: search.md, search.md", "duplicate lands-in"),
        ("status: proposed\nstatus: parked", "duplicate key"),
    ],
)
def test_bad_proposals_fail_without_partial_json(
    repo: Path, capsys: pytest.CaptureFixture[str], fields: str, error: str
):
    write(repo, PROPOSAL, f"---\n{fields}\n---\n# Spelling\n")
    git(repo, "add", "docs")
    assert run(repo, "docs-check") == 1
    assert error in capsys.readouterr().err
    assert run(repo, "docs-proposals", as_json=True) == 1
    out = capsys.readouterr()
    assert not out.out and PROPOSAL in out.err and error in out.err


def test_docs_changes_includes_worktree_and_deletions(repo: Path, capsys: pytest.CaptureFixture[str]):
    (repo / SPEC).unlink()
    write(repo, "docs/new page.md", "# New")
    git(repo, "add", "docs")
    write(repo, "notes.md", "# Draft")
    write(repo, "README.md", "Changed")
    write(repo, "notes.txt", "Ignore")
    assert run(repo, "docs-changes", "HEAD") == 0
    assert capsys.readouterr().out.splitlines() == ["M  README.md", "A  docs/new page.md", f"D  {SPEC}", "?  notes.md"]
    assert run(repo, "docs-changes", "--all", as_json=True) == 1
    assert not capsys.readouterr().out


def test_show_maps_issues_to_citing_tasks_only(repo: Path, capsys: pytest.CaptureFixture[str]):
    write(repo, "docs/research/roadmap.md", "# Features\n[Search](../project/index.yaml)")
    write(
        repo,
        "docs/project/index.yaml",
        """id: index
state: active
focus: true
capability: Search
scope: Title queries
roadmap: docs/research/roadmap.md#features
decisions:
  - id: exact-titles
    status: accepted
    choice: Match titles exactly.
    rationale: Predictable results.
    revisit: Users need synonyms.
    source: docs/specs/search.md#search
tasks:
  - id: match
    title: Match titles
    status: planned
    lane: research
    depends_on: []
    acceptance: [Try a query.]
    evidence:
      spec: [docs/specs/search.md#search]
  - id: measure
    title: Measure misses
    status: planned
    lane: research
    depends_on: []
    acceptance: [Count misses.]
    evidence:
      spec: [docs/specs/search.md]
""",
    )
    write(
        repo,
        "docs/project/issues/hyphens.yaml",
        """id: hyphens
title: Missing titles
kind: design
status: open
affects: [index]
observation: Hyphens change the results.
impact: A page can be missed.
evidence: [README.md]
tasks: {match: limits, measure: observed_in}
""",
    )
    git(repo, "add", "docs")
    assert run(repo, "docs-show", SPEC) == 0
    out = capsys.readouterr().out
    assert out.count("Issue  hyphens") == 1 and "Decision  exact-titles" in out
    assert run(repo, "docs-show", "search.md", as_json=True) == 0
    data = cast(dict[str, list[dict[str, object]]], json.loads(capsys.readouterr().out))
    assert {t["id"]: t["issues"] for t in data["tasks"]} == {"match": ["hyphens"], "measure": []}
    assert data["decisions"][0]["source"] == f"{SPEC}#search"


def test_custom_layout_and_nested_specs(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    write(repo, "grant.toml", 'specs = "design"\n')
    write(repo, "design/README.md", "[Index](engine/search.md) [Query](web/search.md#query)")
    write(repo, "design/engine/search.md", "---\nproposal: proposed\n---\n# Index")
    write(repo, "design/web/search.md", "# Query")
    write(repo, "design/proposals/spelling.md", "---\nstatus: proposed\nlands-in: engine/search.md\n---\n# Spelling")
    assert run(repo, "docs-check") == 0
    _ = capsys.readouterr()
    monkeypatch.chdir(repo.parent)
    for value, count in (("engine/search.md", 2), ("design/web/search.md", 0)):
        monkeypatch.setattr(sys, "argv", ["grant", "-C", str(repo / "design"), "docs", "show", value, "--json"])
        assert main() == 0
        data = cast(dict[str, list[object]], json.loads(capsys.readouterr().out))
        assert len(data["proposals"]) == count
    assert run(repo, "docs-show", "search.md") == 1
    write(repo, "design/proposals/spelling.md", "---\nstatus: proposed\nlands-in: proposals/other.md (new)\n---")
    assert run(repo, "docs-check") == 1
    assert "invalid lands-in" in capsys.readouterr().err


def test_index_coverage_and_markdown_diagnostics(repo: Path, capsys: pytest.CaptureFixture[str]):
    write(repo, "docs/specs/README.md", "[External](https://example.org) [Guide](../guide.md)")
    write(repo, "docs/guide.md", "# Guide")
    write(repo, SPEC, "---\nproposal: proposed\n---\n# Search\n[Gone](#removed)\n`[Ignored](no.md)`\n")
    assert run(repo, "docs-check") == 1
    errors = capsys.readouterr().err
    assert f"missing link to {SPEC}" in errors and f"{SPEC}:5: missing heading #removed" in errors
    assert "no.md" not in errors
    (repo / "docs/specs/README.md").unlink()
    assert run(repo, "docs-check") == 1
    assert "missing design index" in capsys.readouterr().err
    write(repo, "docs/specs/README.md", "[Search](search.md#search)")
    write(repo, SPEC, "# Search\n[Home](../../README.md)\n")
    assert run(repo, "docs-check") == 0
