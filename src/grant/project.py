"""Explore project priorities, work and evidence in a Git checkout."""

import argparse
import json
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator
from graphlib import CycleError, TopologicalSorter
from itertools import chain, groupby
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import cast
from urllib.parse import urlsplit

import yaml
from pydantic import ValidationError

from grant import (
    check_docs,
    docs,
    project_decisions,
    project_findings,
    project_health,
    project_issues,
    project_json,
    project_prs,
    project_questions,
)
from grant.config import Layout, layout
from grant.project_records import LANES, Checkout, Epic, Issue, Snapshot, Task
from grant.yaml_loader import UniqueLoader


def parse_epic(text: str) -> Epic:
    raw = cast(object, yaml.load(text, Loader=UniqueLoader))
    try:
        return Epic.model_validate(raw)
    except ValidationError as exc:
        messages: list[str] = []
        for error in exc.errors(include_url=False):
            loc = error["loc"]
            prefix = ""
            if len(loc) >= 2 and loc[0] in ("tasks", "questions", "decisions") and isinstance(loc[1], int):
                # A record index in the validation path identifies a parsed list item.
                record = cast(dict[str, list[object]], raw)[loc[0]][loc[1]]
                if isinstance(record, dict):
                    key = cast(dict[str, object], record).get("id")
                    if isinstance(key, str):
                        prefix = f"{key}: "
                        loc = loc[2:]
            messages.append(f"{prefix}{'.'.join(map(str, loc)) or 'epic'}: {error['msg']}")
        raise ValueError("; ".join(messages)) from exc


def reference(root: Path, pages: dict[Path, check_docs.Page], tracked: set[Path], link: str) -> Path:
    url = urlsplit(link)
    if not url.path or url.path.startswith("/") or link.partition("#")[0] != url.path or link.endswith("#"):
        raise ValueError(f"expected a repository-relative file: {link}")
    target = check_docs.local_target(root, pages, Path("README.md"), link)
    if target is None or target.as_posix() != url.path or not (root / target).is_file():
        raise ValueError(f"expected a repository-relative file: {link}")
    if target not in tracked:
        raise ValueError(f"file is not tracked by Git: {link}")
    if url.fragment and target not in pages:
        raise ValueError(f"expected a Markdown heading: {link}")
    return target


def linked_from_roadmap(root: Path, pages: dict[Path, check_docs.Page], epic: Epic, path: Path, roadmap: Path) -> bool:
    for link in pages[roadmap].section_links(epic.section):
        try:
            if check_docs.local_target(root, pages, roadmap, link) == path:
                return True
        except (ValueError, OSError):
            continue  # The documentation checker reports broken links.
    return False


def validate_records(epics: dict[Path, Epic], issues: dict[Path, Issue]) -> list[str]:
    """Check record and dependency invariants independently of checkout paths."""
    errors: list[str] = []
    owners: dict[str, Path] = {}
    tasks: dict[str, Task] = {}
    focus: Path | None = None

    for path, epic in epics.items():
        for record in [epic, *epic.questions, *epic.decisions, *epic.tasks]:
            if record.id in owners:
                errors.append(f"{path}: {record.id}: duplicate id (first in {owners[record.id]})")
            owners[record.id] = path
        if epic.pause_reason and epic.state != "paused":
            errors.append(f"{path}: {epic.id}: pause_reason only applies to a paused epic")
        if epic.focus:
            if epic.state != "active":
                errors.append(f"{path}: {epic.id}: focus requires an active epic")
            if focus:
                errors.append(f"{path}: {epic.id}: focus already set in {focus}")
            focus = path
        if epic.state == "completed" and any(t.status != "done" for t in epic.tasks):
            errors.append(f"{path}: {epic.id}: completed epic has unfinished tasks")

        for task in epic.tasks:
            tasks[task.id] = task
            where = f"{path}: {task.id}"
            errors.extend(f"{where}: {issue}" for issue in task.validation_errors())

    questions = {q.id for e in epics.values() for q in e.questions}
    for path, epic in epics.items():
        for decision in epic.decisions:
            where = f"{path}: {decision.id}"
            if len(set(decision.questions)) != len(decision.questions):
                errors.append(f"{where}: questions: repeated question")
            for key in decision.questions:
                if key not in questions:
                    errors.append(f"{where}: questions: unknown question {key}")
            for key in decision.tasks:
                if key not in tasks:
                    errors.append(f"{where}: tasks: unknown task {key}")
        for question in epic.questions:
            for key, role in question.tasks.items():
                where = f"{path}: {question.id}: tasks.{key}"
                if key not in tasks:
                    errors.append(f"{where}: unknown task {key}")
                if role in ("supports", "challenges") and not question.hypothesis:
                    errors.append(f"{where}: {role} requires a hypothesis")

    scopes = questions | {e.id for e in epics.values()}
    for path, issue in issues.items():
        where = f"{path}: {issue.id}"
        if issue.id in owners:
            errors.append(f"{where}: duplicate id (first in {owners[issue.id]})")
        owners[issue.id] = path
        errors.extend(f"{where}: {message}" for message in issue.validation_errors())
        if len(issue.affects) != len(set(issue.affects)):
            errors.append(f"{where}: affects: repeated id")
        for key in issue.affects:
            if key not in scopes:
                errors.append(f"{where}: affects: unknown epic or question {key}")
        for key in issue.tasks:
            if key not in tasks:
                errors.append(f"{where}: tasks: unknown task {key}")

    graph = TopologicalSorter[str]()
    for key, task in tasks.items():
        where = f"{owners[key]}: {key}: depends_on"
        graph.add(key, *task.depends_on)
        for dep in task.depends_on:
            if dep not in tasks:
                errors.append(f"{where}: unknown task {dep}")
        if task.status != "planned":
            for dep in task.blockers(tasks):
                errors.append(f"{where}: unfinished prerequisite {dep}")
    try:
        graph.prepare()
    except CycleError as exc:
        cycle = cast(list[str], exc.args[1])
        errors.append(f"{owners[cycle[0]]}: {cycle[0]}: depends_on: cycle {' -> '.join(cycle)}")
    return errors


def validate(
    root: Path,
    epics: dict[Path, Epic],
    issues: dict[Path, Issue],
    tracked: set[Path],
    pages: dict[Path, check_docs.Page],
    config: Layout,
) -> tuple[list[str], set[Path]]:
    errors = validate_records(epics, issues)
    specs = check_docs.design_specs(pages, config.specs) & tracked
    uncovered = specs.copy()
    for path, epic in epics.items():
        try:
            target = reference(root, pages, tracked, epic.roadmap)
            if target != config.roadmap or not epic.section:
                raise ValueError(f"link to a section of {config.roadmap}")
        except (ValueError, OSError) as exc:
            errors.append(f"{path}: {epic.id}: roadmap: {exc}")
        for decision in epic.decisions:
            try:
                if reference(root, pages, tracked, decision.source) not in pages:
                    raise ValueError(f"expected a Markdown document: {decision.source}")
            except (ValueError, OSError) as exc:
                errors.append(f"{path}: {decision.id}: source: {exc}")
        for task in epic.tasks:
            where = f"{path}: {task.id}"
            for role, links in task.evidence.items():
                for link in links:
                    try:
                        target = reference(root, pages, tracked, link)
                        if role == "spec" and target not in specs:
                            raise ValueError(f"expected an owning spec: {link}")
                        uncovered.discard(target)
                    except (ValueError, OSError) as exc:
                        errors.append(f"{where}: evidence.{role}: {exc}")

    for path, issue in issues.items():
        for field, links in (
            ("evidence", issue.evidence),
            ("diagnosis_evidence", issue.diagnosis_evidence),
            ("verification", issue.verification),
        ):
            for link in links or []:
                try:
                    reference(root, pages, tracked, link)
                except (ValueError, OSError) as exc:
                    errors.append(f"{path}: {issue.id}: {field}: {exc}")
    return errors, uncovered


def show_task(epic: Epic, task: Task, tasks: dict[str, Task], *, details: bool) -> None:
    state = epic.task_state(task, tasks)
    if blockers := task.blockers(tasks):
        state = ("paused, " if epic.state == "paused" else "") + "blocked by " + ", ".join(blockers)
    elif state == "paused" and task.status == "in_progress":
        state = "paused, previously in progress"
    print(f"    {task.id} [{state}] {task.title}")
    for item in task.external_dependencies:
        print(f"      External  {item.summary()}")
    if task.progress:
        print(f"      Progress: {task.progress}")
        print(f"      Next{' on resumption' if epic.state == 'paused' else ''}: {task.next_step}")
    if task.conclusion:
        label = "Result" if task.status == "done" else "Previous result (awaiting revalidation)"
        print(f"      {label}: {task.conclusion}")
        if task.status == "done":
            print(f"      Maturity  {project_findings.maturity(task)}")
            if task.basis:
                print(f"      Basis  {task.basis}")
                print(f"      Limits  {task.limits}")
    if details:
        for criterion in task.acceptance:
            print(f"      - {criterion}")
    for role, paths in task.evidence.items():
        print(f"      {role}: {', '.join(paths)}")


def cites(task: Task, path: str) -> bool:
    return any(link.partition("#")[0] == path for links in task.evidence.values() for link in links)


def summary(epics: list[Epic], tasks: dict[str, Task], roadmap: check_docs.Page) -> None:
    if not epics:
        print("No epics tracked.")
        return

    label = f"Total ({len(epics)} {'epic' if len(epics) == 1 else 'epics'})"
    width = max(len(label), max(len(epic.id) + 2 for epic in epics))
    row = "{:<{}}  {:<9}  {:>4}  {:>6}  {:>5}  {:>7}  {:>6}  {:>5}"
    states = ("done", "in_progress", "ready", "blocked", "paused")

    def show_counts(name: str, state: str, counts: Counter[str]) -> None:
        print(row.format(name, width, state, *(counts[s] for s in states), counts.total()))

    print(row.format("Epic", width, "State", "Done", "Doing", "Ready", "Blocked", "Paused", "Total"))
    totals: Counter[str] = Counter()
    focus: Counter[str] = Counter()
    ordered = sorted(epics, key=lambda e: (roadmap.headings[e.section].line, e.id))
    for section, group in groupby(ordered, key=lambda e: e.section):
        print(roadmap.headings[section].title)
        for epic in group:
            counts = Counter(epic.task_state(task, tasks) for task in epic.tasks)
            show_counts(f"  {epic.id}", epic.state.capitalize(), counts)
            totals.update(counts)
            if epic.state == "active":
                focus.update(counts)
    print()
    show_counts("Active epics", "", focus)
    show_counts(label, "", totals)


def checkout(root: Path) -> Checkout:
    lines = subprocess.check_output(
        ["git", "status", "--porcelain=v2", "--branch", "--untracked-files=no"], cwd=root, text=True
    ).splitlines()
    info = dict(line[2:].split(" ", 1) for line in lines if line.startswith("# "))
    return Checkout(
        branch=info["branch.head"],
        commit=None if info["branch.oid"] == "(initial)" else info["branch.oid"],
        dirty=any(not line.startswith("# ") for line in lines),
    )


def bottlenecks(tasks: dict[str, Task], owners: dict[str, Epic]) -> tuple[Counter[str], set[str], dict[str, list[str]]]:
    """Count each blocked active task once per root, even when paths converge."""
    roots: dict[str, set[str]] = {}
    affected: Counter[str] = Counter()
    focus_blockers: set[str] = set()
    immediate: dict[str, list[str]] = {}
    for key in TopologicalSorter({k: t.depends_on for k, t in tasks.items()}).static_order():
        needs = tasks[key].blockers(tasks)
        if owners[key].state == "paused":
            roots[key] = {key}
            continue
        # The task itself carries its external conditions. Count only downstream tasks,
        # even when this task also has unfinished internal prerequisites.
        inherited = {cause for dep in needs for cause in roots[dep]}
        external = tasks[key].external_dependencies
        roots[key] = inherited | ({key} if external or not needs else set())
        if owners[key].state == "active":
            affected.update(inherited)
            if owners[key].focus and (needs or external):
                focus_blockers.update(roots[key])
            if len(needs) == 1 and not external:
                immediate.setdefault(needs[0], []).append(key)
    return affected, focus_blockers, immediate


def pr_check_hint(command: str) -> str:
    return f"Open PRs unchecked. Run 'grant {command} --include-github' before starting work."


def brief(root: Path, snapshot: Snapshot, prs: list[project_prs.PullRequest] | None, *, as_json: bool) -> None:
    epics, tasks, owners = snapshot.epics, snapshot.tasks, snapshot.owners
    active = [e for e in epics if e.state == "active"]
    active.sort(key=lambda e: not e.focus)
    focus = snapshot.focus
    focus_issues = snapshot.linked_issues(focus.id) if focus else []
    affected, focus_blockers, immediate = bottlenecks(tasks, owners)
    doing = [t for e in active for t in e.tasks if t.status == "in_progress"]
    waiting = [
        t for t in tasks.values() if t.external_dependencies and (owners[t.id].state == "active" or t.id in affected)
    ]
    ready = [t for e in active for t in e.tasks if e.task_state(t, tasks) == "ready"]
    ready.sort(key=lambda t: (not owners[t.id].focus, -affected[t.id]))
    paused = [e for e in epics if e.state == "paused"]
    ranked = sorted(affected, key=lambda k: (-affected[k], k))
    if as_json:
        project_json.emit(
            "brief",
            checkout=checkout(root).model_dump(),
            focus=project_json.epic_record(focus) if focus else None,
            focus_blockers=sorted(focus_blockers),
            issues=[i.model_dump() for i in focus_issues],
            findings=[project_findings.record(snapshot, t) for t in focus.tasks if project_findings.current(t)]
            if focus
            else [],
            active=[e.id for e in active],
            in_progress=[project_json.task_record(snapshot, t.id) for t in doing],
            external_dependencies=[item for task in waiting for item in project_json.external(snapshot, task)],
            blockers=[
                {
                    **project_json.task_ref(snapshot, k),
                    "downstream": affected[k],
                    "unlocks": sorted(immediate.get(k, [])),
                }
                for k in ranked
            ],
            ready=[project_json.task_record(snapshot, t.id) for t in ready],
            paused=[project_json.epic_record(e) for e in paused],
            github=None
            if prs is None
            else {
                "truncated": len(prs) > project_prs.LIMIT,
                "pull_requests": [pr.record(snapshot) for pr in prs[: project_prs.LIMIT]],
            },
        )
        return
    print(f"Checkout  {checkout(root)}")
    if not epics and snapshot.issues:
        print("No epics tracked. Browse recorded issues with 'grant issues all'.")
        if prs is not None:
            project_prs.show(prs, snapshot)
        return
    if focus:
        print(f"Focus  {focus.id} / {focus.scope}")
        print(f"  {focus.roadmap}")
        if focus.decisions:
            print(f"  Review choices and alternatives with 'grant decisions {focus.id}'.")
        if focus.questions:
            print(f"  Explore evidence and unknowns with 'grant question {focus.id}'.")
        if focus_issues:
            project_issues.warnings(focus_issues, "  ")
            print(f"  Inspect known issues with 'grant issues {focus.id}'.")
        if focus_blockers:
            print(f"  Blocking {focus.id}  {', '.join(sorted(focus_blockers))}")
        for task in focus.tasks:
            if task.status == "done" and task.conclusion:
                print(f"  Result  {task.id} / {task.conclusion}  [{project_findings.maturity(task)}]")
    else:
        print("No primary focus recorded.")
    print("Active  " + (", ".join(e.id for e in active) or "none"))

    print("\nIn progress")
    for task in doing:
        print(f"  {task.id} [{owners[task.id].id} / {task.lane}] {task.title}")
        if task.progress:
            print(f"    Known  {task.progress}")
            print(f"    Next   {task.next_step}")
            sources = task.evidence.get("findings") or task.evidence.get("report") or next(iter(task.evidence.values()))
            print(f"    See    {sources[0]}")
    if not doing:
        print("  None in active epics.")

    if waiting:
        print("\nExternal dependencies for active work")
        for task in waiting:
            for item in task.external_dependencies:
                print(f"  {task.id} [{owners[task.id].state} / {item.kind}] {item.description}")
        print("  See actions with 'grant deps external'.")

    print("\nBlockers for active work")
    for key in ranked:
        epic = owners[key]
        state = epic.task_state(tasks[key], tasks)
        if epic.state == "planned":
            state += ", planned epic"
        unlocks = ", ".join(sorted(immediate.get(key, []))) or "none"
        print(f"  {key} [{state}] {affected[key]} downstream / completion alone unlocks {unlocks}")
    if not affected:
        print("  No unfinished internal prerequisites in active epics.")

    print("\nReady in active epics")
    for task in ready:
        hint = project_prs.hint(prs or [], task.id)
        print(f"  {hint}{task.id} [{owners[task.id].id} / {task.lane}] {task.title}")
    if not ready:
        print("  None.")
    if paused:
        print("\nPaused")
        for epic in paused:
            print(f"  {epic.id} / {epic.pause_reason or 'No reason recorded.'}")

    if prs is not None:
        project_prs.show(prs, snapshot)
    else:
        print(f"\n{pr_check_hint('brief')}")
    print("Inspect criteria and evidence with 'grant show <task>'. List commands with 'grant help'.")


def record_kind(source: Path, records: Path) -> str | None:
    if not source.name.endswith((".yaml", ".yml")):
        return None
    if source.parent == records:
        return "epic"
    issues = records / "issues"
    if source.parent == issues:
        return "issue"
    if source.is_relative_to(issues):
        raise ValueError(f"{source}: issue must be directly under {issues}/")
    return None


def read_record(source: Path, text: str, kind: str, epics: dict[Path, Epic], issues: dict[Path, Issue]) -> None:
    if kind == "epic":
        epics[source] = parse_epic(text)
    else:
        raw = cast(object, yaml.load(text, Loader=UniqueLoader))
        issues[source] = Issue.model_validate(raw)


def historical_snapshot(root: Path, revision: str) -> tuple[str, Snapshot]:
    """Read only the tracker blobs at one resolved commit, without checking it out."""
    resolved = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", "--end-of-options", f"{revision}^{{commit}}"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    if not revision.strip() or resolved.returncode:
        raise ValueError("expected a single local Git commit, branch or tag")
    commit = resolved.stdout.strip()
    records = layout(root, commit).records
    tree = subprocess.check_output(
        ["git", "--literal-pathspecs", "ls-tree", "-rz", commit, "--", f"{records}/"], cwd=root
    )
    epics: dict[Path, Epic] = {}
    issues: dict[Path, Issue] = {}
    for entry in tree.decode().split("\0"):
        if not entry:
            continue
        metadata, name = entry.split("\t", 1)
        source = Path(name)
        kind = record_kind(source, records)
        if kind is None:
            continue
        mode, _, oid = metadata.split()
        if mode not in ("100644", "100755"):
            raise ValueError(f"{name}: {kind} must be a regular file")
        data = subprocess.check_output(["git", "cat-file", "blob", oid], cwd=root)
        try:
            read_record(source, data.decode(), kind, epics, issues)
        except (ValueError, yaml.YAMLError, RecursionError, OverflowError) as exc:
            raise ValueError(f"{name}: {exc}") from exc
    if not epics and not issues:
        raise ValueError(f"no tracker records in {records} at that revision")
    if errors := validate_records(epics, issues):
        raise ValueError("\n".join(errors))
    return commit, Snapshot(list(epics.values()), {i.id: i for i in issues.values()})


def show_focus_change(before: Snapshot, after: Snapshot) -> None:
    old_focus, focus = before.focus, after.focus
    old_id = old_focus.id if old_focus else "none"
    new_id = focus.id if focus else "none"
    if old_id != new_id:
        print(f"Focus changed  {old_id} → {new_id}")
    if focus:
        print(f"Focus  {focus.id} / {focus.scope}")
        blockers = bottlenecks(after.tasks, after.owners)[1]
        previous = bottlenecks(before.tasks, before.owners)[1]
        label = "Focus blockers"
        if old_id == new_id:
            if blockers == previous:
                label += " unchanged"
            else:
                print(f"Previous focus blockers  {', '.join(sorted(previous)) or 'none'}")
        print(f"{label}  {', '.join(sorted(blockers)) or 'none'}")
    else:
        print("No primary focus recorded.")


def changed_epics(before: Snapshot, after: Snapshot) -> Iterator[tuple[str, Epic | None, Epic | None]]:
    old_epics = {e.id: e for e in before.epics}
    new_epics = {e.id: e for e in after.epics}
    for key in sorted(old_epics.keys() | new_epics.keys()):
        old, new = old_epics.get(key), new_epics.get(key)
        if (
            not old
            or not new
            or project_json.epic_record(old, include_questions=True)
            != project_json.epic_record(new, include_questions=True)
        ):
            yield key, old, new


def epic_changes(before: Snapshot, after: Snapshot) -> list[str]:
    lines: list[str] = []
    for key, old, new in changed_epics(before, after):
        if not old or not new or old.state != new.state:
            line = f"{key}  {old.state if old else 'absent'} → {new.state if new else 'removed'}"
        else:
            line = f"{key}  updated / {new.scope}"
        if old and new and old.questions != new.questions:
            line += " / questions changed"
        if new and new.pause_reason:
            line += f" / {new.pause_reason}"
        lines.append(line)

    return lines


def changed_tasks(before: Snapshot, after: Snapshot) -> Iterator[tuple[str, str]]:
    for key in sorted(before.tasks.keys() | after.tasks.keys()):
        prior, task = before.tasks.get(key), after.tasks.get(key)
        if not task:
            yield key, "removed"
            continue
        start, end = before.state(key), after.state(key)
        if (
            prior
            and prior == task
            and start == end
            and before.owners[key].id == after.owners[key].id
            and task.blockers(after.tasks) == prior.blockers(before.tasks)
        ):
            continue
        if end == "ready" and start != end:
            yield key, "newly_ready"
        elif prior and start != "done" and end == "done":
            yield key, "completed"
        else:
            yield key, "updated" if prior else "added"


def task_changes(before: Snapshot, after: Snapshot) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for key, kind in changed_tasks(before, after):
        if kind == "removed":
            groups.setdefault("Removed", []).append(f"{key} / {before.tasks[key].title}")
            continue
        prior, task = before.tasks.get(key), after.tasks[key]
        start, end = before.state(key), after.state(key)
        owner = after.owners[key]
        needed = task.blockers(after.tasks)
        previous = prior.blockers(before.tasks) if prior else []
        if kind == "newly_ready":
            group = "Newly ready in active epics"
        elif kind == "completed":
            group = "Completed"
        elif owner.focus:
            group = "Focus updates"
        else:
            group = "Other updates"
        transition = f"{start} → {end}" if start != end else end
        lines = groups.setdefault(group, [])
        lines.append(f"{key} [{owner.id} / {transition}] {task.title}")
        previous_external = prior.external_dependencies if prior else []
        for item in previous_external:
            if item not in task.external_dependencies:
                lines.append(f"  Removed external dependency  [{item.kind}] {item.description}")
        for item in task.external_dependencies:
            lines.append(f"  External  {item.summary()}")
        if task.status == "planned":
            finished = [k for k in previous if k in task.depends_on and after.tasks[k].status == "done"]
            if finished:
                lines.append(f"  Prerequisites completed  {', '.join(finished)}")
            if needed:
                lines.append(f"  Waiting for  {', '.join(needed)}")
        if task.progress:
            action = "On resumption" if end == "paused" else "Next"
            lines.extend([f"  Known  {task.progress}", f"  {action}  {task.next_step}"])
        if task.conclusion and task.status != "done":
            lines.append("  Previous result awaiting revalidation")
        elif task.conclusion and (not prior or prior.status != "done" or prior.conclusion != task.conclusion):
            label = "Revised result" if prior and prior.status == "done" and prior.conclusion else "Result"
            lines.append(f"  {label}  {task.conclusion}")
        elif prior and prior.conclusion and not task.conclusion:
            lines.append("  Conclusion removed")
        if project_findings.current(task) and (
            not prior or not project_findings.current(prior) or prior.maturity != task.maturity
        ):
            lines.append(f"  Maturity  {project_findings.maturity(task)}")
        if prior and start == end:
            fields = [k for k in Task.model_fields if getattr(prior, k) != getattr(task, k)]
            if before.owners[key].id != owner.id:
                fields.append("epic")
            if fields:
                lines.append(f"  Changed  {', '.join(fields)}")
        sources = task.evidence.get("findings") or task.evidence.get("report")
        if sources:
            lines.append(f"  See  {sources[0]}")

    return groups


def changes(base: str, current: Checkout, before: Snapshot, after: Snapshot, *, as_json: bool) -> None:
    decisions = project_decisions.changes(before, after)
    issues = list(project_issues.changes(before, after))
    if as_json:

        def focus(snapshot: Snapshot) -> dict[str, object]:
            return {
                "id": snapshot.focus.id if snapshot.focus else None,
                "blockers": sorted(bottlenecks(snapshot.tasks, snapshot.owners)[1]),
            }

        project_json.emit(
            "changes",
            base=base,
            checkout=current.model_dump(),
            focus={"before": focus(before), "after": focus(after)},
            decisions=decisions,
            issues=[change.record() for change in issues],
            epics=[
                {
                    "id": key,
                    "before": project_json.epic_record(old, include_questions=True) if old else None,
                    "after": project_json.epic_record(new, include_questions=True) if new else None,
                }
                for key, old, new in changed_epics(before, after)
            ],
            tasks=[
                {
                    "id": key,
                    "kind": kind,
                    "before": project_json.task_record(before, key),
                    "after": project_json.task_record(after, key),
                }
                for key, kind in changed_tasks(before, after)
            ],
        )
        return
    print(f"Tracker changes  {base[:10]} → {current}")
    show_focus_change(before, after)
    groups = task_changes(before, after)
    if decisions:
        groups["Decisions"] = [project_decisions.describe_change(change) for change in decisions]
    if issues:
        groups["Issues"] = [change.describe() for change in issues]
    if epics := epic_changes(before, after):
        groups["Epics"] = epics
    if not groups:
        print("No tracker changes.")
        return
    for heading in (
        "Focus updates",
        "Decisions",
        "Issues",
        "Epics",
        "Completed",
        "Other updates",
        "Removed",
        "Newly ready in active epics",
    ):
        if heading in groups:
            print(f"\n{heading}")
            for line in groups[heading]:
                print(f"  {line}")
    if not before.epics and not after.epics:
        if after.issues:
            print("\nInspect evidence with 'grant issue <id>'.")
        return
    print(f"\nCompare findings with 'grant findings since {base[:10]}'.")
    print("Inspect evidence with 'grant show <task>'.")
    print(pr_check_hint("ready"))


def stages(tasks: dict[str, Task], paused: set[str]) -> dict[str, int | None]:
    """Done tasks take no stage. Pauses and external conditions propagate to dependents."""
    order = TopologicalSorter({key: task.depends_on for key, task in tasks.items()})
    result: dict[str, int | None] = {}
    for key in order.static_order():
        task = tasks[key]
        if task.status == "done":
            result[key] = 0
            continue
        parents = [result[dep] for dep in task.depends_on]
        if key in paused or task.external_dependencies or None in parents:
            result[key] = None
        else:
            result[key] = 1 + max((s for s in parents if s is not None), default=0)
    return result


def write_chart(root: Path, epics: list[Epic], tasks: dict[str, Task], roadmap: check_docs.Page) -> Path:
    stage = stages(tasks, {t.id for e in epics if e.state == "paused" for t in e.tasks})
    rows: list[dict[str, object]] = []
    order = ("active", "planned", "paused", "completed")
    for epic in sorted(epics, key=lambda e: (order.index(e.state), roadmap.headings[e.section].line, e.id)):
        for task in sorted(epic.tasks, key=lambda t: stage[t.id] or len(tasks) + 1):
            if task.status == "done":
                continue
            rows.append(
                {
                    "id": task.id,
                    "title": task.title,
                    "lane": task.lane,
                    "epic": epic.id,
                    "focus": epic.state,
                    "reason": epic.pause_reason,
                    "state": epic.task_state(task, tasks),
                    "stage": stage[task.id],
                    "needs": task.blockers(tasks),
                    "external": [item.summary() for item in task.external_dependencies],
                    "done": [key for key in task.depends_on if tasks[key].status == "done"],
                }
            )

    # A title or pause reason containing </script> must stay inside the JSON data block.
    payload = json.dumps(rows, sort_keys=True).replace("<", r"\u003c")
    template = Path(__file__).with_name("project_gantt.html").read_text(encoding="utf-8")
    output = root / "build/project-gantt.html"
    output.parent.mkdir(exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, mode="w", encoding="utf-8", delete_on_close=False) as tmp:
        _ = tmp.write(template.replace("{{TASKS}}", payload))
        tmp.close()
        _ = Path(tmp.name).replace(output)
    return output


def outstanding(snapshot: Snapshot, mode: str, *, as_json: bool) -> None:
    """List each direct wait once, including work outside active epics."""
    order = ("active", "planned", "paused", "completed")
    ordered = sorted(snapshot.epics, key=lambda e: (not e.focus, order.index(e.state), e.id))
    tasks = [t for e in ordered for t in e.tasks]
    external = [t for t in tasks if t.external_dependencies and mode != "internal"]
    internal = [t for t in tasks if t.blockers(snapshot.tasks) and mode != "external"]
    if as_json:
        project_json.emit(
            "dependencies",
            mode=mode or "all",
            external=[item for task in external for item in project_json.external(snapshot, task)],
            internal=[
                {"task": project_json.task_ref(snapshot, t.id), "blocked_by": t.blockers(snapshot.tasks)}
                for t in internal
            ],
        )
        return
    for section, waiting in (("external", external), ("internal", internal)):
        if mode and section != mode:
            continue
        if section == "internal" and not mode:
            print()
        print(f"{section.capitalize()} dependencies")
        for task in waiting:
            epic = snapshot.owners[task.id]
            state = epic.task_state(task, snapshot.tasks)
            print(f"  {task.id} [{state}]  {epic.id} ({epic.state})")
            if section == "external":
                for item in task.external_dependencies:
                    print(f"    [{item.kind}] {item.description}")
                    print(f"    Action  {item.action}")
            else:
                print(f"    Waiting for  {', '.join(task.blockers(snapshot.tasks))}")
        if not waiting:
            print("  None.")


def dependencies(root: str, snapshot: Snapshot, *, as_json: bool) -> None:
    """Keep each edge visible, expanding a shared prerequisite only on its first visit."""
    tasks, owners = snapshot.tasks, snapshot.owners
    seen: set[str] = set()
    stack = [(root, "", True)]
    while stack:
        key, indent, last = stack.pop()
        task, epic = tasks[key], owners[key]
        if not as_json:
            branch = "" if key == root else ("└─ " if last else "├─ ")
            state = epic.task_state(task, tasks)
            repeat = " (shown above)" if key in seen else ""
            print(f"{indent}{branch}{key} [{state}]  {epic.id} ({epic.state}){repeat}")
        if key in seen:
            continue
        seen.add(key)
        if not as_json:
            if key != root:
                indent += "   " if last else "│  "
            for item in task.external_dependencies:
                print(f"{indent}   External [{item.kind}] {item.description}")
                print(f"{indent}   Action  {item.action}")
        for dep in reversed(task.depends_on):
            stack.append((dep, indent, dep == task.depends_on[-1]))
    if as_json:
        project_json.emit(
            "dependencies",
            mode="tree",
            root=root,
            tasks=[
                {
                    **project_json.task_ref(snapshot, k),
                    "depends_on": tasks[k].depends_on,
                    "external_dependencies": [d.model_dump() for d in tasks[k].external_dependencies],
                }
                for k in sorted(seen)
            ],
        )
    elif not tasks[root].depends_on and not tasks[root].external_dependencies:
        print("No prerequisites.")


def status(epics: list[Epic], tasks: dict[str, Task], path: str) -> None:
    def capability(epic: Epic) -> str:
        return epic.capability

    found = False
    for name, group in groupby(sorted(epics, key=capability), key=capability):
        heading = True
        for epic in group:
            visible = [t for t in epic.tasks if not path or cites(t, path)]
            if path and not visible:
                continue
            if heading:
                print(name)
                heading = False
            found = True
            done = sum(t.status == "done" for t in epic.tasks)
            print(f"  {epic.id} [{epic.state}] {done}/{len(epic.tasks)} done  {epic.scope}")
            print(f"  {epic.roadmap}")
            if epic.pause_reason:
                print(f"  Paused: {epic.pause_reason}")
            for lane in LANES:
                items = [t for t in visible if t.lane == lane]
                if not items and path:
                    continue
                counts = Counter(epic.task_state(t, tasks) for t in items)
                summary = ", ".join(f"{n} {state}" for state, n in counts.items())
                print(f"  {lane}  {summary or 'untracked'}")
                for task in items:
                    show_task(epic, task, tasks, details=bool(path))
    if not found:
        print(f"No tasks reference {path}." if path else "No epics tracked.")
    if not path:
        print("\nStart with 'grant brief' or list commands with 'grant help'.")


def run(
    root: Path,
    command: str,
    value: str = "",
    *operands: str,
    include_planned: bool = False,
    include_resolved: bool = False,
    github: bool = False,
    as_json: bool = False,
) -> int:
    root = root.resolve()
    epics: dict[Path, Epic] = {}
    issues: dict[Path, Issue] = {}
    errors: list[str] = []
    try:
        config = layout(root)
    except (OSError, ValueError) as exc:
        print(f"Invalid grant.toml: {exc}", file=sys.stderr)
        return 1
    if command == "docs-changes":
        return docs.changes(root, value, as_json, config)
    if command in ("docs-check", "docs-list", "docs-proposals"):
        pages = check_docs.documents(root, config.specs, include_untracked=True)
        if command == "docs-check":
            return check_docs.check(root, pages, config)
        return docs.browse(root, pages, config, command[5:], value, as_json)
    files = subprocess.check_output(["git", "ls-files", "-z"], cwd=root)
    tracked = {Path(name) for name in files.decode().split("\0") if name}
    folder = root / config.records
    if not folder.resolve().is_relative_to(root):
        print(f"Records must be inside the checkout: {config.records}", file=sys.stderr)
        return 1
    issue_dir = folder / "issues"
    if issue_dir.is_symlink():
        print(f"{config.records / 'issues'} must not be a symlink", file=sys.stderr)
        return 1
    for path in sorted(chain(folder.glob("*"), issue_dir.rglob("*"))):
        if not path.is_symlink() and path.is_dir():
            continue
        source = path.relative_to(root)
        try:
            kind = record_kind(source, config.records)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        if kind is None:
            continue
        if source not in tracked:
            errors.append(f"{source}: {kind} is not tracked by Git. Stage it or move it out of {config.records}.")
            continue
        if path.is_symlink() or not path.is_file():
            errors.append(f"{source}: {kind} must be a regular file")
            continue
        try:
            read_record(source, path.read_text(encoding="utf-8"), kind, epics, issues)
        except (ValueError, OSError, yaml.YAMLError, RecursionError, OverflowError) as exc:
            errors.append(f"{source}: {exc}")
    if not epics and not issues and not errors and command in ("check", "brief"):
        print(
            f"No project records in {config.records}. Add a tracked epic or issue, or configure grant.toml.",
            file=sys.stderr,
        )
    pages = check_docs.documents(root, config.specs, include_untracked=command == "docs-show")
    problems, uncovered = validate(root, epics, issues, tracked, pages, config)
    errors.extend(problems)
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1

    snapshot = Snapshot(list(epics.values()), {i.id: i for i in issues.values()})
    if command == "docs-show":
        return docs.browse(root, pages, config, "show", value, as_json, snapshot)
    tasks = snapshot.tasks
    prs = None
    if github and command in ("brief", "ready"):
        try:
            prs = project_prs.open_prs(root)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f"Cannot check open PRs: {exc}", file=sys.stderr)
            return 1
    if command == "check":
        print(f"Epics: {len(epics)}. Tasks: {len(tasks)}. Issues: {len(issues)}. Errors: 0.")
        if uncovered:
            print(f"Warning: {len(uncovered)} specs have no tracked tasks.", file=sys.stderr)
        for path, epic in epics.items():
            if not linked_from_roadmap(root, pages, epic, path, config.roadmap):
                print(f"Warning: {epic.roadmap} has no link back to {path}.", file=sys.stderr)
    elif command == "health":
        revision = value or "HEAD~10"
        try:
            base = before = skipped = None
            try:
                base, before = historical_snapshot(root, revision)
            except ValueError as exc:
                if value:
                    raise
                skipped = f"No usable tracker at {revision}. Try a more recent commit. ({exc})"
            project_health.show(
                snapshot,
                checkout(root),
                revision,
                base,
                before,
                skipped,
                as_json=as_json,
            )
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f"Cannot check project health: {exc}", file=sys.stderr)
            return 1
    elif command == "brief":
        try:
            brief(root, snapshot, prs, as_json=as_json)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f"Cannot build project brief: {exc}", file=sys.stderr)
            return 1
    elif command in ("question", "questions"):
        try:
            project_questions.show(snapshot, value, as_json=as_json)
        except ValueError as exc:
            print(f"Cannot show questions: {exc}", file=sys.stderr)
            return 1
    elif command in ("issues", "issue"):
        try:
            project_issues.show(
                snapshot, value, detail=command == "issue", include_resolved=include_resolved, as_json=as_json
            )
        except ValueError as exc:
            print(f"Cannot show issues: {exc}", file=sys.stderr)
            return 1
    elif command in ("decisions", "decision"):
        try:
            project_decisions.show(snapshot, value, as_json=as_json)
        except ValueError as exc:
            print(f"Cannot show decisions: {exc}", file=sys.stderr)
            return 1
    elif command == "evidence":
        try:
            project_findings.evidence(snapshot, value, as_json=as_json)
        except ValueError as exc:
            print(f"Cannot show evidence: {exc}", file=sys.stderr)
            return 1
    elif command == "findings":
        current = snapshot
        try:
            if value == "since":
                if len(operands) not in (1, 2):
                    raise ValueError("expected findings since <revision> [end-revision]")
                start, previous = historical_snapshot(root, operands[0])
                if len(operands) == 2:
                    end, current = historical_snapshot(root, operands[1])
                else:
                    end = checkout(root)
                project_findings.compare_revisions(start, previous, end, current, as_json=as_json)
            elif value == "diff":
                if len(operands) != 2:
                    raise ValueError("expected findings diff <task> <task>")
                project_findings.compare_tasks(current, operands[0], operands[1], as_json=as_json)
            elif operands:
                raise ValueError(
                    "expected findings [epic or task], diff <task> <task> or since <revision> [end-revision]"
                )
            else:
                project_findings.show(current, value, as_json=as_json)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f"Cannot show findings: {exc}", file=sys.stderr)
            return 1
    elif command == "changes":
        try:
            base, previous = historical_snapshot(root, value)
            changes(base, checkout(root), previous, snapshot, as_json=as_json)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f"Cannot compare project with {value!r}: {exc}", file=sys.stderr)
            return 1
    elif command == "summary":
        summary(list(epics.values()), tasks, pages.get(config.roadmap, check_docs.Page()))
    elif command == "gantt":
        try:
            output = write_chart(root, list(epics.values()), tasks, pages.get(config.roadmap, check_docs.Page()))
        except OSError as exc:
            print(f"Cannot write project chart: {exc}", file=sys.stderr)
            return 1
        print(output.as_uri())
    elif command in ("dependencies", "deps", "show"):
        if command != "show":
            if value in ("", "external", "internal"):
                outstanding(snapshot, value, as_json=as_json)
                return 0
            value = value.removeprefix("task:")
        if value not in tasks:
            print(f"Unknown task: {value}", file=sys.stderr)
            return 1
        if command != "show":
            dependencies(value, snapshot, as_json=as_json)
        else:
            task = tasks[value]
            owner = next(epic for epic in epics.values() if task in epic.tasks)
            print(f"{owner.id} [{owner.state}] / {task.lane}  {owner.roadmap}")
            if owner.pause_reason:
                print(f"  Paused: {owner.pause_reason}")
            show_task(owner, task, tasks, details=True)
            project_issues.warnings(snapshot.linked_issues(task.id))
            if snapshot.linked_decisions(task.id):
                print(f"Review related choices with 'grant decisions {task.id}'.")
    elif command == "status":
        status(list(epics.values()), tasks, value)
    else:
        found = False
        for epic in epics.values():
            if epic.state != "active" and not (include_planned and epic.state == "planned"):
                continue
            for task in epic.tasks:
                if epic.task_state(task, tasks) == "ready" and value in ("", task.lane):
                    print(f"{project_prs.hint(prs or [], task.id)}{epic.id} [{epic.state}] / {task.lane}")
                    show_task(epic, task, tasks, details=True)
                    found = True
        lane = f" {value}" if value else ""
        if not found:
            if include_planned:
                print("No ready tasks.")
            else:
                source = " --include-github" if github else ""
                print(f"No ready tasks in active epics. Try 'grant ready all{lane}{source}'.")
        if prs is not None:
            project_prs.show(prs, snapshot)
        elif found:
            command = "ready all" if include_planned else "ready"
            print(pr_check_hint(command + lane))
        if not found and any(t.external_dependencies and value in ("", t.lane) for t in tasks.values()):
            print("Inspect outstanding conditions with 'grant deps external'.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="grant", description=__doc__, allow_abbrev=False)
    parser.add_argument("-C", metavar="PATH", default=".", help="choose a repository or a directory in it")
    actions = parser.add_subparsers(dest="command", required=True)
    _ = actions.add_parser("help", help="list commands")
    docs.arguments(actions.add_parser("docs", help="browse and check documentation"))
    _ = actions.add_parser("check", help="validate records, evidence and dependencies")
    output = argparse.ArgumentParser(add_help=False)
    _ = output.add_argument("--json", action="store_true", dest="as_json", help="Emit one versioned JSON object")
    _ = actions.add_parser(
        "health", help="flag stale progress and decisions due for review", parents=[output]
    ).add_argument("value", nargs="?", default="", metavar="revision")
    overlap = argparse.ArgumentParser(add_help=False)
    _ = overlap.add_argument("--include-github", action="store_true", help="Check open PRs with the GitHub CLI")
    _ = actions.add_parser(
        "brief", help="show focus, progress, blockers and next steps", parents=[output, overlap], allow_abbrev=False
    )
    _ = actions.add_parser("show", help="inspect one task and its evidence").add_argument("value", metavar="task")
    _ = actions.add_parser(
        "question", help="explore hypotheses, findings and open experiments", aliases=["questions"], parents=[output]
    ).add_argument("value", nargs="?", default="", metavar="epic|question")
    issues = actions.add_parser(
        "issues", help="list known issues recorded in Git", parents=[output], allow_abbrev=False
    )
    _ = issues.add_argument(
        "filters",
        nargs="*",
        metavar="all|epic|question|task",
        help="optionally start with 'all' to include resolved issues, then filter by one ID",
    )
    _ = issues.add_argument("--all", action="store_true", help="include resolved issues")
    _ = actions.add_parser(
        "issue", help="inspect a known issue, its impact and evidence", parents=[output], allow_abbrev=False
    ).add_argument("value", metavar="id")
    _ = actions.add_parser(
        "decisions", help="inspect choices and when to revisit them", aliases=["decision"], parents=[output]
    ).add_argument("value", nargs="?", default="", metavar="decision|epic|question|task")
    _ = actions.add_parser(
        "evidence", help="group findings by sample, review and split", parents=[output]
    ).add_argument("value", nargs="?", default="", metavar="epic|question|task")
    findings = actions.add_parser(
        "findings", help="list conclusions, diff two tasks or compare revisions", parents=[output]
    )
    _ = findings.add_argument("value", nargs="?", default="", metavar="epic|task|diff|since")
    _ = findings.add_argument("operands", nargs="*", metavar="task-or-revision")
    _ = actions.add_parser("changes", help="compare records with a local revision", parents=[output]).add_argument(
        "value", metavar="revision"
    )
    _ = actions.add_parser("summary", help="show epic states and counts in roadmap order")
    _ = actions.add_parser("gantt", help="write an offline dependency chart")
    _ = actions.add_parser(
        "dependencies", help="list dependencies or trace a task", aliases=["deps"], parents=[output]
    ).add_argument("value", metavar="internal|external|task", nargs="?", default="")
    _ = actions.add_parser("status", help="show progress or find tasks citing a file").add_argument(
        "value", metavar="path", nargs="?", default=""
    )
    ready = actions.add_parser(
        "ready", help="list available work, optionally by lane", parents=[overlap], allow_abbrev=False
    )
    _ = ready.add_argument("filters", metavar="all|lane", nargs="*")
    args, unknown = parser.parse_known_args()
    command = cast(str, args.command)
    if unknown:
        actions.choices[command].error(f"unrecognized arguments: {' '.join(unknown)}")
    as_json = bool(getattr(args, "as_json", False))
    value = cast(str, getattr(args, "value", ""))
    if command == "help":
        parser.print_help()
        return 0
    try:
        top = subprocess.check_output(
            ["git", "-C", args.C, "rev-parse", "--show-toplevel"], stderr=subprocess.PIPE, text=True
        )
    except FileNotFoundError:
        parser.error("Git is required")
    except subprocess.CalledProcessError:
        parser.error(f"no Git working tree at {args.C}")
    root = Path(top.rstrip("\n"))
    if command == "docs":
        return run(root, "docs-" + cast(str, args.action), value, as_json=as_json)
    github = bool(getattr(args, "include_github", False))
    if command == "issues":
        filters = cast(list[str], args.filters)
        all_first = filters[:1] == ["all"]
        if all_first:
            filters = filters[1:]
        if len(filters) > 1:
            issues.error("expected issues [all] [epic|question|task] [--all]")
        scope = filters[0].removeprefix("id:") if filters else ""
        return run(root, command, scope, include_resolved=all_first or cast(bool, args.all), as_json=as_json)
    if command == "findings":
        operands = cast(list[str], args.operands)
        return run(root, command, value, *operands, as_json=as_json)
    if command == "ready":
        filters = [item for item in cast(list[str], args.filters) if item]
        planned = filters[:1] == ["all"]
        if planned:
            _ = filters.pop(0)
        if len(filters) > 1 or (filters and filters[0] not in LANES):
            ready.error(f"expected ready [all] [lane] [--include-github], with lane one of {', '.join(LANES)}")
        return run(root, command, filters[0] if filters else "", include_planned=planned, github=github)
    return run(root, command, value, github=github, as_json=as_json)


if __name__ == "__main__":
    sys.exit(main())
