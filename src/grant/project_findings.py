"""Read recorded conclusions and compare the claims their evidence supports."""

from textwrap import fill

from grant import project_issues, project_json
from grant.project_records import Checkout, Epic, Snapshot, Task


def current(task: Task | None) -> bool:
    return task is not None and task.status == "done" and bool(task.conclusion)


def source(task: Task) -> str:
    """Prefer a write-up over individual artifacts. Full references remain in project show."""
    for role in ("report", "findings", "spec", "verification", "tests", "data", "code", "usage"):
        if links := task.evidence.get(role):
            return links[0]
    return "No source recorded"


def maturity(task: Task) -> str:
    return task.maturity.summary() if current(task) and task.maturity else "Unclassified"


def show_result(snapshot: Snapshot, task: Task, label: str = "  ") -> None:
    print(f"{label}{task.id} [{task.lane}] {task.title}")
    print(f"    Result  {task.conclusion}")
    print(f"    Maturity  {maturity(task)}")
    print(f"    Basis   {task.basis or 'Unspecified'}")
    print(f"    Limits  {task.limits or 'Unspecified'}")
    print(f"    See     {source(task)}")
    project_issues.warnings(snapshot.linked_issues(task.id))


def record(snapshot: Snapshot, task: Task) -> dict[str, object]:
    return {
        **project_json.task_ref(snapshot, task.id),
        "conclusion": task.conclusion,
        "basis": task.basis,
        "limits": task.limits,
        "maturity": task.maturity.model_dump() if task.maturity else None,
        "source": source(task),
        "evidence": task.evidence,
        "issues": [i.id for i in snapshot.linked_issues(task.id)],
    }


def show(snapshot: Snapshot, scope: str, *, as_json: bool) -> None:
    key = scope.removeprefix("id:")
    selected = snapshot.tasks.get(key)
    epics = [e for e in snapshot.epics if not scope or e.id == key or (selected and snapshot.owners[key] == e)]
    if scope and not epics:
        raise ValueError(f"unknown epic or task {scope!r}")
    groups: list[tuple[Epic, list[Task]]] = []
    for epic in sorted(epics, key=lambda e: (not e.focus, e.id)):
        results = [t for t in epic.tasks if (not selected or t.id == key) and current(t)]
        if results or scope or epic.focus:
            groups.append((epic, results))
    if as_json:
        project_json.emit(
            "findings",
            mode="list",
            scope=key or None,
            epics=[project_json.epic_record(e) for e, _ in groups],
            findings=[record(snapshot, t) for _, results in groups for t in results],
            unavailable=("awaiting_revalidation" if selected.conclusion else "no_conclusion")
            if selected and not current(selected)
            else None,
        )
        return
    if selected:
        if current(selected):
            show_result(snapshot, selected)
            for issue in snapshot.linked_issues(key, all_roles=True):
                if issue.tasks.get(key) == "observed_in":
                    print(f"    Documents  {issue.id}")
        else:
            print(f"{key} [{snapshot.state(key)}]  {unavailable(selected)}")
        return
    count = 0
    for epic, results in groups:
        print(f"{epic.id}  {epic.scope}")
        if not results:
            print("  No current conclusions recorded.")
        for task in results:
            if scope:
                show_result(snapshot, task)
            else:
                print(f"  {task.id} [{task.lane}]  {task.conclusion}  [{maturity(task)}]")
                project_issues.warnings(snapshot.linked_issues(task.id))
        count += len(results)
    print(f"Current conclusions  {count}. Use 'grant findings <task>' for context and sources.")


def unavailable(task: Task) -> str:
    if task.conclusion:
        return "Previous result awaiting revalidation."
    return "No conclusion recorded."


def compare_tasks(snapshot: Snapshot, left: str, right: str, *, as_json: bool) -> None:
    if left == right:
        raise ValueError("choose two different tasks")
    for key in (left, right):
        if key not in snapshot.tasks:
            raise ValueError(f"unknown task {key!r}")
        task = snapshot.tasks[key]
        if not current(task):
            raise ValueError(f"{key} [{snapshot.state(key)}]  {unavailable(task)}")

    a, b = snapshot.tasks[left], snapshot.tasks[right]
    data_a, data_b = set(a.evidence.get("data", [])), set(b.evidence.get("data", []))
    shared, only_a, only_b = sorted(data_a & data_b), sorted(data_a - data_b), sorted(data_b - data_a)
    dependency = None
    if b.id in a.depends_on or a.id in b.depends_on:
        child, parent = (a, b) if b.id in a.depends_on else (b, a)
        dependency = {"task": child.id, "depends_on": parent.id}
    if as_json:
        project_json.emit(
            "findings",
            mode="diff",
            left=record(snapshot, a),
            right=record(snapshot, b),
            data_links={
                "shared": shared,
                "left_only": only_a,
                "right_only": only_b,
                "both_cite_data": bool(data_a and data_b),
            },
            same_source=source(a) == source(b),
            direct_dependency=dependency,
        )
        return
    epics = dict.fromkeys((snapshot.owners[left].id, snapshot.owners[right].id))
    print(f"Research comparison  {' / '.join(epics)}")
    show_result(snapshot, a, "A  ")
    show_result(snapshot, b, "B  ")
    if data_a or data_b:
        print("Data links")
        for label, links in (("Shared", shared), ("A only", only_a), ("B only", only_b)):
            print(f"  {label}  {', '.join(links) or 'none'}")
    if not data_a or not data_b:
        print("Data links are incomplete. Check the reports for sample overlap.")
    else:
        print("File references alone cannot establish that the same examples were evaluated.")
    if source(a) == source(b):
        print("Both tasks cite the same source above.")
    if dependency:
        print(f"{dependency['task']} depends on {dependency['depends_on']}.")


def compare_revisions(start: str, before: Snapshot, end: str | Checkout, after: Snapshot, *, as_json: bool) -> None:
    """Compare claims by task ID. Never present a retained stale result as current."""
    kinds = dict.fromkeys(("updated", "added", "revalidated", "withdrawn"), 0)
    counts: dict[str, int] = dict.fromkeys(
        ("conclusion", "maturity", "basis", "limits", "title", "evidence", "source"), 0
    )
    changes: list[dict[str, object]] = []
    issue_notices: list[dict[str, str]] = []
    details: list[str] = []
    for key in sorted(before.tasks.keys() | after.tasks.keys()):
        old, new = before.tasks.get(key), after.tasks.get(key)
        if not current(old) and not current(new):
            continue
        if new is None or not current(new):
            kind = "withdrawn"
            if not as_json:
                reason = "Task removed." if new is None else unavailable(new)
                details.append(f"Withdrawn  {key} / {reason}")
        elif old is None or not current(old):
            kind = "revalidated" if old and old.conclusion else "added"
            if not as_json:
                details.append(f"{kind.capitalize()}  {key} / {new.title}")
                details.append(f"  Result  {new.conclusion}")
                details.append(f"  Maturity  {maturity(new)}")
        else:
            fields = [
                (name, a, b)
                for name, a, b in (
                    ("title", old.title, new.title),
                    ("conclusion", old.conclusion, new.conclusion),
                    ("maturity", maturity(old), maturity(new)),
                    ("basis", old.basis, new.basis),
                    ("limits", old.limits, new.limits),
                )
                if a != b
            ]
            previous = {(role, path) for role, links in old.evidence.items() for path in links}
            later = {(role, path) for role, links in new.evidence.items() for path in links}
            source_changed = source(old) != source(new)
            if not fields and previous == later and not source_changed:
                issue_notices.extend(project_issues.new_warnings(before, after, key))
                continue
            kind = "updated"
            for name, _, _ in fields:
                counts[name] += 1
            counts["evidence"] += previous != later
            counts["source"] += source_changed
            if not as_json:
                details.append(f"Updated  {key} / {new.title}")
                for name, a, b in fields:
                    label = "Result" if name == "conclusion" else name.capitalize()
                    details.append(f"  - {label}  {a or 'Unspecified'}")
                    details.append(f"  + {label}  {b or 'Unspecified'}")
                for sign, links in (("-", previous - later), ("+", later - previous)):
                    for role, path in sorted(links):
                        details.append(f"  {sign} {role}  {path}")
                if source_changed:
                    details.append(f"  Previous source  {source(old)}")
        kinds[kind] += 1
        if as_json:
            changes.append(
                {
                    "id": key,
                    "kind": kind,
                    "before": record(before, old) if old and current(old) else None,
                    "after": record(after, new) if new and current(new) else None,
                    "awaiting_revalidation": bool(new and new.conclusion and not current(new)),
                }
            )
        elif new and current(new):
            if new.basis and not current(old):
                details.append(f"  Basis   {new.basis}")
                details.append(f"  Limits  {new.limits}")
            details.append(f"  See     {source(new)}")
            for issue in after.linked_issues(key):
                details.append(f"  Issue  {issue.id} [{issue.status}]  {issue.impact}")
    if as_json:
        project_json.emit(
            "findings",
            mode="since",
            base=start,
            end=end if isinstance(end, str) else None,
            checkout=end.model_dump() if isinstance(end, Checkout) else None,
            summary={**kinds, "fields": counts},
            changes=changes,
            issue_notices=issue_notices,
        )
        return
    print(f"Findings  {start[:10]} → {end[:10] if isinstance(end, str) else end}")
    if issue_notices:
        print("New warnings on unchanged findings")
        for notice in issue_notices:
            print(
                f"  {notice['task']}  /  {notice['issue']} [{notice['kind']} / {notice['status']}]  {notice['impact']}"
            )
    if not details:
        print("No changes to recorded findings.")
        return
    print(" · ".join(f"{count} {kind}" for kind, count in kinds.items()))
    if kinds["updated"]:
        print(f"  Conclusions changed  {counts['conclusion']}")
        other = [f"{k.capitalize()}  {n}" for k, n in counts.items() if k != "conclusion" and n]
        if other:
            print("  " + " · ".join(other))
    print()
    print("\n".join(details))


def evidence(snapshot: Snapshot, scope: str, *, as_json: bool) -> None:
    """Include cross-epic findings linked by a question, counting each task once."""
    if not scope:
        keys = set(snapshot.tasks)
    elif scope in snapshot.tasks:
        keys = {scope}
    else:
        epics = [e for e in snapshot.epics if e.id == scope]
        questions = [q for e in snapshot.epics for q in e.questions if e.id == scope or q.id == scope]
        if not epics and not questions:
            raise ValueError(f"unknown epic, question or task {scope!r}")
        keys = {t.id for e in epics for t in e.tasks} | {key for q in questions for key in q.tasks}
    results = [snapshot.tasks[k] for k in sorted(keys) if current(snapshot.tasks[k])]
    reviewed = [
        t for t in results if t.maturity and t.maturity.origin == "real" and t.maturity.review == "human_reviewed"
    ]
    held_out = sum(1 for t in reviewed if t.maturity and t.maturity.split == "held_out")
    if as_json:
        project_json.emit(
            "evidence",
            scope=scope or None,
            total=len(results),
            unclassified=sum(t.maturity is None for t in results),
            real_human_reviewed=len(reviewed),
            real_human_reviewed_held_out=held_out,
            findings=[record(snapshot, t) for t in results],
        )
        return
    print(f"Evidence  {scope or 'all'} / current findings  {len(results)}")
    print(f"Human-reviewed real data  {len(reviewed)} / held-out subset  {held_out}")
    groups: dict[str, list[str]] = {}
    for task in results:
        groups.setdefault(maturity(task), []).append(task.id)
    for label, ids in sorted(groups.items(), key=lambda pair: pair[0].lower()):
        print(f"  {label}  ({len(ids)})")
        print(fill(", ".join(ids), width=105, initial_indent="    ", subsequent_indent="    ", break_on_hyphens=False))
    if results:
        print("Findings can share a sample. Inspect the basis and limits with 'grant findings <task>'.")
