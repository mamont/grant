import json
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest
import yaml

from grant import project, project_prs
from grant.project import run
from grant.project_records import Snapshot

ROADMAP = "docs/research/roadmap.md#forecast"
SPEC = "docs/specs/forecast.md#matching"


def write(root: Path, path: str, text: str) -> None:
    file = root / path
    file.parent.mkdir(exist_ok=True, parents=True)
    _ = file.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _ = subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    write(tmp_path, "docs/research/roadmap.md", "# Forecast\n")
    write(tmp_path, "docs/specs/forecast.md", "# Matching\n")
    write(tmp_path, "docs/specs/other.md", "# Other\n")
    write(tmp_path, "results.md", "# Findings\n")
    write(tmp_path, "retrieve.py", "")
    write(tmp_path, "tests/test_retrieve.py", "")
    write(tmp_path, ".gitignore", "local.md\n")
    _ = subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    return tmp_path


def task(key: str, lane: str, *, depends: tuple[str, ...] = (), **fields: object) -> dict[str, object]:
    return {
        "id": key,
        "title": key.capitalize(),
        "lane": lane,
        "status": "planned",
        "depends_on": list(depends),
        "acceptance": ["Check late openings."],
        **fields,
    }


def epic(
    root: Path,
    key: str,
    *tasks: dict[str, object],
    roadmap: str = ROADMAP,
    state: str = "active",
    pause_reason: str | None = None,
    focus: bool = False,
    questions: tuple[dict[str, object], ...] = (),
    decisions: tuple[dict[str, object], ...] = (),
) -> None:
    record = {
        "id": key,
        "state": state,
        "focus": focus,
        "capability": "Forecasts",
        "scope": "One channel",
        "roadmap": roadmap,
        "tasks": list(tasks),
    }
    if decisions:
        record["decisions"] = list(decisions)
    if questions:
        record["questions"] = list(questions)
    if pause_reason is not None:
        record["pause_reason"] = pause_reason
    path = f"docs/project/{key}.yaml"
    write(root, path, yaml.safe_dump(record, sort_keys=False))
    _ = subprocess.run(["git", "add", path], cwd=root, check=True)


def test_empty_checkout(repo: Path, capsys: pytest.CaptureFixture[str]):
    assert run(repo, "check") == 0
    assert "No project records" in capsys.readouterr().err


def test_brief_separates_progress_from_results(repo: Path, capsys: pytest.CaptureFixture[str]):
    study = task("study", "research", status="done", evidence={"findings": ["results.md"]}, conclusion="Dates vary.")
    review = task(
        "review",
        "evaluation",
        status="in_progress",
        progress="Two samples frozen.",
        next_step="Verify dates.",
        conclusion="Obsolete estimate.",
        evidence={"findings": ["results.md"]},
    )
    epic(repo, "pilot", study, review, task("score", "evaluation", depends=("review",)), focus=True)
    assert run(repo, "brief") == 0
    out = capsys.readouterr().out
    assert "Focus  pilot / One channel" in out and ROADMAP in out
    assert "Dates vary." in out and "Obsolete" not in out
    assert "Blocking pilot  review" in out
    assert "Two samples frozen." in out and "Verify dates." in out and "results.md" in out
    assert "review [in_progress] 1 downstream / completion alone unlocks score" in out
    assert "Open PRs unchecked" in out and "grant brief --include-github" in out and "grant help" in out
    assert run(repo, "show", "review") == 0
    out = capsys.readouterr().out
    assert "Check late openings." in out and "findings: results.md" in out
    assert "awaiting revalidation" in out and "Verify dates." in out and "Dates vary." not in out
    assert run(repo, "show", "pilot") == 1
    assert "Unknown task" in capsys.readouterr().err


def test_brief_counts_shared_dependencies_and_stops_at_pauses(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "storage", task("store", "implementation"), task("query", "implementation"))
    epic(repo, "archive", task("capture", "research", depends=("store",)), state="paused", pause_reason="Need access.")
    epic(repo, "future", task("label", "research"), state="planned")
    epic(
        repo,
        "pilot",
        task("read", "implementation", depends=("store",)),
        task("write", "implementation", depends=("store",)),
        task("report", "evaluation", depends=("read", "write")),
        task("filter", "implementation", depends=("store", "query")),
        task("inspect", "research", depends=("capture", "label")),
    )
    assert run(repo, "brief") == 0
    out = capsys.readouterr().out
    assert "No primary focus recorded" in out
    assert "store [ready] 4 downstream / completion alone unlocks read, write" in out
    assert "query [ready] 1 downstream / completion alone unlocks none" in out
    assert "capture [paused] 1 downstream" in out and "Need access." in out
    assert "label [ready, planned epic] 1 downstream" in out
    ready = out.split("Ready in active epics")[1].split("Paused")[0]
    assert "store" in ready and "query" in ready and "capture" not in ready and "label" not in ready


def test_brief_rejects_conflicting_focus_and_stale_progress(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "first", focus=True)
    epic(repo, "other", task("inspect", "research", progress="Draft."), state="paused", focus=True)
    assert run(repo, "brief") == 1
    result = capsys.readouterr()
    assert not result.out and "focus already set" in result.err and "focus requires an active epic" in result.err
    assert (
        "only apply to in_progress" in result.err
        and "provide progress, next_step and supporting evidence" in result.err
    )


@pytest.mark.parametrize(
    ("planned", "lane", "expected"),
    [
        (False, "", "ready --include-github"),
        (False, "research", "ready research --include-github"),
        (True, "", "ready all --include-github"),
        (True, "research", "ready all research --include-github"),
    ],
)
def test_ready_suggests_the_same_filters_with_prs(
    repo: Path, capsys: pytest.CaptureFixture[str], planned: bool, lane: str, expected: str
):
    epic(repo, "pilot", task("sample", "research"))
    assert run(repo, "ready", lane, include_planned=planned) == 0
    out = capsys.readouterr().out
    assert f"'grant {expected}'" in out and "brief --include-github" not in out


def test_github_flag_is_explicit_and_preserves_filters(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    from grant.project import main

    epic(repo, "pilot", task("label", "research"), task("trace", "implementation"), state="planned")
    monkeypatch.chdir(repo / "docs")
    write(repo, "gh", "#!/bin/sh\necho called >> calls\necho '[]'\n")
    (repo / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", str(repo), prepend=":")

    def cli(*args: str) -> str:
        monkeypatch.setattr(sys, "argv", ["project", *args])
        assert main() == 0
        return capsys.readouterr().out

    assert json.loads(cli("brief", "--json"))["github"] is None
    assert "Open PRs unchecked" in cli("ready", "all", "research")
    for args in (
        ("brief", "--include-git"),
        ("brief", "github", "--json"),
        ("ready", "github"),
        ("ready", "all", "research", "github"),
    ):
        with pytest.raises(SystemExit) as error:
            _ = cli(*args)
        result = capsys.readouterr()
        assert error.value.code == 2 and not result.out and "--include-github" in result.err
    assert not (repo / "calls").exists()
    brief = cli("brief", "--include-github", "--json")
    assert json.loads(brief)["github"]["pull_requests"] == []
    ready = cli("ready", "all", "research", "--include-github")
    assert "label [ready]" in ready and "trace" not in ready and "Open PRs unchecked" not in ready
    assert (repo / "calls").read_text().splitlines() == ["called"] * 2


def test_github_brief_flags_overlap_without_changing_readiness(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    epic(repo, "tools", task("compare", "tooling"), task("archive", "tooling"), task("export", "tooling"))
    epic(repo, "sample", task("annotate", "research", status="in_progress"))
    epic(repo, "pilot", task("review", "research"), state="paused")
    prs = [
        {
            "number": 39,
            "title": "Compare runs",
            "url": "https://example.org/pull/39",
            "headRefName": "feat/compare",
            "isDraft": True,
            "body": "See `compare`, `annotate` and `export`. Still waiting on `annotate`.",
        },
        {
            "number": 33,
            "title": "Review",
            "headRefName": "research/review",
            "isDraft": False,
            "body": "",
            "url": "https://example.org/pull/33",
        },
        {
            "number": 30,
            "title": "Mention archive",
            "url": "https://example.org/pull/30",
            "headRefName": "feat/archive-old",
            "isDraft": False,
            "body": "archive `archive-old` `just archive` `unknown`\n\n```\n`archive`\n```",
        },
    ]
    gh = repo / "gh"
    write(repo, "gh", f"#!/bin/sh\nprintf '%s\\n' '{json.dumps(prs)}'\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", str(repo), prepend=":")
    assert run(repo, "brief", github=True) == 0
    out = capsys.readouterr().out
    assert "Check PR #39 first / compare" in out and "#39 draft [compare, ready]" in out
    assert "Mentioned in PR #39 / export" in out
    assert "https://example.org/pull/39" in out and "task states from this checkout" in out
    mentions = [line.strip() for line in out.splitlines() if "Description mentions" in line]
    assert mentions == ["Description mentions  annotate [in_progress], export [ready]"]
    assert "#33 [review, paused]" in out and "#30 Mention archive" in out and "Check PR #30" not in out
    result_json = json_view(repo, capsys, "brief", github=True)
    github = json_record(result_json["github"])
    assert github["truncated"] is False
    pull = json_rows(github["pull_requests"])[0]
    assert pull["scope"] == {}
    assert pull["number"] == 39 and pull["draft"] is True and "body" not in pull
    assert json_record(pull["branch_task"])["id"] == "compare"
    assert [item["id"] for item in json_rows(pull["mentions"])] == ["annotate", "export"]

    assert run(repo, "ready") == 0
    out = capsys.readouterr().out
    assert "compare [ready]" in out and "review" not in out
    assert "export [ready]" in out and "Open PRs unchecked" in out
    assert run(repo, "ready", "tooling", include_planned=True, github=True) == 0
    out = capsys.readouterr().out
    assert "Check PR #39 first" in out and "Mentioned in PR #39" in out and "https://example.org/pull/39" in out
    assert "compare [ready]" in out and "export [ready]" in out and "Open PRs unchecked" not in out
    assert run(repo, "ready", "research", github=True) == 0
    assert "'grant ready all research --include-github'" in capsys.readouterr().out
    write(repo, "gh", "#!/bin/sh\necho 'offline' >&2\nexit 1\n")
    assert run(repo, "brief", github=True, as_json=True) == 1
    assert not capsys.readouterr().out
    assert run(repo, "brief", github=True) == 1
    result = capsys.readouterr()
    assert "GitHub check failed: offline" in result.err and not result.out
    assert run(repo, "ready", github=True) == 1
    assert not capsys.readouterr().out
    assert run(repo, "brief") == 0


def test_pr_scope_separates_work_from_follow_up_and_preserves_readiness(
    repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    labels = task("label", "research")
    trace = task("trace", "implementation")
    match = task("match", "implementation", depends=("label", "trace"))
    other = task("other", "research")
    epic(repo, "story", labels, trace, match, other)
    pr = {
        "number": 59,
        "title": "Direct trace",
        "url": "https://example.org/pull/59",
        "headRefName": "feat/label",
        "isDraft": True,
        "body": "Completes: `label`, `trace`\nFollow-up: `match`\n\nSee `other` and `trace`.",
    }
    write(repo, "gh", f"#!/bin/sh\nprintf '%s\\n' '{json.dumps([pr])}'\n")
    (repo / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", str(repo), prepend=":")
    offline = json_view(repo, capsys, "brief")
    snapshot = Snapshot([project.parse_epic((repo / "docs/project/story.yaml").read_text())])
    pulls = project_prs.open_prs(repo)
    project.brief(repo, snapshot, pulls, as_json=True)
    online = cast(dict[str, object], json.loads(capsys.readouterr().out))
    assert online["ready"] == offline["ready"] and online["blockers"] == offline["blockers"]
    [pull] = json_rows(json_record(online["github"])["pull_requests"])
    assert pull["scope"] == {"label": "completes", "trace": "completes", "match": "follow_up"}
    assert json_record(pull["branch_task"])["id"] == "label"
    assert [row["id"] for row in json_rows(pull["mentions"])] == ["match", "other", "trace"]
    assert "body" not in pull
    project.brief(repo, snapshot, pulls, as_json=False)
    out = capsys.readouterr().out
    assert "In scope for PR #59 / label" in out and "In scope for PR #59 / trace" in out
    assert "Mentioned in PR #59 / other" in out
    assert "Completes on merge  label [ready], trace [ready]" in out
    assert "Follow-up  match [blocked]" in out and "Description mentions  other [ready]" in out
    # Even if the PR is still open when prerequisites land, the next task is available.
    labels.update(status="done", evidence={"findings": ["results.md"]})
    trace.update(status="done", evidence={"spec": [SPEC], "code": ["retrieve.py"], "tests": ["tests/test_retrieve.py"]})
    epic(repo, "story", labels, trace, match, other)
    assert run(repo, "ready", "implementation", github=True) == 0
    out = capsys.readouterr().out
    assert "Follow-up to PR #59 / story" in out and "match [ready]" in out
    assert "In scope for PR #59" not in out


def test_pr_declarations_are_explicit_and_local_to_each_pr():
    def pull(number: int, body: str) -> project_prs.PullRequest:
        return project_prs.PullRequest(
            number=number,
            title="Example",
            url="https://example.org",
            headRefName="feat/match",
            isDraft=False,
            body=body,
        )

    first = pull(
        1,
        """- Completes: `label`, `label`
- Follow-up: `match`
- follow-up: `label`
- Completes: `label`

> Completes: `quoted`

Completes: plain
Completes: `prose` after `other`
See `match` and `label`.

```markdown
Completes: `example`
```
""",
    )
    assert first.references == {
        "label": "conflict",
        "match": "follow_up",
        "quoted": "mention",
        "prose": "mention",
        "other": "mention",
    }
    second = pull(2, "Completes: `match`")
    assert project_prs.hint([first, second], "match") == "Follow-up to PR #1 / In scope for PR #2 / "
    assert project_prs.hint([first], "label") == "Conflicting scope in PR #1 / "


def test_dependencies_trace_each_path_across_epics(repo: Path, capsys: pytest.CaptureFixture[str]):
    rule = task("rule", "design", status="done", evidence={"spec": [SPEC]})
    epic(repo, "rules", rule, task("review", "research", depends=("rule",)), state="paused")
    epic(
        repo,
        "pilot",
        task("retrieve", "implementation", depends=("review",)),
        task("inspect", "evaluation", depends=("review",)),
        task("unrelated", "research"),
        state="planned",
    )
    epic(repo, "history", task("replay", "evaluation", depends=("retrieve", "inspect")))
    assert run(repo, "dependencies", "replay") == 0
    assert capsys.readouterr().out.splitlines() == [
        "replay [blocked]  history (active)",
        "├─ retrieve [blocked]  pilot (planned)",
        "│  └─ review [paused]  rules (paused)",
        "│     └─ rule [done]  rules (paused)",
        "└─ inspect [blocked]  pilot (planned)",
        "   └─ review [paused]  rules (paused) (shown above)",
    ]
    assert run(repo, "dependencies", "unrelated") == 0
    assert "unrelated [ready]  pilot (planned)\nNo prerequisites." in capsys.readouterr().out
    assert run(repo, "dependencies", "history") == 1
    result = capsys.readouterr()
    assert "Unknown task: history" in result.err and not result.out


def gantt(repo: Path) -> dict[str, dict[str, object]]:
    assert run(repo, "gantt") == 0
    html = (repo / "build/project-gantt.html").read_text(encoding="utf-8")
    data = html.split('<script type="application/json" id="tasks">')[1].split("</script>")[0]
    rows = cast(list[dict[str, object]], json.loads(data))
    return {str(row["id"]): row for row in rows}


def test_gantt_parallel_work_and_longest_dependency_chain(repo: Path):
    rule = task("rule", "design", status="done", evidence={"spec": [SPEC]})
    sample = task("review-sample", "research", status="in_progress", depends=("rule",))
    epic(repo, "pilot", rule, sample, task("find-reports", "implementation"))
    epic(
        repo,
        "history",
        task("measure-misses", "evaluation", depends=("review-sample", "find-reports")),
        task("replay", "evaluation", depends=("measure-misses", "find-reports")),
        state="planned",
    )
    rows = gantt(repo)
    assert {key: row["stage"] for key, row in rows.items()} == {
        "review-sample": 1,
        "find-reports": 1,
        "measure-misses": 2,
        "replay": 3,
    }
    assert rows["review-sample"]["state"] == "in_progress"
    assert rows["review-sample"]["done"] == ["rule"]
    assert rows["review-sample"]["needs"] == []
    assert rows["find-reports"]["state"] == "ready"
    assert rows["measure-misses"]["focus"] == "planned"
    assert rows["measure-misses"]["needs"] == ["review-sample", "find-reports"]


def test_gantt_paused_prerequisites_propagate_until_resumed(repo: Path):
    rule = task("rule", "design", status="done", evidence={"spec": [SPEC]})
    sample = task("sample", "research")
    epic(repo, "sources", rule, sample, state="paused", pause_reason="Awaiting review")
    epic(
        repo,
        "pilot",
        task("retrieve", "implementation", depends=("rule",)),
        task("measure", "evaluation", depends=("retrieve", "sample")),
        task("replay", "evaluation", depends=("measure",)),
    )
    rows = gantt(repo)
    assert rows["sample"]["reason"] == "Awaiting review"
    assert rows["sample"]["state"] == "paused"
    assert rows["measure"]["state"] == "blocked"
    assert rows["retrieve"]["stage"] == 1
    assert all(rows[key]["stage"] is None for key in ("sample", "measure", "replay"))

    epic(repo, "sources", rule, sample)
    rows = gantt(repo)
    assert [rows[key]["stage"] for key in ("sample", "measure", "replay")] == [1, 2, 3]


def test_gantt_empty_and_escaped_output_and_failed_refresh(repo: Path, capsys: pytest.CaptureFixture[str]):
    output = repo / "build/project-gantt.html"
    assert gantt(repo) == {}
    html = output.read_text(encoding="utf-8")
    assert "<title>Grant · Dependency stages</title>" in html
    assert "Grant / Project roadmap" in html
    assert output.as_uri() in capsys.readouterr().out
    title = 'Read "</script><b>example</b>" & review'
    epic(repo, "pilot", task("review", "research", title=title))
    assert gantt(repo)["review"]["title"] == title
    original = output.read_bytes()
    epic(repo, "pilot", task("review", "research", depends=("review",)))
    assert run(repo, "gantt") == 1
    assert "cycle" in capsys.readouterr().err
    assert output.read_bytes() == original


def test_summary_counts_work_across_epics(repo: Path, capsys: pytest.CaptureFixture[str]):
    sample = task("review-sample", "research", status="in_progress")
    epic(repo, "sample", sample)
    rule = task("match-rule", "design", status="done", evidence={"spec": [SPEC]})
    retrieve = task("find-reports", "implementation", depends=("match-rule",))
    measure = task("measure-misses", "evaluation", depends=("review-sample",))
    epic(repo, "retrieval", rule, retrieve, measure)

    assert run(repo, "summary") == 0
    assert [" ".join(line.split()) for line in capsys.readouterr().out.splitlines() if line] == [
        "Epic State Done Doing Ready Blocked Paused Total",
        "Forecast",
        "retrieval Active 1 0 1 1 0 3",
        "sample Active 0 1 0 0 0 1",
        "Active epics 1 1 1 1 0 4",
        "Total (2 epics) 1 1 1 1 0 4",
    ]

    sample.update(status="done", evidence={"findings": ["results.md"]})
    epic(repo, "sample", sample)
    assert run(repo, "summary") == 0
    rows = capsys.readouterr().out.splitlines()
    assert " ".join(rows[2].split()) == "retrieval Active 1 0 2 0 0 3"
    assert " ".join(rows[3].split()) == "sample Active 1 0 0 0 0 1"
    assert rows[-1].split()[-6:] == ["2", "0", "2", "0", "0", "4"]


def test_summary_with_no_work(repo: Path, capsys: pytest.CaptureFixture[str]):
    assert run(repo, "summary") == 0
    assert capsys.readouterr().out.strip() == "No epics tracked."
    epic(repo, "empty", state="planned")
    assert run(repo, "summary") == 0
    rows = capsys.readouterr().out.splitlines()
    assert " ".join(rows[2].split()) == "empty Planned 0 0 0 0 0 0"
    assert rows[-1].startswith("Total (1 epic)")


def test_summary_uses_roadmap_sections_and_checks_backlinks(repo: Path, capsys: pytest.CaptureFixture[str]):
    intro = "# Roadmap\n## Forecast\n### Samples\n[Review](../project/review.yaml)\n"
    other = "## **Further** studies\n[Analysis](../project/analysis.yaml)\n"
    write(repo, "docs/research/roadmap.md", intro + other)
    epic(repo, "review", task("sample", "research"))
    epic(repo, "analysis", task("compare", "evaluation"), roadmap="docs/research/roadmap.md#further-studies")
    assert run(repo, "summary") == 0
    out = capsys.readouterr().out
    assert out.index("Forecast") < out.index("review") < out.index("Further studies") < out.index("analysis")
    assert "review Active" in " ".join(out.split())
    assert run(repo, "check") == 0
    assert "no link back" not in capsys.readouterr().err

    # Moving the link to a sibling leaves both the target file and the original heading intact.
    write(repo, "docs/research/roadmap.md", "# Roadmap\n## Forecast\n" + other + "[Review](../project/review.yaml)\n")
    assert run(repo, "check") == 0
    assert f"{ROADMAP} has no link back to docs/project/review.yaml" in capsys.readouterr().err


def test_pause_and_resume_preserve_progress_and_dependencies(repo: Path, capsys: pytest.CaptureFixture[str]):
    rule = task("rule", "design", status="done", evidence={"spec": [SPEC]})
    sample = task("sample", "research", status="in_progress")
    retrieve = task("retrieve", "implementation", depends=("rule",))
    measure = task("measure", "evaluation", depends=("sample",))
    epic(repo, "pilot", rule, sample, retrieve, measure, state="paused", pause_reason="Waiting for archive access")
    epic(
        repo,
        "other",
        task("use-rule", "implementation", depends=("rule",)),
        task("use-reports", "implementation", depends=("retrieve",)),
    )
    assert run(repo, "summary") == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "pilot Paused 1 0 0 0 3 4" in out
    assert "other Active 0 0 1 1 0 2" in out
    assert "Total (2 epics) 1 0 1 1 3 6" in out
    assert run(repo, "status") == 0
    out = capsys.readouterr().out
    assert "pilot [paused]" in out and "Waiting for archive access" in out
    assert "sample [paused, previously in progress]" in out and "measure [paused, blocked by sample]" in out
    assert "use-reports [blocked by retrieve]" in out
    for lane in ("", "implementation"):
        assert run(repo, "ready", lane) == 0
        out = capsys.readouterr().out
        assert "use-rule [ready]" in out and out.count("[ready]") == 1

    epic(repo, "pilot", rule, sample, retrieve, measure)
    assert run(repo, "ready") == 0
    assert "retrieve [ready]" in capsys.readouterr().out
    assert run(repo, "status", "docs/specs/forecast.md") == 0
    out = capsys.readouterr().out
    assert "pilot [active]" in out and "rule [done]" in out


def test_epic_state_is_explicit_even_before_tasks_exist(repo: Path, capsys: pytest.CaptureFixture[str]):
    path = "docs/project/later.yaml"
    epic(repo, "later", state="planned")
    data = f"id: later\ncapability: Forecasts\nscope: A future trial\nroadmap: {ROADMAP}\n"
    write(repo, path, data)
    assert run(repo, "check") == 1
    assert "state" in capsys.readouterr().err
    for state in ("planned", "active", "paused", "completed"):
        write(repo, path, data + f"state: {state}\n")
        assert run(repo, "summary") == 0
        assert f"later {state.capitalize()} 0 0 0 0 0 0" in " ".join(capsys.readouterr().out.split())
        assert run(repo, "status") == 0
        assert f"later [{state}]" in capsys.readouterr().out


def test_invalid_epic_states_cannot_hide_work(repo: Path, capsys: pytest.CaptureFixture[str]):
    sample = task("sample", "research")
    epic(repo, "pilot", sample, state="automatic")
    assert run(repo, "check") == 1
    assert "state" in capsys.readouterr().err
    epic(repo, "pilot", sample, state="active", pause_reason="Still waiting")
    assert run(repo, "check") == 1
    assert "pause_reason" in capsys.readouterr().err
    epic(repo, "pilot", sample, state="completed")
    assert run(repo, "summary") == 1
    assert "completed epic has unfinished tasks" in capsys.readouterr().err


def test_focus_changes_the_queue_without_changing_tasks(repo: Path, capsys: pytest.CaptureFixture[str]):
    rule = task("rule", "design", status="done", evidence={"spec": [SPEC]})
    sample = task("sample", "research")
    epic(repo, "later", rule, sample, state="planned")
    epic(repo, "pilot", task("retrieve", "implementation", depends=("rule",)), state="active")
    epic(repo, "hold", task("trial", "research"), state="paused")
    assert run(repo, "summary") == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "later Planned 1 0 1 0 0 2" in out
    assert "Active epics 0 0 1 0 0 1" in out
    assert "Total (3 epics) 1 0 2 0 1 4" in out
    assert run(repo, "ready") == 0
    out = capsys.readouterr().out
    assert "retrieve [ready]" in out and "sample" not in out
    assert run(repo, "ready", "research", include_planned=True) == 0
    out = capsys.readouterr().out
    assert "later [planned]" in out and "sample [ready]" in out
    assert "trial" not in out and "retrieve" not in out
    epic(repo, "later", rule, sample, state="active")
    assert run(repo, "ready", "research") == 0
    assert "sample [ready]" in capsys.readouterr().out


def test_lane_filter_keeps_blockers_from_other_lanes(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(
        repo,
        "forecast",
        task("review-sample", "research"),
        task("find-reports", "implementation"),
        task("measure-misses", "evaluation", depends=("review-sample", "find-reports")),
    )
    assert run(repo, "status") == 0
    out = capsys.readouterr().out
    assert "measure-misses [blocked by review-sample, find-reports]" in out and "grant help" in out
    assert run(repo, "ready", "evaluation") == 0
    out = capsys.readouterr().out
    assert "No ready tasks in active epics" in out and "'grant ready all evaluation'" in out
    assert run(repo, "ready", "research") == 0
    out = capsys.readouterr().out
    assert "review-sample [ready]" in out and "find-reports" not in out


def test_cross_epic_readiness_and_reverse_lookup(repo: Path, capsys: pytest.CaptureFixture[str]):
    rule = task("match-rule", "design", status="done", evidence={"spec": [SPEC]})
    sample = task("review-sample", "research", depends=("match-rule",), status="in_progress")
    epic(repo, "sample", rule, sample)
    retrieval = task(
        "find-reports",
        "implementation",
        depends=("match-rule",),
        status="done",
        evidence={"spec": [SPEC], "code": ["retrieve.py"], "tests": ["tests/test_retrieve.py"]},
    )
    measure = task("measure-misses", "evaluation", depends=("review-sample", "find-reports"))
    epic(repo, "retrieval", retrieval, measure)
    assert run(repo, "check") == 0
    assert "Warning" in capsys.readouterr().err
    assert run(repo, "status") == 0
    out = capsys.readouterr().out
    assert out.count("Forecasts") == 1
    assert "research  1 in_progress" in out and "tooling  untracked" in out
    assert "measure-misses [blocked by review-sample]" in out
    assert run(repo, "ready", "evaluation") == 0
    assert "measure-misses" not in capsys.readouterr().out

    sample.update(status="done", evidence={"findings": ["results.md"]})
    epic(repo, "sample", rule, sample)
    assert run(repo, "ready", "evaluation") == 0
    assert "measure-misses [ready]" in capsys.readouterr().out
    assert run(repo, "status", "tests/test_retrieve.py") == 0
    out = capsys.readouterr().out
    assert "find-reports" in out and SPEC in out and "Check late openings." in out
    assert "measure-misses" not in out
    assert run(repo, "status", "docs/specs/forecast.md") == 0
    out = capsys.readouterr().out
    assert "match-rule" in out and "find-reports" in out and "sample [active]" in out


def test_negative_result_and_retirement(repo: Path, capsys: pytest.CaptureFixture[str]):
    trial = task(
        "trial-scoring",
        "evaluation",
        status="done",
        evidence={"report": ["results.md"]},
        conclusion="Missed the target. Keep human review.",
    )
    report = task("report-trial", "research", depends=("trial-scoring",))
    investigate = task("investigate-errors", "research", depends=("trial-scoring",))
    epic(repo, "scoring", trial, report, investigate)
    assert run(repo, "status") == 0
    assert "Missed the target" in capsys.readouterr().out
    assert run(repo, "ready") == 0
    out = capsys.readouterr().out
    assert "report-trial [ready]" in out and "investigate-errors [ready]" in out
    assert out.count("[ready]") == 2

    epic(repo, "scoring", report)
    assert run(repo, "check") == 1
    assert "report-trial: depends_on: unknown task trial-scoring" in capsys.readouterr().err
    epic(repo, "scoring")
    assert run(repo, "ready") == 0
    assert "No ready tasks in active epics" in capsys.readouterr().out
    assert run(repo, "status") == 0
    assert "scoring [active]" in capsys.readouterr().out


@pytest.mark.parametrize("status", ["in_progress", "done"])
def test_reopened_prerequisite_blocks_all_views(repo: Path, capsys: pytest.CaptureFixture[str], status: str):
    epic(repo, "a", task("one", "design"))
    epic(repo, "b", task("two", "design", depends=("one",), status=status, evidence={"spec": [SPEC]}))
    for command in ("check", "summary", "status", "ready", "gantt", "dependencies"):
        assert run(repo, command) == 1
        result = capsys.readouterr()
        assert "b.yaml: two: depends_on: unfinished prerequisite one" in result.err
        assert not result.out


def test_ids_are_global_and_cycles_cross_epics(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "a", task("one", "research", depends=("two",)))
    epic(repo, "b", task("two", "design", depends=("one",)))
    assert run(repo, "check") == 1
    assert "depends_on: cycle" in capsys.readouterr().err
    epic(repo, "b", task("one", "research"), task("a", "design"))
    assert run(repo, "check") == 1
    err = capsys.readouterr().err
    assert "one: duplicate id" in err and "a: duplicate id" in err


@pytest.mark.parametrize(
    ("lane", "fields", "expected"),
    [
        ("research", {}, "evidence.findings"),
        ("design", {}, "evidence.spec"),
        ("evaluation", {"conclusion": "No effect"}, "evidence.report"),
        ("evaluation", {"evidence": {"report": ["results.md"]}}, "conclusion"),
        ("tooling", {"evidence": {"code": ["retrieve.py"]}}, "evidence.usage"),
        ("implementation", {"evidence": {"spec": [SPEC], "code": ["retrieve.py"]}}, "tests or documented"),
        (
            "implementation",
            {"evidence": {"code": ["retrieve.py"], "tests": ["tests/test_retrieve.py"]}},
            "evidence.spec",
        ),
        ("design", {"evidence": {"spec": []}}, "evidence.spec"),
        ("design", {"evidence": {"spec": ["results.md"]}}, "expected an owning spec"),
        ("design", {"status": "blocked"}, "status"),
        ("design", {"acceptance": [" "]}, "acceptance"),
        ("unknown", {}, "lane"),
        ("evaluation", {"typo": True}, "typo"),
    ],
)
def test_task_errors_name_the_source_and_field(
    repo: Path, capsys: pytest.CaptureFixture[str], lane: str, fields: dict[str, object], expected: str
):
    epic(repo, "forecast", task("work", lane, status="done") | fields)
    assert run(repo, "check") == 1
    err = capsys.readouterr().err
    assert "docs/project/forecast.yaml: work:" in err and expected in err


@pytest.mark.parametrize(
    "target",
    [
        "local.md",
        "unstaged.md",
        "missing.py",
        "docs/specs/forecast.md#absent",
        "retrieve.py#absent",
        "../other",
        "https://example.org",
        "/retrieve.py",
        "docs/specs/",
    ],
)
def test_invalid_targets(repo: Path, capsys: pytest.CaptureFixture[str], target: str):
    write(repo, "local.md", "# Local")
    write(repo, "unstaged.md", "# New")
    epic(repo, "forecast", task("work", "implementation", evidence={"code": [target]}))
    assert run(repo, "check") == 1
    assert "work: evidence.code:" in capsys.readouterr().err


def test_manual_verification_and_bad_roadmap(repo: Path, capsys: pytest.CaptureFixture[str]):
    item = task(
        "cleanup",
        "implementation",
        status="done",
        no_contract="Internal refactor",
        evidence={"code": ["retrieve.py"], "verification": ["results.md#findings"]},
    )
    epic(repo, "forecast", item)
    assert run(repo, "check") == 0
    epic(repo, "forecast", item, roadmap="docs/research/roadmap.md#missing")
    assert run(repo, "check") == 1
    assert "forecast: roadmap: missing heading" in capsys.readouterr().err


def test_duplicate_yaml_fields_and_parse_failure(repo: Path, capsys: pytest.CaptureFixture[str]):
    write(repo, "docs/project/a.yaml", "tasks: []\ntasks: []\n")
    write(repo, "docs/project/b.yaml", "tasks: [\n")
    _ = subprocess.run(["git", "add", "docs/project"], cwd=repo, check=True)
    assert run(repo, "check") == 1
    err = capsys.readouterr().err
    assert "a.yaml: duplicate key" in err and "b.yaml:" in err


def documented_yaml(section: str) -> str:
    root = Path(__file__).resolve().parents[1]
    guide = (root / "docs/records.md").read_text(encoding="utf-8")
    body = guide.split(f"\n## {section}\n", 1)[1].split("\n## ", 1)[0]
    return body.split("```yaml\n", 1)[1].split("```", 1)[0]


def test_documented_tooling_task(repo: Path, capsys: pytest.CaptureFixture[str]):
    example = documented_yaml("Evidence")
    write(
        repo,
        "docs/project/tools.yaml",
        f"""id: agent-tooling
state: active
capability: Agent tooling
scope: Documentation checks
roadmap: {ROADMAP}
tasks:
{example}""",
    )
    for path in ("tools/check_docs.py", "tools/docs.just", "tests/test_docs_check.py"):
        write(repo, path, "")
    _ = subprocess.run(["git", "add", "tools", "tests", "docs/project"], cwd=repo, check=True)
    assert run(repo, "status", "tests/test_docs_check.py") == 0
    out = capsys.readouterr().out
    assert "check-design-index [done]" in out and "tools/check_docs.py" in out


@pytest.mark.parametrize("scratch", ["scratch.yaml", "unstaged.yml"])
def test_local_epic_cannot_supply_a_prerequisite(repo: Path, capsys: pytest.CaptureFixture[str], scratch: str):
    epic(repo, "forecast", task("review-sample", "research", depends=("match-rule",)))
    write(repo, ".gitignore", "scratch.yaml\n")
    record = {
        "id": "rules",
        "state": "active",
        "capability": "Forecasts",
        "scope": "Matching",
        "roadmap": ROADMAP,
        "tasks": [task("match-rule", "design", status="done", evidence={"spec": [SPEC]})],
    }
    write(repo, f"docs/project/{scratch}", yaml.safe_dump(record))
    for command in ("check", "summary", "status", "ready", "gantt", "dependencies"):
        assert run(repo, command, "research" if command == "ready" else "") == 1
        result = capsys.readouterr()
        assert not result.out
        assert scratch in result.err and "not tracked by Git" in result.err
        assert "unknown task match-rule" in result.err


def test_reopened_result_waits_for_revalidation(repo: Path, capsys: pytest.CaptureFixture[str]):
    sample = task("sample", "research")
    measure = task(
        "measure", "evaluation", depends=("sample",), conclusion="Recovered 100%", evidence={"report": ["results.md"]}
    )
    epic(repo, "forecast", sample, measure)
    assert run(repo, "status") == 0
    out = capsys.readouterr().out
    assert "blocked by sample" in out and "Previous result (awaiting revalidation): Recovered 100%" in out

    sample.update(status="done", evidence={"findings": ["results.md"]})
    epic(repo, "forecast", sample, measure)
    assert run(repo, "ready", "evaluation") == 0
    assert "Previous result (awaiting revalidation): Recovered 100%" in capsys.readouterr().out
    for state in ("in_progress", "done"):
        measure.update(status=state)
        epic(repo, "forecast", sample, measure)
        assert run(repo, "status", "results.md") == 0
        out = capsys.readouterr().out
        if state == "done":
            assert "Result: Recovered 100%" in out and "awaiting revalidation" not in out
        else:
            assert "Previous result (awaiting revalidation): Recovered 100%" in out


def test_only_designs_in_specs_are_owning_specs(repo: Path, capsys: pytest.CaptureFixture[str]):
    design = "docs/specs/student-model.md"
    write(repo, design, "# Student model\n")
    write(repo, "docs/research/experiment-design.md", "# Unlisted\n")
    write(
        repo,
        "docs/specs/README.md",
        "[Research](../research/experiment-design.md)\n[Student model](student-model.md#student-model)\n",
    )
    _ = subprocess.run(["git", "add", "docs"], cwd=repo, check=True)
    for path in (design, design + "#student-model"):
        epic(repo, "model", task("student", "design", status="done", evidence={"spec": [path]}))
        assert run(repo, "check") == 0
        assert "2 specs have no tracked tasks" in capsys.readouterr().err
        assert run(repo, "status", design) == 0
        assert "student [done]" in capsys.readouterr().out
    for path in (ROADMAP, "docs/research/experiment-design.md"):
        epic(repo, "model", task("student", "design", status="done", evidence={"spec": [path]}))
        assert run(repo, "check") == 1
        assert "expected an owning spec" in capsys.readouterr().err


def commit_tracker(repo: Path) -> None:
    _ = subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "snapshot"],
        cwd=repo,
        check=True,
    )


def test_changes_compares_focus_and_parallel_work(repo: Path, capsys: pytest.CaptureFixture[str]):
    review = task(
        "review",
        "research",
        status="in_progress",
        progress="Drafts.",
        next_step="Read them.",
        evidence={"findings": ["results.md"]},
    )
    epic(repo, "pilot", review, task("score", "evaluation", depends=("review",)), focus=True)
    query = task("query", "evaluation", depends=("store",))
    replay = task("replay", "evaluation", depends=("query",))
    epic(repo, "storage", task("store", "research"), query, replay, task("other", "research"))
    commit_tracker(repo)
    epic(
        repo,
        "pilot",
        dict(review, progress="Nine drafts.", next_step="Approve them."),
        task("score", "evaluation", depends=("review",)),
        focus=True,
    )
    epic(
        repo,
        "storage",
        task("store", "research", status="done", evidence={"findings": ["results.md"]}),
        dict(query, status="done", conclusion="Cutoff reproduced.", evidence={"report": ["results.md"]}),
        replay,
        task("other", "research"),
    )
    assert run(repo, "changes", "HEAD") == 0
    out = capsys.readouterr().out
    assert "+ tracked changes" in out and "Focus blockers unchanged  review" in out
    assert "Nine drafts." in out and "Approve them." in out and "results.md" in out
    assert "query [storage / blocked → done]" in out and "Result  Cutoff reproduced." in out
    base = out.split("Tracker changes  ")[1].split()[0]
    assert f"'grant findings since {base}'" in out
    assert "'grant ready --include-github'" in out
    ready = out.split("Newly ready in active epics")[1]
    assert "replay [storage / blocked → ready]" in ready and "Prerequisites completed  query" in ready
    assert "query [" not in ready and "other [" not in out
    commit_tracker(repo)
    assert run(repo, "changes", "HEAD") == 0
    assert "No tracker changes." in capsys.readouterr().out
    assert run(repo, "changes", "HEAD~1") == 0
    assert "Nine drafts." in capsys.readouterr().out


def test_changes_distinguishes_revised_and_reopened_results(repo: Path, capsys: pytest.CaptureFixture[str]):
    trial = task("trial", "evaluation", status="done", conclusion="Old result.", evidence={"report": ["results.md"]})
    epic(repo, "pilot", trial, task("ship", "implementation", depends=("trial",)), focus=True)
    commit_tracker(repo)
    epic(
        repo,
        "pilot",
        dict(trial, conclusion="Corrected."),
        task("ship", "implementation", depends=("trial",)),
        focus=True,
    )
    assert run(repo, "changes", "HEAD") == 0
    out = capsys.readouterr().out
    assert "Revised result  Corrected." in out and "Completed" not in out
    epic(repo, "pilot", dict(trial, status="planned"), task("ship", "implementation", depends=("trial",)), focus=True)
    assert run(repo, "changes", "HEAD") == 0
    out = capsys.readouterr().out
    assert "Focus blockers  trial" in out and "ship [pilot / ready → blocked]" in out
    assert "Previous result awaiting revalidation" in out and "Old result." not in out


def test_changes_handles_focus_switch_activation_and_removal(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "pilot", task("review", "research"), task("retire", "research"), focus=True)
    epic(repo, "future", task("experiment", "research"), state="planned")
    commit_tracker(repo)
    epic(repo, "pilot", task("review", "research"), state="paused", pause_reason="Need data.")
    epic(repo, "future", task("experiment", "research"), focus=True)
    epic(repo, "later", task("someday", "research"), state="planned")
    assert run(repo, "changes", "HEAD") == 0
    out = capsys.readouterr().out
    assert "Focus changed  pilot → future" in out and "active → paused / Need data." in out
    assert "review [pilot / ready → paused]" in out and "Removed\n  retire" in out
    ready = out.split("Newly ready in active epics")[1]
    assert "experiment [future / ready in planned epic → ready]" in ready and "someday" not in ready


def test_changes_reads_unstaged_edits_and_respects_historical_paths(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "pilot", task("trial", "research", status="done", evidence={"findings": ["results.md"]}))
    commit_tracker(repo)
    _ = (repo / "results.md").rename(repo / "renamed.md")
    _ = subprocess.run(["git", "add", "renamed.md"], cwd=repo, check=True)
    path = repo / "docs/project/pilot.yaml"
    write(repo, "docs/project/pilot.yaml", path.read_text().replace("results.md", "renamed.md"))
    assert run(repo, "changes", "HEAD") == 0
    out = capsys.readouterr().out
    assert "Changed  evidence" in out and "renamed.md" in out
    assert "results.md" in subprocess.check_output(["git", "show", ":docs/project/pilot.yaml"], cwd=repo, text=True)


def test_changes_fails_closed_on_missing_or_invalid_history(repo: Path, capsys: pytest.CaptureFixture[str]):
    commit_tracker(repo)
    epic(repo, "pilot", task("review", "evaluation", depends=("absent",)))
    commit_tracker(repo)
    epic(repo, "pilot", task("review", "evaluation"))
    for ref, message in [
        ("HEAD", "unknown task absent"),
        ("HEAD~1", "no tracker records"),
        ("--help", "single local Git commit"),
        ("no-such-tag", "single local Git commit"),
    ]:
        assert run(repo, "changes", ref) == 1
        output = capsys.readouterr()
        assert message in output.err and not output.out


def test_changes_partial_unblock_keeps_task_out_of_ready_list(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "pilot", task("ship", "implementation", depends=("store", "review")), focus=True)
    epic(repo, "parallel", task("store", "research"), task("review", "research"))
    commit_tracker(repo)
    epic(
        repo,
        "parallel",
        task("store", "research", status="done", evidence={"findings": ["results.md"]}),
        task("review", "research"),
    )
    assert run(repo, "changes", "HEAD") == 0
    out = capsys.readouterr().out
    assert "Previous focus blockers  review, store" in out and "Focus blockers  review" in out
    assert "ship [pilot / blocked]" in out and "Prerequisites completed  store" in out
    assert "Waiting for  review" in out and "Newly ready" not in out


REVIEW = {"kind": "review", "description": "Nine drafts await review.", "action": "Check the source text."}
DATA = {"kind": "data", "description": "Missing outcomes.", "action": "Find the original reports."}


def test_dependency_views_separate_open_tasks_and_external_conditions(repo: Path, capsys: pytest.CaptureFixture[str]):
    done = task("rule", "design", status="done", evidence={"spec": [SPEC]})
    review = task("review", "research", status="in_progress", depends=("rule",), external_dependencies=[REVIEW])
    epic(repo, "pilot", done, review, task("score", "evaluation", depends=("review",)), focus=True)
    epic(repo, "history", task("archive", "research", external_dependencies=[DATA]), state="paused")
    assert run(repo, "dependencies") == 0
    overview = capsys.readouterr().out
    assert "review [in_progress]" in overview and "archive [paused]" in overview
    assert "rule" not in overview and "score [blocked]" in overview
    assert run(repo, "deps", "external") == 0
    external = capsys.readouterr().out
    assert "[review] Nine drafts" in external and REVIEW["action"] in external
    assert DATA["action"] in external and "score" not in external
    assert run(repo, "dependencies", "internal") == 0
    internal = capsys.readouterr().out
    assert "Waiting for  review" in internal and REVIEW["description"] not in internal
    assert overview == external + "\n" + internal
    assert run(repo, "deps", "score") == 0
    tree = capsys.readouterr().out
    assert "rule [done]" in tree and REVIEW["action"] in tree and "archive" not in tree
    assert run(repo, "brief") == 0
    brief = capsys.readouterr().out
    assert "review [in_progress] 1 downstream / completion alone unlocks score" in brief
    assert REVIEW["description"] in brief and DATA["description"] not in brief
    assert run(repo, "show", "review") == 0
    assert REVIEW["action"] in capsys.readouterr().out
    assert run(repo, "status") == 0
    assert DATA["action"] in capsys.readouterr().out
    rows = gantt(repo)
    assert rows["review"]["stage"] is None and rows["score"]["stage"] is None
    assert REVIEW["action"] in str(rows["review"]["external"])
    epic(
        repo,
        "pilot",
        done,
        dict(review, external_dependencies=[]),
        task("score", "evaluation", depends=("review",)),
        focus=True,
    )
    epic(repo, "history", task("archive", "research"), state="paused")
    assert run(repo, "deps", "external") == 0
    assert "None." in capsys.readouterr().out
    rows = gantt(repo)
    assert rows["review"]["state"] == "in_progress" and rows["review"]["stage"] == 1
    assert rows["score"]["state"] == "blocked" and rows["score"]["stage"] == 2
    assert rows["archive"]["state"] == "paused" and rows["archive"]["stage"] is None


def test_external_wait_survives_internal_completion_and_partial_resolution(
    repo: Path, capsys: pytest.CaptureFixture[str]
):
    store = task("store", "research")
    trial = task("trial", "evaluation", depends=("store",))
    report = task("report", "research", depends=("trial",))
    epic(repo, "pilot", store, dict(trial, external_dependencies=[DATA, REVIEW]), report, focus=True)
    assert run(repo, "brief") == 0
    brief = capsys.readouterr().out
    assert "Blocking pilot  store, trial" in brief
    assert "store [ready] 2 downstream / completion alone unlocks none" in brief
    assert "trial [blocked] 1 downstream / completion alone unlocks report" in brief
    commit_tracker(repo)
    done = dict(store, status="done", evidence={"findings": ["results.md"]})
    epic(repo, "pilot", done, dict(trial, external_dependencies=[REVIEW]), report, focus=True)
    assert run(repo, "ready", include_planned=True) == 0
    assert "No ready tasks." in capsys.readouterr().out
    assert run(repo, "changes", "HEAD") == 0
    out = capsys.readouterr().out
    assert "Removed external dependency  [data]" in out and REVIEW["action"] in out
    assert "Newly ready" not in out
    assert run(repo, "summary") == 0
    assert capsys.readouterr().out.splitlines()[-1].split()[-6:] == ["1", "0", "0", "2", "0", "3"]
    epic(repo, "pilot", done, trial, report, focus=True)
    assert run(repo, "changes", "HEAD") == 0
    assert "trial [pilot / blocked → ready]" in capsys.readouterr().out
    assert run(repo, "ready") == 0
    assert "trial [ready]" in capsys.readouterr().out
    assert gantt(repo)["trial"]["stage"] == 1


def test_external_dep_without_internal_edges_and_keyword_task(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "pilot", task("external", "research", external_dependencies=[DATA]), focus=True)
    assert run(repo, "deps", "task:external") == 0
    out = capsys.readouterr().out
    assert "external [blocked]" in out and DATA["action"] in out and "No prerequisites" not in out
    assert run(repo, "brief") == 0
    assert "Blocking pilot  external" in capsys.readouterr().out
    assert run(repo, "dependencies", "internal") == 0
    assert "None." in capsys.readouterr().out
    epic(repo, "pilot", task("external", "research"), state="paused")
    assert run(repo, "show", "external") == 0
    assert "external [paused]" in capsys.readouterr().out


@pytest.mark.parametrize(
    "waits",
    [
        [dict(REVIEW, kind="unknown")],
        [dict(DATA, description=" ")],
        [dict(DATA, action="")],
        [{"kind": "decision", "description": "Pick a sample."}],
        [DATA, DATA],
        [dict(DATA, extra="typo")],
    ],
)
def test_invalid_external_conditions(repo: Path, capsys: pytest.CaptureFixture[str], waits: list[dict[str, str]]):
    epic(repo, "pilot", task("trial", "research", external_dependencies=waits))
    assert run(repo, "deps") == 1
    output = capsys.readouterr()
    assert "trial: external_dependencies" in output.err and not output.out


def test_done_cannot_have_external_dependencies(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(
        repo,
        "pilot",
        task("trial", "research", status="done", evidence={"findings": ["results.md"]}, external_dependencies=[DATA]),
    )
    assert run(repo, "check") == 1
    assert "resolve outstanding conditions" in capsys.readouterr().err


def test_findings_separates_current_results_from_progress(repo: Path, capsys: pytest.CaptureFixture[str]):
    finding = task(
        "study",
        "research",
        status="done",
        conclusion="No improvement.",
        basis="Nine examples.",
        limits="One source.",
        evidence={"findings": ["results.md"], "spec": [SPEC]},
    )
    reopened = task(
        "repeat",
        "evaluation",
        status="in_progress",
        conclusion="Obsolete estimate.",
        basis="Old sample.",
        limits="Old limits.",
        evidence={"report": ["results.md"]},
    )
    epic(repo, "pilot", finding, reopened, state="paused")
    epic(repo, "focus", task("unscored", "research", status="done", evidence={"findings": ["results.md"]}), focus=True)
    assert run(repo, "findings") == 0
    out = capsys.readouterr().out
    assert out.startswith("focus ") and "No current conclusions" in out
    assert "study [research]  No improvement." in out and "Current conclusions  1" in out
    assert "Obsolete" not in out and "Old sample" not in out
    for scope in ("study", "pilot"):
        assert run(repo, "findings", scope) == 0
        out = capsys.readouterr().out
        assert "Nine examples." in out and "One source." in out and "results.md" in out
        assert "Old sample" not in out and "Obsolete" not in out
    assert run(repo, "findings", "repeat") == 0
    assert "awaiting revalidation" in capsys.readouterr().out
    for key in ("repeat", "unscored", "absent", "study"):
        assert run(repo, "findings", "diff", "study", key) == 1
        result = capsys.readouterr()
        assert result.err and not result.out and "Obsolete" not in result.err


def test_findings_diff_compares_evidence_without_claiming_equal_samples(repo: Path, capsys: pytest.CaptureFixture[str]):
    first = task(
        "first",
        "research",
        status="done",
        conclusion="Ten mentions.",
        basis="Hand labels.",
        limits="Synthetic.",
        evidence={"findings": ["results.md"], "data": ["retrieve.py", SPEC]},
    )
    second = task(
        "second",
        "evaluation",
        status="done",
        depends=("first",),
        conclusion="One author.",
        evidence={"report": ["results.md"], "data": [SPEC, "tests/test_retrieve.py"]},
    )
    epic(repo, "cases", first)
    epic(repo, "pilot", second)
    assert run(repo, "findings", "diff", "first", "second") == 0
    out = capsys.readouterr().out
    assert "A  first" in out and "Ten mentions." in out and "B  second" in out and "One author." in out
    assert "Synthetic." in out and "Limits  Unspecified" in out
    assert f"Shared  {SPEC}" in out and "A only  retrieve.py" in out and "B only  tests/test_retrieve.py" in out
    assert "cannot establish" in out and "second depends on first" in out
    epic(repo, "cases", dict(first, evidence={"findings": ["results.md"]}))
    assert run(repo, "findings", "diff", "second", "first") == 0
    out = capsys.readouterr().out
    assert "Data links are incomplete" in out and "second depends on first" in out


def test_findings_since_compares_commits_and_working_copy(repo: Path, capsys: pytest.CaptureFixture[str]):
    trial = task(
        "trial",
        "evaluation",
        status="done",
        conclusion="Original.",
        basis="Hand labels.",
        limits="Small sample.",
        evidence={"report": ["results.md"]},
    )
    gone = task("retired", "research", status="done", conclusion="Prior.", evidence={"findings": ["results.md"]})
    epic(repo, "pilot", trial, gone)
    commit_tracker(repo)
    updated = dict(trial, conclusion="Revised.", limits="One channel.", evidence={"report": [SPEC]})
    added = task("baseline", "research", status="done", conclusion="New.", evidence={"findings": ["results.md"]})
    epic(repo, "pilot", updated, added)
    commit_tracker(repo)
    epic(repo, "pilot", dict(updated, status="planned"), added)
    assert run(repo, "findings", "since", "HEAD~1", "HEAD") == 0
    out = capsys.readouterr().out
    assert "Added  baseline" in out and "Withdrawn  retired" in out and "Updated  trial" in out
    assert out.index("1 updated") < out.index("Added  baseline")
    assert "Conclusions changed  1" in out
    summary = json_view(repo, capsys, "findings", "since", "HEAD~1", "HEAD")["summary"]
    assert summary == {
        "added": 1,
        "updated": 1,
        "withdrawn": 1,
        "revalidated": 0,
        "fields": {"conclusion": 1, "maturity": 0, "basis": 0, "limits": 1, "title": 0, "evidence": 1, "source": 1},
    }
    assert "- Result  Original." in out and "+ Result  Revised." in out
    assert "- Limits  Small sample." in out and "+ Limits  One channel." in out
    assert "- report  results.md" in out and f"+ report  {SPEC}" in out
    assert "awaiting revalidation" not in out
    assert run(repo, "findings", "since", "HEAD") == 0
    out = capsys.readouterr().out
    assert "Withdrawn  trial" in out and "awaiting revalidation" in out
    assert "Revised." not in out and "baseline" not in out
    commit_tracker(repo)
    epic(repo, "pilot", updated, added)
    assert run(repo, "findings", "since", "HEAD") == 0
    assert "Revalidated  trial" in capsys.readouterr().out
    revived = json_record(json_view(repo, capsys, "findings", "since", "HEAD")["summary"])
    assert revived["revalidated"] == 1 and revived["updated"] == 0
    assert not any(json_record(revived["fields"]).values())
    assert run(repo, "findings", "since", "HEAD~1") == 0
    assert "No changes to recorded findings" in capsys.readouterr().out
    empty = json_record(json_view(repo, capsys, "findings", "since", "HEAD~1")["summary"])
    assert empty == {**revived, "revalidated": 0}


def test_findings_summary_counts_each_updated_task_once_per_field(repo: Path, capsys: pytest.CaptureFixture[str]):
    study = task("draft", "research", status="done", conclusion="Unchanged.", evidence={"findings": ["results.md"]})
    sample = dict(study, id="sample", basis="Nine posts.", limits="One channel.")
    epic(repo, "pilot", study, sample)
    commit_tracker(repo)
    label = {"origin": "real", "review": "unreviewed", "split": "development"}
    epic(
        repo,
        "pilot",
        dict(study, basis="Nine posts.", limits="One channel.", maturity=label),
        dict(sample, maturity=label),
    )
    summary = json_record(json_view(repo, capsys, "findings", "since", "HEAD")["summary"])
    assert summary["updated"] == 2
    fields = json_record(summary["fields"])
    assert fields["conclusion"] == 0 and fields["maturity"] == 2 and fields["basis"] == fields["limits"] == 1


def test_findings_validates_arguments_and_records_before_output(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "pilot", task("trial", "research"))
    commit_tracker(repo)
    for args in (("diff", "trial"), ("since",), ("missing",), ("since", "HEAD", "not-a-ref"), ("pilot", "extra")):
        assert run(repo, "findings", *args) == 1
        result = capsys.readouterr()
        assert result.err and not result.out
    epic(repo, "other", task("bad", "research", basis="Unsupported."))
    assert run(repo, "findings", "pilot") == 1
    result = capsys.readouterr()
    assert "conclusion, basis and limits" in result.err and not result.out


def json_view(
    repo: Path, capsys: pytest.CaptureFixture[str], command: str, *args: str, github: bool = False
) -> dict[str, object]:
    assert run(repo, command, *args, github=github, as_json=True) == 0
    captured = capsys.readouterr()
    assert not captured.err
    data = cast(dict[str, object], json.loads(captured.out))
    assert data["schema_version"] == 1
    assert data["command"] == ("dependencies" if command == "deps" else command)
    return data


def json_rows(value: object) -> list[dict[str, object]]:
    assert isinstance(value, list)
    return cast(list[dict[str, object]], value)


def json_record(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return cast(dict[str, object], value)


def test_json_brief_and_dependency_graph(repo: Path, capsys: pytest.CaptureFixture[str]):
    review = task(
        "review",
        "research",
        status="in_progress",
        progress="Résumé — девять",
        next_step="Read them.",
        evidence={"findings": ["results.md"]},
        external_dependencies=[REVIEW],
    )
    epic(
        repo,
        "pilot",
        review,
        task("first", "tooling", depends=("review",)),
        task("second", "research", depends=("review",)),
        task("report", "evaluation", depends=("first", "second")),
        focus=True,
    )
    epic(repo, "parallel", task("store", "implementation"))
    epic(repo, "future", task("worker", "implementation"), state="planned")
    epic(
        repo,
        "paused",
        task("sample", "research", external_dependencies=[DATA]),
        state="paused",
        pause_reason="Missing captures.",
    )
    brief = json_view(repo, capsys, "brief")
    assert brief["github"] is None
    assert json_record(brief["focus"])["id"] == "pilot"
    assert brief["focus_blockers"] == ["review"]
    blocker = json_rows(brief["blockers"])[0]
    assert blocker["downstream"] == 3 and blocker["unlocks"] == ["first", "second"]
    assert json_rows(brief["in_progress"])[0]["progress"] == "Résumé — девять"
    assert [row["id"] for row in json_rows(brief["ready"])] == ["store"]
    assert json_rows(brief["paused"])[0]["pause_reason"] == "Missing captures."
    assert [item["kind"] for item in json_rows(brief["external_dependencies"])] == ["review"]
    overview = json_view(repo, capsys, "deps")
    assert overview == json_view(repo, capsys, "dependencies")
    assert [item["action"] for item in json_rows(overview["external"])] == [REVIEW["action"], DATA["action"]]
    assert json_view(repo, capsys, "deps", "external")["internal"] == []
    assert json_view(repo, capsys, "deps", "internal")["external"] == []
    assert json_rows(overview["internal"])[-1]["blocked_by"] == ["first", "second"]
    tree = json_view(repo, capsys, "deps", "report")
    rows = json_rows(tree["tasks"])
    assert tree["root"] == "report" and len(rows) == 4
    graph = {row["id"]: row for row in rows}
    assert graph["first"]["depends_on"] == graph["second"]["depends_on"] == ["review"]
    assert graph["review"]["external_dependencies"] == [REVIEW]


def test_json_findings_and_changes_never_promote_stale_results(repo: Path, capsys: pytest.CaptureFixture[str]):
    a = task(
        "cases",
        "research",
        status="done",
        conclusion="Ten mentions.",
        basis="Hand labels.",
        limits="Synthetic.",
        evidence={"findings": ["results.md"], "data": [SPEC]},
    )
    b = task(
        "trial",
        "evaluation",
        status="done",
        depends=("cases",),
        conclusion="No gain.",
        evidence={"report": ["results.md"], "data": [SPEC, "retrieve.py"]},
    )
    epic(repo, "pilot", a, b, task("next", "research", depends=("trial",)), focus=True)
    commit_tracker(repo)
    listed = json_view(repo, capsys, "findings")
    assert len(json_rows(listed["findings"])) == 2
    assert json_view(repo, capsys, "findings", "pilot")["findings"] == listed["findings"]
    finding = json_rows(json_view(repo, capsys, "findings", "cases")["findings"])[0]
    assert (
        finding["basis"] == "Hand labels." and finding["limits"] == "Synthetic." and finding["source"] == "results.md"
    )
    diff = json_view(repo, capsys, "findings", "diff", "cases", "trial")
    assert diff["data_links"] == {
        "shared": [SPEC],
        "left_only": [],
        "right_only": ["retrieve.py"],
        "both_cite_data": True,
    }
    assert diff["direct_dependency"] == {"task": "trial", "depends_on": "cases"}
    assert json_record(diff["right"])["conclusion"] == "No gain."
    assert json_view(repo, capsys, "changes", "HEAD")["tasks"] == []
    epic(repo, "pilot", a, dict(b, status="planned"), task("next", "research", depends=("trial",)), focus=True)
    preview = json_view(repo, capsys, "changes", "HEAD")
    assert json_record(preview["checkout"])["dirty"] is True
    assert json_record(preview["checkout"])["commit"] == preview["base"]
    updated = {row["id"]: row for row in json_rows(preview["tasks"])}
    assert json_record(updated["next"]["after"])["blocked_by"] == ["trial"]
    assert updated["trial"]["kind"] == "newly_ready"
    after = json_record(updated["trial"]["after"])
    assert after["awaiting_revalidation"] is True and after["conclusion"] is None
    assert json_record(updated["trial"]["before"])["conclusion"] == "No gain."
    unavailable = json_view(repo, capsys, "findings", "trial")
    assert unavailable["findings"] == [] and unavailable["unavailable"] == "awaiting_revalidation"
    assert "No gain." not in json.dumps(json_view(repo, capsys, "brief"))
    since = json_view(repo, capsys, "findings", "since", "HEAD")
    change = json_rows(since["changes"])[0]
    assert change["kind"] == "withdrawn" and change["after"] is None and change["awaiting_revalidation"] is True
    assert since["checkout"] == preview["checkout"]
    commit_tracker(repo)
    fixed = json_view(repo, capsys, "findings", "since", "HEAD~1", "HEAD")
    assert fixed["checkout"] is None and fixed["end"] != fixed["base"] and fixed["changes"] == since["changes"]


def test_json_error_has_no_partial_output(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "pilot", task("sample", "research"))
    for args in [("changes", "no-such-ref"), ("findings", "diff", "sample", "other"), ("deps", "unknown")]:
        assert run(repo, *args, as_json=True) == 1
        output = capsys.readouterr()
        assert output.err and not output.out
    epic(repo, "broken", task("bad", "research", depends=("missing",)))
    for command in ["brief", "findings", "dependencies", "changes"]:
        assert run(repo, command, as_json=True) == 1
        output = capsys.readouterr()
        assert "unknown task missing" in output.err and not output.out


def test_question_compares_findings_without_inferring_support(repo: Path, capsys: pytest.CaptureFixture[str]):
    evidence = {"findings": ["results.md"]}
    sample = task(
        "sample",
        "research",
        status="done",
        evidence=evidence,
        conclusion="All statements survived.",
        basis="Nine drafts.",
        limits="No human approvals.",
    )
    trial = task("trial", "research", status="done", evidence=evidence, conclusion="Two dates changed.")
    epic(repo, "archive", sample, trial, questions=({"id": "storage", "prompt": "Can we reload?"},))
    question: dict[str, object] = {
        "id": "accuracy",
        "prompt": "Is the reading correct?",
        "hypothesis": "All original dates survive.",
        "unknowns": ["How many speakers changed?"],
        "tasks": {"sample": "context", "trial": "challenges", "check": "supports", "repeat": "experiment"},
    }
    epic(
        repo,
        "pilot",
        task("check", "research", status="done", evidence=evidence, conclusion="One date matched."),
        task("repeat", "research", status="done", evidence=evidence, conclusion="Inconclusive."),
        focus=True,
        questions=(question,),
    )
    assert run(repo, "question") == 0
    out = capsys.readouterr().out
    assert out.index("accuracy") < out.index("storage")
    assert "Nine drafts." in out and "No human approvals." in out and "results.md" in out
    assert "Challenges  trial" in out and "Supports  check" in out and "Context  repeat" in out
    assert "How many speakers changed?" in out and "No current findings linked." in out
    assert "'grant evidence'" in out
    assert run(repo, "questions", "pilot") == 0
    out = capsys.readouterr().out
    assert "storage" not in out and "'grant evidence pilot'" in out
    assert run(repo, "question", "accuracy") == 0
    assert "'grant evidence accuracy'" in capsys.readouterr().out
    data = json_view(repo, capsys, "question", "accuracy")
    [result] = json_rows(data["questions"])
    assert result["hypothesis"] == question["hypothesis"] and result["unknowns"] == question["unknowns"]
    findings = json_rows(result["findings"])
    assert {row["id"]: row["relation"] for row in findings} == {
        "sample": "context",
        "trial": "challenges",
        "check": "supports",
        "repeat": "context",
    }
    assert findings[0]["epic"] == "archive" and findings[0]["limits"] == "No human approvals."
    assert result["experiments"] == [] and data["tasks"] == []


def test_question_traces_shared_review_and_hides_reopened_results(repo: Path, capsys: pytest.CaptureFixture[str]):
    review = task(
        "review",
        "research",
        status="in_progress",
        progress="Draft only.",
        next_step="Check dates.",
        evidence={"findings": ["results.md"]},
        external_dependencies=[{"kind": "review", "description": "Unapproved.", "action": "Verify source."}],
    )
    epic(repo, "corpus", review, task("labels", "research", depends=("review",)))
    epic(repo, "later", task("wait", "research"), state="paused", pause_reason="Need a baseline.")
    epic(
        repo,
        "pilot",
        task("measure", "evaluation", depends=("labels", "review", "wait"), conclusion="Old accuracy."),
        task("recheck", "research", status="in_progress", conclusion="Old finding."),
        task("notes", "research", status="done", evidence={"findings": ["results.md"]}),
        questions=(
            {
                "id": "dates",
                "prompt": "Did dates survive?",
                "hypothesis": "Every date survived.",
                "tasks": {"measure": "experiment", "recheck": "supports", "notes": "experiment"},
            },
        ),
    )
    assert run(repo, "question", "dates") == 0
    out = capsys.readouterr().out
    assert "Old" not in out and "Supports" not in out and out.count("awaiting revalidation") == 2
    assert "No conclusion recorded." in out and "measure [blocked]" in out
    assert "wait [paused]" in out and "Need a baseline." in out
    assert out.count("Verify source.") == 1 and "Draft only." in out and "Check dates." in out
    data = json_view(repo, capsys, "question")
    assert "Old" not in json.dumps(data)
    [result] = json_rows(data["questions"])
    assert result["findings"] == [] and result["experiments"] == ["measure"]
    assert result["unavailable"] == ["recheck", "notes"]
    tasks = json_rows(data["tasks"])
    assert len(tasks) == 6
    by_id = {row["id"]: row for row in tasks}
    assert by_id["measure"]["blocked_by"] == ["labels", "review", "wait"]
    assert by_id["recheck"]["awaiting_revalidation"] and by_id["wait"]["state"] == "paused"
    assert json_rows(by_id["review"]["external_dependencies"])[0]["action"] == "Verify source."


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"id": "pilot"}, "duplicate id"),
        ({"id": "study"}, "duplicate id"),
        ({"tasks": {"missing": "context"}}, "unknown task missing"),
        ({"tasks": {"study": "supports"}}, "requires a hypothesis"),
        ({"tasks": {"study": "proves"}}, "tasks.study"),
        ({"prompt": " "}, "prompt"),
    ],
)
def test_question_rejects_bad_records(
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    fields: dict[str, object],
    message: str,
):
    epic(repo, "pilot", task("study", "research"), questions=({"id": "dates", "prompt": "When?", **fields},))
    for command in ("check", "question"):
        assert run(repo, command, as_json=True) == 1
        captured = capsys.readouterr()
        assert not captured.out and "pilot.yaml" in captured.err and message in captured.err


def test_question_distinguishes_empty_from_unknown_and_tracks_edits(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "pilot")
    assert json_view(repo, capsys, "question", "pilot")["questions"] == []
    assert run(repo, "question", "missing", as_json=True) == 1
    captured = capsys.readouterr()
    assert not captured.out and "unknown epic or question" in captured.err
    commit_tracker(repo)
    epic(repo, "pilot", questions=({"id": "dates", "prompt": "When?"},))
    [change] = json_rows(json_view(repo, capsys, "changes", "HEAD")["epics"])
    assert json_record(change["before"])["questions"] == []
    assert json_rows(json_record(change["after"])["questions"])[0]["id"] == "dates"


def test_evidence_separates_origin_review_and_split(repo: Path, capsys: pytest.CaptureFixture[str]):
    def study(key: str, origin: str, review: str, split: str) -> dict[str, object]:
        return task(
            key,
            "evaluation",
            status="done",
            conclusion="No gain.",
            basis="Nine posts.",
            limits="One story.",
            maturity={"origin": origin, "review": review, "split": split},
            evidence={"report": ["results.md"]},
        )

    epic(
        repo,
        "storage",
        study("drafts", "real", "unreviewed", "development"),
        study("fixture", "synthetic", "hand_labeled", "development"),
        study("withheld", "real", "unreviewed", "held_out"),
        study("combined", "real", "human_reviewed", "mixed"),
        study("mixed", "mixed", "human_reviewed", "held_out"),
        study("partial", "real", "mixed", "held_out"),
    )
    epic(
        repo,
        "pilot",
        study("labels", "real", "human_reviewed", "development"),
        study("test", "real", "human_reviewed", "held_out"),
        task(
            "legacy",
            "research",
            status="done",
            conclusion="Human-reviewed held-out data.",
            evidence={"findings": ["results.md"]},
        ),
        task("future", "research"),
        questions=(
            {"id": "story", "prompt": "Do drafts survive?", "tasks": {"drafts": "context", "fixture": "context"}},
            {
                "id": "accuracy",
                "prompt": "Are they right?",
                "tasks": {"drafts": "context", "test": "experiment", "future": "experiment"},
            },
        ),
        focus=True,
    )
    all_results = json_view(repo, capsys, "evidence")
    assert all_results["total"] == 9 and all_results["unclassified"] == 1
    assert all_results["real_human_reviewed"] == 3 and all_results["real_human_reviewed_held_out"] == 1
    pilot = json_view(repo, capsys, "evidence", "pilot")
    assert pilot["total"] == 5 and pilot["real_human_reviewed"] == 2
    assert {row["id"] for row in json_rows(pilot["findings"])} == {"drafts", "fixture", "test", "labels", "legacy"}
    story = json_view(repo, capsys, "evidence", "story")
    assert story["total"] == 2 and story["real_human_reviewed"] == 0
    assert json_view(repo, capsys, "evidence", "future")["total"] == 0
    assert json_rows(json_view(repo, capsys, "evidence", "legacy")["findings"])[0]["maturity"] is None
    diff = json_view(repo, capsys, "findings", "diff", "drafts", "fixture")
    assert json_record(diff["left"]) == json_rows(story["findings"])[0]
    assert json_record(json_record(diff["right"])["maturity"])["review"] == "hand_labeled"
    question = json_rows(json_view(repo, capsys, "question", "story")["questions"])[0]
    assert json_rows(question["findings"])[0]["maturity"] == json_record(diff["left"])["maturity"]
    for args in (("evidence", "story"), ("question", "story"), ("findings", "diff", "drafts", "fixture")):
        assert run(repo, *args) == 0
        out = capsys.readouterr().out
        assert "real / unreviewed / development" in out and "synthetic / hand-labeled / development" in out
    assert run(repo, "evidence", "unknown", as_json=True) == 1
    captured = capsys.readouterr()
    assert "unknown epic" in captured.err and not captured.out


def test_maturity_changes_independently_and_reopens_with_result(repo: Path, capsys: pytest.CaptureFixture[str]):
    study = task(
        "draft",
        "research",
        status="done",
        conclusion="All survived.",
        basis="Nine drafts.",
        limits="One batch.",
        evidence={"findings": ["results.md"]},
    )
    epic(repo, "pilot", study)
    commit_tracker(repo)
    epic(repo, "pilot", dict(study, maturity={"origin": "real"}), focus=True)
    assert run(repo, "findings", "since", "HEAD") == 0
    out = capsys.readouterr().out
    assert "- Maturity  Unclassified" in out and "+ Maturity  real / review unspecified / split unspecified" in out
    assert "Conclusions changed  0" in out and "Maturity  1" in out
    diff = json_view(repo, capsys, "findings", "since", "HEAD")
    summary = json_record(diff["summary"])
    assert summary["updated"] == 1
    assert json_record(summary["fields"])["conclusion"] == 0 and json_record(summary["fields"])["maturity"] == 1
    [change] = json_rows(diff["changes"])
    assert change["kind"] == "updated" and json_record(change["before"])["maturity"] is None
    assert json_record(change["after"])["maturity"] == {
        "origin": "real",
        "split": "unspecified",
        "review": "unspecified",
    }
    commit_tracker(repo)
    labeled = dict(study, maturity={"origin": "real", "review": "human_reviewed", "split": "held_out"})
    epic(repo, "pilot", labeled, focus=True)
    assert run(repo, "changes", "HEAD") == 0
    assert "real / human-reviewed / held-out" in capsys.readouterr().out
    assert json_rows(json_view(repo, capsys, "brief")["findings"])[0]["maturity"] == labeled["maturity"]
    commit_tracker(repo)
    epic(repo, "pilot", dict(labeled, status="in_progress"), focus=True)
    assert json_view(repo, capsys, "evidence")["findings"] == []
    assert json_rows(json_view(repo, capsys, "brief")["in_progress"])[0]["maturity"] is None
    [change] = json_rows(json_view(repo, capsys, "changes", "HEAD")["tasks"])
    assert json_record(change["before"])["maturity"] == labeled["maturity"]
    assert json_record(change["after"])["maturity"] is None
    assert run(repo, "show", "draft") == 0
    assert "human-reviewed" not in capsys.readouterr().out


@pytest.mark.parametrize(
    "maturity",
    [
        {},
        {"origin": "production"},
        {"origin": "real", "review": "approved"},
        {"origin": "synthetic", "split": "test"},
        {"origin": "real", "confidence": 1},
    ],
)
def test_reject_invalid_maturity(repo: Path, capsys: pytest.CaptureFixture[str], maturity: dict[str, object]):
    epic(
        repo, "pilot", task("bad", "research", maturity=maturity, conclusion="Done.", basis="Drafts.", limits="Small.")
    )
    assert run(repo, "evidence", as_json=True) == 1
    captured = capsys.readouterr()
    assert not captured.out and "bad: maturity" in captured.err


def test_maturity_requires_a_documented_result(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "pilot", task("bad", "research", maturity={"origin": "real", "split": "held_out"}))
    assert run(repo, "check") == 1
    assert "bad: maturity: provide conclusion, basis and limits" in capsys.readouterr().err


def test_health_compares_handoffs_by_task_and_prioritizes_focus(repo: Path, capsys: pytest.CaptureFixture[str]):
    review = task(
        "review",
        "research",
        status="in_progress",
        progress="Nine drafts.",
        next_step="Read them.",
        evidence={"findings": ["results.md"]},
    )
    epic(repo, "archive", task("unrelated", "research", status="in_progress"))
    epic(repo, "corpus", review, task("labels", "research", depends=("review",)))
    epic(repo, "pilot", task("score", "evaluation", depends=("labels",)), focus=True)
    commit_tracker(repo)
    wait = {"kind": "review", "description": "Nine unapproved.", "action": "Check the dates."}
    waiting = dict(review, external_dependencies=[wait])
    epic(repo, "corpus", task("labels", "research", depends=("review",)), waiting, task("other", "tooling"))
    result = json_view(repo, capsys, "health", "HEAD")
    assert result["comparison_skipped"] is None and result["base"] == json_record(result["checkout"])["commit"]
    assert json_record(result["checkout"])["dirty"] is True
    first, second = json_rows(result["notices"])
    assert first["kind"] == "unchanged_progress" and first["task"] == "review" and first["affects_focus"]
    assert second["kind"] == "missing_progress" and not second["affects_focus"]
    assert run(repo, "health", "HEAD") == 0
    out = capsys.readouterr().out
    assert "[focus pilot] corpus / review" in out and "Nine unapproved." in out and "Check the dates." in out
    commit_tracker(repo)
    # A recorded wait can remain open even as the reviewer reports progress.
    epic(repo, "corpus", dict(waiting, progress="Eight drafts."), task("labels", "research", depends=("review",)))
    first, second = json_rows(json_view(repo, capsys, "health", "HEAD")["notices"])
    assert first["kind"] == "unchanged_external" and "Check the dates." in str(first["action"])
    epic(repo, "corpus", dict(review, next_step="Verify sources."), task("labels", "research", depends=("review",)))
    [remaining] = json_rows(json_view(repo, capsys, "health", "HEAD")["notices"])
    assert remaining["task"] == "unrelated"


def test_health_reports_inactive_prerequisites_and_evidence_gaps_once(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "archive", task("capture", "research"), state="paused")
    epic(repo, "later", task("draft", "research"), state="planned")
    evidence = {"findings": ["results.md"]}
    epic(
        repo,
        "past",
        task("study", "research", conclusion="Dates varied.", status="done", evidence=evidence),
        task("other", "research", status="done", evidence=evidence),
        state="completed",
    )
    epic(repo, "bridge", task("join", "research", depends=("draft", "capture", "study")))
    epic(
        repo,
        "pilot",
        task("score", "evaluation", depends=("join",)),
        task("report", "research", status="done", evidence=evidence),
        task("repeat", "evaluation", conclusion="Obsolete estimate."),
        questions=(
            {"id": "dates", "prompt": "When?", "tasks": {"study": "context"}},
            {"id": "source", "prompt": "Who?", "tasks": {"study": "context", "score": "experiment"}},
        ),
        focus=True,
    )
    result = json_view(repo, capsys, "health")
    assert result["base"] is None and result["comparison_skipped"]
    items = json_rows(result["notices"])
    assert len(items) == 5 and all(n["affects_focus"] for n in items)
    assert {n["prerequisite"] for n in items if n["kind"] == "inactive_prerequisite"} == {"draft", "capture"}
    assert {(n["task"], n["kind"]) for n in items if not n["prerequisite"]} == {
        ("report", "missing_conclusion"),
        ("study", "missing_basis"),
        ("repeat", "awaiting_revalidation"),
    }
    assert "Obsolete" not in json.dumps(result)


def test_health_keeps_advisories_separate_from_validation(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "empty")
    epic(repo, "finished", task("plan", "design", status="done", evidence={"spec": [SPEC]}))
    epic(repo, "paused", task("suspended", "research", status="in_progress"), state="paused")
    assert run(repo, "check") == 0
    _ = capsys.readouterr()
    assert run(repo, "health") == 0
    out = capsys.readouterr().out
    assert "History comparison skipped" in out and "Advisories  3" in out and "suspended" not in out
    assert "No tasks are tracked" in out and "All tracked tasks are done" in out
    assert "no primary focus" in out
    assert run(repo, "health", "bad-ref", as_json=True) == 1
    error = capsys.readouterr()
    assert not error.out and "single local Git commit" in error.err
    epic(repo, "broken", task("read", "research", depends=("missing",)))
    assert run(repo, "health", as_json=True) == 1
    error = capsys.readouterr()
    assert not error.out and "unknown task missing" in error.err


def test_health_default_window_and_resumption(repo: Path, capsys: pytest.CaptureFixture[str]):
    wait = {"kind": "data", "description": "Missing sample.", "action": "Obtain sample."}
    waiting = task("sample", "research", external_dependencies=[wait])
    epic(repo, "pilot", waiting, focus=True)
    epic(repo, "archive", task("paused", "research", external_dependencies=[wait]), state="paused")
    commit_tracker(repo)
    for i in range(10):
        epic(repo, "pilot", waiting, task(f"new-{i}", "research"), focus=True)
        commit_tracker(repo)
    epic(repo, "archive", task("paused", "research", external_dependencies=[wait]))
    result = json_view(repo, capsys, "health")
    assert result["revision"] == "HEAD~10" and result["base"] and result["comparison_skipped"] is None
    [notice] = json_rows(result["notices"])
    assert notice["kind"] == "unchanged_external" and notice["task"] == "sample"
    epic(repo, "pilot", task("sample", "research"), focus=True)
    assert run(repo, "health") == 0
    assert "No advisories" in capsys.readouterr().out
    assert json_view(repo, capsys, "health")["notices"] == []


def decision(**fields: object) -> dict[str, object]:
    return {
        "id": "auto-score",
        "status": "deferred",
        "choice": "Enable automatic scoring.",
        "rationale": "Reviewers need independent matches.",
        "alternatives": ["Continue manual scoring."],
        "revisit": "Check the target against held-out stories.",
        "source": SPEC,
        **fields,
    }


def test_decisions_connect_questions_to_evidence_without_changing_readiness(
    repo: Path, capsys: pytest.CaptureFixture[str]
):
    study = task(
        "study",
        "evaluation",
        status="done",
        conclusion="Missed late openings.",
        basis="One fixture.",
        limits="No live data.",
        maturity={"origin": "synthetic"},
        evidence={"report": ["results.md"]},
    )
    epic(
        repo,
        "archive",
        study,
        questions=({"id": "dates", "prompt": "Which date?"},),
        decisions=(decision(id="freeze", status="accepted", tasks={"study": "related"}),),
    )
    scoring = decision(questions=["dates"], tasks={"study": "evidence", "repeat": "review_after", "manual": "related"})
    epic(repo, "pilot", task("manual", "research"), task("repeat", "evaluation"), focus=True, decisions=(scoring,))
    assert run(repo, "decisions") == 0
    out = capsys.readouterr().out
    assert out.index("auto-score [deferred]") < out.index("freeze [accepted]")
    assert "Reviewers need independent matches." in out and "Continue manual scoring." in out
    assert "Check the target" in out and SPEC in out and "Missed late openings." in out
    assert "synthetic" in out and "results.md" in out and "Review due" not in out
    for scope in ("dates", "pilot", "auto-score", "manual"):
        data = json_view(repo, capsys, "decisions", scope)
        [row] = json_rows(data["decisions"])
        assert row["id"] == "auto-score" and row["review_reasons"] == {}
        tasks = {t["id"]: t for t in json_rows(data["tasks"])}
        assert tasks["manual"]["state"] == "ready" and tasks["repeat"]["state"] == "ready"
        assert tasks["study"]["limits"] == "No live data."
    both = json_view(repo, capsys, "decisions", "study")
    assert len(json_rows(both["decisions"])) == 2 and len(json_rows(both["tasks"])) == 3
    assert json_rows(json_view(repo, capsys, "question", "dates")["questions"])[0]["decisions"] == ["auto-score"]
    assert run(repo, "show", "study") == 0
    assert "grant decisions study" in capsys.readouterr().out


def test_decision_review_keeps_the_choice_and_suppresses_stale_evidence(repo: Path, capsys: pytest.CaptureFixture[str]):
    original = decision(tasks={"old": "evidence", "unreported": "evidence", "repeat": "review_after"})
    epic(
        repo,
        "archive",
        task(
            "old",
            "evaluation",
            status="in_progress",
            conclusion="Stale claim.",
            basis="Stale sample.",
            limits="Stale caveat.",
            maturity={"origin": "synthetic"},
            evidence={"report": ["results.md"]},
        ),
        task("unreported", "research", status="done", evidence={"findings": ["results.md"]}),
        task("repeat", "evaluation", status="done", conclusion="Target missed.", evidence={"report": ["results.md"]}),
        state="paused",
    )
    epic(repo, "pilot", task("review", "research"), focus=True, decisions=(original,))
    data = json_view(repo, capsys, "decisions")
    assert "Stale" not in json.dumps(data)
    [row] = json_rows(data["decisions"])
    assert row["status"] == "deferred" and row["review_reasons"] == {
        "old": "awaiting_revalidation",
        "unreported": "no_conclusion",
        "repeat": "review_after_done",
    }
    assert run(repo, "decision", "auto-score") == 0
    out = capsys.readouterr().out
    assert "Stale" not in out and "awaiting revalidation" in out and "Checkpoint reached." in out
    notices = json_rows(json_view(repo, capsys, "health")["notices"])
    assert {n["task"] for n in notices} == {"old", "unreported", "repeat"}
    assert all(n["decision"] == "auto-score" and n["kind"] == "decision_review" and n["affects_focus"] for n in notices)
    epic(
        repo,
        "pilot",
        task("review", "research"),
        focus=True,
        decisions=(decision(status="rejected", tasks={"repeat": "evidence"}),),
    )
    assert json_view(repo, capsys, "health")["notices"] == []


def test_decision_history_tracks_choices_by_id(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "pilot")
    commit_tracker(repo)
    assert json_view(repo, capsys, "decisions", "pilot")["decisions"] == []
    assert run(repo, "decisions", "unknown", as_json=True) == 1
    error = capsys.readouterr()
    assert not error.out and "unknown decision" in error.err
    start = decision(status="proposed")
    other = decision(id="manual")
    epic(repo, "pilot", decisions=(start, other))
    data = json_view(repo, capsys, "changes", "HEAD")
    assert data["epics"] == [] and all(d["before"] is None for d in json_rows(data["decisions"]))
    commit_tracker(repo)
    epic(repo, "pilot", decisions=(other, start))
    assert json_view(repo, capsys, "changes", "HEAD")["decisions"] == []
    epic(repo, "pilot", decisions=(decision(status="accepted", rationale="New evidence."),))
    first, removed = json_rows(json_view(repo, capsys, "changes", "HEAD")["decisions"])
    assert json_record(first["before"])["status"] == "proposed"
    assert json_record(first["after"])["rationale"] == "New evidence." and removed["after"] is None
    assert run(repo, "changes", "HEAD") == 0
    out = capsys.readouterr().out
    assert "proposed → accepted" in out and "manual  removed" in out
    epic(repo, "pilot", decisions=(dict(start, revisit="When new cases arrive."), other))
    assert run(repo, "changes", "HEAD") == 0
    assert "changed revisit" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"id": "study"}, "duplicate id"),
        ({"id": "dates"}, "duplicate id"),
        ({"status": "done"}, "status"),
        ({"rationale": " "}, "rationale"),
        ({"revisit": ""}, "revisit"),
        ({"questions": ["study"]}, "unknown question study"),
        ({"questions": ["dates", "dates"]}, "repeated question"),
        ({"tasks": {"dates": "evidence"}}, "unknown task dates"),
        ({"tasks": {"study": "accept"}}, "tasks.study"),
        ({"source": "retrieve.py"}, "Markdown document"),
        ({"source": "docs/specs/forecast.md#absent"}, "absent"),
    ],
)
def test_decision_validation_precedes_filtering(
    repo: Path,
    capsys: pytest.CaptureFixture[str],
    fields: dict[str, object],
    message: str,
):
    epic(
        repo,
        "other",
        task("study", "research"),
        questions=({"id": "dates", "prompt": "When?"},),
        decisions=(decision(**fields),),
    )
    epic(repo, "pilot")
    assert run(repo, "decisions", "pilot", as_json=True) == 1
    error = capsys.readouterr()
    assert not error.out and "other.yaml" in error.err and message in error.err


def test_custom_layout_and_history(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "pilot", task("test-run", "tooling"))
    commit_tracker(repo)
    write(repo, "grant.toml", 'records = "work"\nroadmap = "index.md"\nspecs = "design"\n')
    write(repo, "index.md", "# Work\n[Pilot](work/pilot.yaml)\n")
    write(repo, "design/contract.md", "# Contract\n")
    (repo / "docs/project").rename(repo / "work")
    path = repo / "work/pilot.yaml"
    path.write_text(path.read_text().replace(ROADMAP, "index.md#work"))
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    assert run(repo, "check") == 0
    assert "1 specs have no tracked tasks" in capsys.readouterr().err
    assert run(repo, "changes", "HEAD") == 0
    commit_tracker(repo)
    assert run(repo, "changes", "HEAD") == 0
    assert "No tracker changes." in capsys.readouterr().out
    assert run(repo, "summary") == 0
    assert "Work" in capsys.readouterr().out


@pytest.mark.parametrize("config", ['records = "../external"', "unknown = true", 'specs = "/tmp"', "roadmap ="])
def test_invalid_config(repo: Path, capsys: pytest.CaptureFixture[str], config: str):
    write(repo, "grant.toml", config)
    assert run(repo, "brief", as_json=True) == 1
    result = capsys.readouterr()
    assert not result.out and "grant.toml" in result.err


def test_explicit_checkout_from_outside(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    epic(repo, "pilot", task("review", "research"), focus=True)
    monkeypatch.chdir(repo.parent)
    monkeypatch.setattr(sys, "argv", ["grant", "-C", str(repo / "docs"), "brief", "--json"])
    assert project.main() == 0
    assert json.loads(capsys.readouterr().out)["focus"]["id"] == "pilot"
    monkeypatch.setattr(sys, "argv", ["grant", "help"])
    assert project.main() == 0
    assert "grant" in capsys.readouterr().out


def issue(repo: Path, **fields: object) -> Path:
    record = {
        "id": "hyphenated-queries",
        "title": "Search treats hyphenated terms as a single word",
        "kind": "design",
        "status": "open",
        "affects": ["search"],
        "observation": "The query sign-in misses a page titled Sign in.",
        "impact": "A spelling change can hide the right guide.",
        "evidence": ["results.md#findings"],
        **fields,
    }
    path = "docs/project/issues/hyphenated-queries.yaml"
    write(repo, path, yaml.safe_dump(record, sort_keys=False))
    subprocess.run(["git", "add", path], cwd=repo, check=True)
    return repo / path


def test_issue_roles_separate_discovery_from_warnings(repo: Path, capsys: pytest.CaptureFixture[str]):
    result = task(
        "index-pages",
        "research",
        status="done",
        evidence={"findings": ["results.md"]},
        conclusion="All exact titles matched.",
    )
    epic(
        repo,
        "search",
        result,
        dict(result, id="review-queries", conclusion="Found a missed title."),
        dict(result, id="expand-terms", conclusion="Both spellings match."),
        state="completed",
    )
    epic(
        repo,
        "help",
        task("publish", "tooling", depends=("index-pages",)),
        focus=True,
        questions=(
            {"id": "coverage", "prompt": "Can users find a guide?", "tasks": {"index-pages": "context"}},
            {
                "id": "alternatives",
                "prompt": "What helped?",
                "tasks": {"review-queries": "context", "expand-terms": "context"},
            },
        ),
    )
    roles = {"index-pages": "limits", "review-queries": "observed_in", "expand-terms": "mitigated_by"}
    issue(repo, status="mitigated", mitigation="Index both spellings.", tasks=roles)
    detail = json_record(json_view(repo, capsys, "issue", "hyphenated-queries")["issue"])
    assert detail["tasks"] == roles and detail["mitigation"] == "Index both spellings."
    for scope in ("search", "help", "coverage", *roles):
        assert json_view(repo, capsys, "issues", scope)["issues"] == [detail]
    brief = json_view(repo, capsys, "brief")
    assert brief["issues"] == [detail] and brief["focus_blockers"] == []
    assert [t["id"] for t in json_rows(brief["ready"])] == ["publish"]
    for key in roles:
        assert run(repo, "show", key) == 0
        assert ("Issue  hyphenated-queries" in capsys.readouterr().out) == (key == "index-pages")
        [finding] = json_rows(json_view(repo, capsys, "findings", key)["findings"])
        assert finding["issues"] == (["hyphenated-queries"] if key == "index-pages" else [])
    for scope in ("coverage", "alternatives"):
        [question] = json_rows(json_view(repo, capsys, "question", scope)["questions"])
        assert question["issues"] == (["hyphenated-queries"] if scope == "coverage" else [])
    for args in (("brief",), ("question", "coverage"), ("findings", "diff", "index-pages", "expand-terms")):
        assert run(repo, *args) == 0
        assert capsys.readouterr().out.count("Issue  hyphenated-queries [mitigated]") == 1
    assert run(repo, "findings", "review-queries") == 0
    out = capsys.readouterr().out
    assert "Documents  hyphenated-queries" in out and "Issue  hyphenated-queries" not in out
    assert run(repo, "issue", "hyphenated-queries") == 0
    out = capsys.readouterr().out
    assert "Mitigated by  expand-terms" in out and "results.md#findings" in out


def test_diagnosis_keeps_the_warning_without_reopening_the_issue(repo: Path, capsys: pytest.CaptureFixture[str]):
    result = task(
        "index-pages", "research", status="done", evidence={"findings": ["results.md"]}, conclusion="Matched."
    )
    epic(repo, "search", result, focus=True)
    roles = {"index-pages": "limits"}
    issue(repo, tasks=roles)
    commit_tracker(repo)

    diagnosis = "The query parser keeps hyphenated words together while the index splits them."
    cause = {"diagnosis": diagnosis, "diagnosis_evidence": ["retrieve.py"]}
    issue(repo, tasks=roles, **cause)
    [record] = json_rows(json_view(repo, capsys, "brief")["issues"])
    assert record["status"] == "open" and record["extent"] is None
    assert record["diagnosis"] == diagnosis and record["diagnosis_evidence"] == ["retrieve.py"]
    assert json_view(repo, capsys, "findings", "since", "HEAD")["issue_notices"] == []
    commit_tracker(repo)

    issue(repo, tasks=roles, extent="Two of six queries.", **cause)
    assert run(repo, "issue", "hyphenated-queries") == 0
    detail = capsys.readouterr().out
    assert "Extent  Two of six queries." in detail and f"Diagnosis  {diagnosis}" in detail
    assert "Diagnosis evidence  retrieve.py" in detail
    [change] = json_rows(json_view(repo, capsys, "changes", "HEAD")["issues"])
    assert json_record(change["before"])["extent"] is None
    assert json_record(change["after"])["extent"] == "Two of six queries."

    issue(
        repo,
        tasks=roles,
        status="resolved",
        resolution="Split terms.",
        verification=["tests/test_retrieve.py"],
        **cause,
    )
    resolved = json_record(json_view(repo, capsys, "issue", "hyphenated-queries")["issue"])
    assert resolved["status"] == "resolved" and resolved["diagnosis"] == diagnosis


@pytest.mark.parametrize(
    "prior",
    [
        {"status": "mitigated", "mitigation": "Search both spellings."},
        {"status": "accepted", "rationale": "Only exact titles are supported."},
        {"status": "resolved", "resolution": "Split terms.", "verification": ["tests/test_retrieve.py"]},
    ],
)
def test_reopening_distinguishes_new_limits_per_finding(
    repo: Path, capsys: pytest.CaptureFixture[str], prior: dict[str, object]
):
    result = task(
        "index-pages", "research", status="done", evidence={"findings": ["results.md"]}, conclusion="Matched."
    )
    epic(repo, "search", result, dict(result, id="review-queries"))
    issue(repo, tasks={"index-pages": "limits", "review-queries": "observed_in"}, **prior)
    commit_tracker(repo)

    issue(repo, tasks={"index-pages": "limits", "review-queries": "limits"})
    data = json_view(repo, capsys, "findings", "since", "HEAD")
    assert data["changes"] == []
    assert {row["task"]: row["kind"] for row in json_rows(data["issue_notices"])} == {
        "index-pages": "reopened",
        "review-queries": "linked",
    }


def test_issue_without_tasks_and_invalid_scopes(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "search", questions=({"id": "coverage", "prompt": "Which spellings match?"},))
    issue(repo, affects=["coverage"], status="accepted", rationale="The index only supports exact titles.")
    [row] = json_rows(json_view(repo, capsys, "issues", "search")["issues"])
    assert row["tasks"] == {} and row["status"] == "accepted"
    assert run(repo, "question", "coverage") == 0
    assert "hyphenated-queries [accepted]" in capsys.readouterr().out
    for command in ("issues", "issue"):
        assert run(repo, command, "missing", as_json=True) == 1
        error = capsys.readouterr()
        assert "unknown" in error.err and not error.out


def test_new_warnings_on_unchanged_findings(repo: Path, capsys: pytest.CaptureFixture[str]):
    result = task(
        "index-pages",
        "research",
        status="done",
        evidence={"findings": ["results.md"]},
        conclusion="Matched five titles.",
    )
    epic(repo, "search", result, dict(result, id="review-queries"), focus=True)
    commit_tracker(repo)
    roles = {"index-pages": "limits", "review-queries": "observed_in"}
    issue(repo, tasks=roles)
    commit_tracker(repo)
    data = json_view(repo, capsys, "findings", "since", "HEAD~1", "HEAD")
    assert data["changes"] == [] and json_record(data["summary"])["updated"] == 0
    [notice] = json_rows(data["issue_notices"])
    assert notice["task"] == "index-pages" and notice["issue"] == "hyphenated-queries" and notice["kind"] == "added"
    assert json_view(repo, capsys, "findings", "since", "HEAD")["issue_notices"] == []
    issue(repo, tasks={"review-queries": "limits"})
    [linked] = json_rows(json_view(repo, capsys, "findings", "since", "HEAD")["issue_notices"])
    assert linked["kind"] == "linked" and linked["task"] == "review-queries"
    issue(repo, tasks=roles, status="resolved", resolution="Split terms.", verification=["tests/test_retrieve.py"])
    assert json_view(repo, capsys, "findings", "since", "HEAD")["issue_notices"] == []
    assert json_view(repo, capsys, "brief")["issues"] == []
    commit_tracker(repo)
    issue(repo, tasks=roles)
    assert run(repo, "findings", "since", "HEAD") == 0
    out = capsys.readouterr().out
    assert "index-pages  /  hyphenated-queries [reopened / open]" in out and "review-queries" not in out
    assert "No changes to recorded findings." in out
    epic(repo, "search", dict(result, conclusion="Revised."), dict(result, id="review-queries"))
    revised = json_view(repo, capsys, "findings", "since", "HEAD")
    assert revised["issue_notices"] == []
    [change] = json_rows(revised["changes"])
    assert json_record(change["after"])["issues"] == ["hyphenated-queries"]


def test_issue_history_follows_layout_and_id(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "search")
    commit_tracker(repo)
    issue(repo)
    [added] = json_rows(json_view(repo, capsys, "changes", "HEAD")["issues"])
    assert added["before"] is None and json_record(added["after"])["status"] == "open"
    commit_tracker(repo)
    write(repo, "grant.toml", 'records = "work/items"\n')
    (repo / "work").mkdir()
    (repo / "docs/project").rename(repo / "work/items")
    path = repo / "work/items/issues/renamed.yml"
    path.with_name("hyphenated-queries.yaml").rename(path)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    assert json_view(repo, capsys, "changes", "HEAD")["issues"] == []
    commit_tracker(repo)
    original = path.read_text()
    path.write_text(
        original.replace("status: open", "status: resolved\nresolution: Split terms.\nverification: [results.md]")
    )
    [resolved] = json_rows(json_view(repo, capsys, "changes", "HEAD")["issues"])
    assert json_record(resolved["before"])["status"] == "open"
    assert json_record(resolved["after"])["verification"] == ["results.md"]
    assert json_view(repo, capsys, "issues")["issues"] == []
    assert json_view(repo, capsys, "issue", "hyphenated-queries")["issue"] == resolved["after"]
    subprocess.run(["git", "add", path], cwd=repo, check=True)
    commit_tracker(repo)
    path.write_text(original)
    assert run(repo, "changes", "HEAD") == 0
    assert "reopened resolved → open" in capsys.readouterr().out
    path.unlink()
    [removed] = json_rows(json_view(repo, capsys, "changes", "HEAD")["issues"])
    assert removed["after"] is None


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"id": "search"}, "duplicate id"),
        ({"status": "done"}, "status"),
        ({"kind": "unknown"}, "kind"),
        ({"impact": " "}, "impact"),
        ({"affects": None}, "affects"),
        ({"affects": ["search", "search"]}, "repeated id"),
        ({"affects": ["review"]}, "unknown epic or question"),
        ({"tasks": {"search": "limits"}}, "unknown task search"),
        ({"tasks": {"review": "related"}}, "tasks.review"),
        ({"evidence": []}, "evidence"),
        ({"evidence": ["results.md#absent"]}, "absent"),
        ({"extent": " "}, "extent"),
        ({"diagnosis": "The parser keeps hyphens."}, "diagnosis_evidence"),
        ({"diagnosis_evidence": ["retrieve.py"]}, "diagnosis"),
        ({"diagnosis": " ", "diagnosis_evidence": ["retrieve.py"]}, "diagnosis"),
        ({"diagnosis": "Token mismatch.", "diagnosis_evidence": []}, "diagnosis_evidence"),
        ({"diagnosis": "Token mismatch.", "diagnosis_evidence": ["results.md#absent"]}, "absent"),
        ({"status": "mitigated"}, "mitigation"),
        ({"status": "accepted"}, "rationale"),
        ({"status": "resolved", "resolution": "Fixed."}, "verification"),
        ({"status": "resolved", "resolution": "Fixed.", "verification": ["missing.py"]}, "missing.py"),
        ({"resolution": "Old fix."}, "only applies to resolved"),
    ],
)
def test_invalid_issue_prevents_partial_results(
    repo: Path, capsys: pytest.CaptureFixture[str], fields: dict[str, object], message: str
):
    epic(repo, "search", task("review", "research"))
    path = issue(repo, **fields)
    assert run(repo, "brief", as_json=True) == 1
    error = capsys.readouterr()
    assert not error.out and path.name in error.err and message in error.err


@pytest.mark.parametrize("extension", ["yaml", "yml"])
def test_nested_issue_prevents_partial_results(repo: Path, capsys: pytest.CaptureFixture[str], extension: str):
    path = issue(repo, affects=[])
    commit_tracker(repo)
    nested = path.parent / "search" / f"queries.{extension}"
    nested.parent.mkdir()
    path.rename(nested)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    for args in (("check",), ("issues",), ("changes", "HEAD")):
        assert run(repo, *args) == 1
        error = capsys.readouterr()
        assert not error.out
        assert f"{nested.relative_to(repo)}: issue must be directly under docs/project/issues/" in error.err


def test_nested_issue_in_historical_layout(repo: Path, capsys: pytest.CaptureFixture[str]):
    write(repo, "grant.toml", 'records = "work/items"\n')
    epic(repo, "search")
    path = issue(repo)
    nested = "work/items/issues/search/open/queries.yml"
    write(repo, nested, path.read_text())
    write(repo, "work/items/search.yaml", (repo / "docs/project/search.yaml").read_text())
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    commit_tracker(repo)
    message = f"{nested}: issue must be directly under work/items/issues/"
    assert run(repo, "check") == 1
    assert message in capsys.readouterr().err
    (repo / "grant.toml").unlink()
    assert run(repo, "changes", "HEAD", as_json=True) == 1
    error = capsys.readouterr()
    assert not error.out
    assert message in error.err


def test_issue_helpers_and_unrelated_yaml_are_ignored(repo: Path, capsys: pytest.CaptureFixture[str]):
    issue(repo, affects=[])
    write(repo, "docs/project/issues/search/README.md", "# Search\n")
    write(repo, "docs/project/issues/examples/template.yaml/README.md", "# Template\n")
    write(repo, "docs/project/examples/invalid.yaml", "not a record")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    commit_tracker(repo)
    assert json_view(repo, capsys, "changes", "HEAD")["issues"] == []


def test_issue_symlink_to_directory_is_rejected(repo: Path, capsys: pytest.CaptureFixture[str]):
    issue(repo, affects=[])
    link = repo / "docs/project/issues/search.yml"
    link.symlink_to("../../specs", target_is_directory=True)
    subprocess.run(["git", "add", str(link)], cwd=repo, check=True)
    assert run(repo, "check") == 1
    assert "search.yml: issue must be a regular file" in capsys.readouterr().err


def test_untracked_issue_and_symlinked_directory(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "search")
    write(repo, "docs/project/issues/local.yml", "id: local")
    assert run(repo, "check") == 1
    assert "local.yml: issue is not tracked" in capsys.readouterr().err
    folder = repo / "docs/project/issues"
    folder.rename(repo / "scratch")
    folder.symlink_to(repo / "scratch", target_is_directory=True)
    assert run(repo, "check") == 1
    assert "issues must not be a symlink" in capsys.readouterr().err


def test_issues_cli(repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch):
    epic(repo, "search")
    epic(repo, "all")
    issue(repo, status="resolved", resolution="Split terms.", verification=["tests/test_retrieve.py"])
    monkeypatch.chdir(repo.parent)
    for args in (("all",), ("all", "search"), ("--all",), ("search", "--all"), ("all", "id:all")):
        monkeypatch.setattr(sys, "argv", ["grant", "-C", str(repo / "docs"), "issues", *args, "--json"])
        assert project.main() == 0
        data = json.loads(capsys.readouterr().out)
        assert data["include_resolved"] and bool(data["issues"]) == ("id:all" not in args)
    for args in (("issue", "hyphenated-queries", "--js"), ("issues", "--al"), ("issues", "search", "all")):
        monkeypatch.setattr(sys, "argv", ["grant", "-C", str(repo), *args])
        with pytest.raises(SystemExit) as exc:
            project.main()
        assert exc.value.code == 2


def test_documented_standalone_issue_without_roadmap(repo: Path, capsys: pytest.CaptureFixture[str]):
    (repo / "docs/research/roadmap.md").unlink()
    write(repo, "docs/search-report.md", "# Examples\n")
    write(repo, "docs/project/issues/hyphenated-queries.yaml", documented_yaml("Standalone issues"))
    subprocess.run(["git", "add", "docs"], cwd=repo, check=True)
    assert run(repo, "check") == 0
    check = capsys.readouterr()
    assert "Epics: 0. Tasks: 0. Issues: 1." in check.out
    assert check.err == "Warning: 2 specs have no tracked tasks.\n"
    assert run(repo, "issues") == 0
    listing = capsys.readouterr().out
    assert "hyphenated-queries" in listing and "Readers can miss" in listing and "  /  " not in listing
    assert run(repo, "issue", "hyphenated-queries") == 0
    detail = capsys.readouterr().out
    assert "Affects" not in detail and "docs/search-report.md#examples" in detail
    [record] = json_rows(json_view(repo, capsys, "issues")["issues"])
    assert record["affects"] == [] and record["tasks"] == {}
    assert run(repo, "brief") == 0
    brief = capsys.readouterr().out
    assert "grant issues all" in brief and "grant show <task>" not in brief
    assert json_view(repo, capsys, "brief")["issues"] == []
    commit_tracker(repo)

    issue(repo, affects=[], status="resolved", resolution="Split terms.", verification=["tests/test_retrieve.py"])
    [change] = json_rows(json_view(repo, capsys, "changes", "HEAD")["issues"])
    assert change["before"] == record and json_record(change["after"])["status"] == "resolved"
    assert run(repo, "changes", "HEAD") == 0
    history = capsys.readouterr().out
    assert "grant issue <id>" in history and "grant show <task>" not in history
    assert json_view(repo, capsys, "issues")["issues"] == []


def test_standalone_issue_only_warns_after_linking(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(repo, "search", task("index-pages", "research"), focus=True)
    issue(repo, affects=[])
    commit_tracker(repo)
    for scope in ("search", "index-pages"):
        assert json_view(repo, capsys, "issues", scope)["issues"] == []
    before = json_view(repo, capsys, "brief")
    assert before["issues"] == []
    issue(repo, affects=[], tasks={"index-pages": "limits"})
    after = json_view(repo, capsys, "brief")
    assert after["ready"] == before["ready"]
    [linked] = json_rows(after["issues"])
    assert linked["id"] == "hyphenated-queries"
    assert json_view(repo, capsys, "issues", "search")["issues"] == [linked]
    [change] = json_rows(json_view(repo, capsys, "changes", "HEAD")["issues"])
    assert json_record(change["before"])["tasks"] == {} and change["after"] == linked


def test_documented_issue(repo: Path, capsys: pytest.CaptureFixture[str]):
    epic(
        repo,
        "search",
        task("index-pages", "tooling"),
        task("review-queries", "research"),
        task("expand-terms", "tooling"),
    )
    write(repo, "docs/search-report.md", "# Examples\n\n# Tokenization\n")
    write(repo, "docs/project/issues/hyphenated-queries.yaml", documented_yaml("Linking issues to work"))
    subprocess.run(["git", "add", "docs"], cwd=repo, check=True)
    assert run(repo, "issues", "review-queries") == 0
    assert "Observed in  review-queries" in capsys.readouterr().out
    assert run(repo, "show", "index-pages") == 0
    assert "Issue  hyphenated-queries [mitigated]" in capsys.readouterr().out
