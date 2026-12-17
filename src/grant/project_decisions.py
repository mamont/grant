"""Read project choices independently of task readiness and research outcomes."""

from typing import TypedDict

from grant import project_findings, project_json
from grant.project_records import Decision, Epic, Snapshot


def review_reasons(snapshot: Snapshot, decision: Decision) -> dict[str, str]:
    reasons: dict[str, str] = {}
    for key, role in decision.tasks.items():
        task = snapshot.tasks[key]
        if role == "evidence" and not project_findings.current(task):
            reasons[key] = "awaiting_revalidation" if task.conclusion else "no_conclusion"
        elif role == "review_after" and task.status == "done":
            reasons[key] = "review_after_done"
    return reasons


def record(epic: Epic, decision: Decision) -> dict[str, object]:
    return {"epic": epic.id, **decision.model_dump(mode="json")}


def show(snapshot: Snapshot, scope: str, *, as_json: bool) -> None:
    known = (
        scope in snapshot.tasks
        or scope in snapshot.decisions
        or any(scope == e.id or any(q.id == scope for q in e.questions) for e in snapshot.epics)
    )
    if scope and not known:
        raise ValueError(f"unknown decision, epic, question or task {scope!r}")
    selected = [
        (e, d)
        for e, d in snapshot.decisions.values()
        if not scope or scope in (e.id, d.id) or scope in d.questions or scope in d.tasks
    ]
    selected.sort(key=lambda pair: (not pair[0].focus, pair[0].id, pair[1].id))
    if as_json:
        keys = sorted({key for _, decision in selected for key in decision.tasks})
        project_json.emit(
            "decisions",
            scope=scope or None,
            decisions=[
                {
                    **record(e, d),
                    "epic_state": e.state,
                    "focus": e.focus,
                    "review_reasons": review_reasons(snapshot, d),
                }
                for e, d in selected
            ],
            tasks=[project_json.task_record(snapshot, key) for key in keys],
        )
        return
    if not selected:
        print("No decisions recorded for this selection.")
    for i, (epic, decision) in enumerate(selected):
        if i:
            print()
        print(f"{decision.id} [{decision.status}]  {epic.id}{' (focus)' if epic.focus else ''}")
        print(f"  Choice   {decision.choice}")
        print(f"  Why      {decision.rationale}")
        for alternative in decision.alternatives:
            print(f"  Alternative  {alternative}")
        print(f"  Revisit  {decision.revisit}")
        print(f"  Source   {decision.source}")
        if decision.questions:
            print(f"  Questions  {', '.join(decision.questions)}")
        reasons = review_reasons(snapshot, decision)
        for key, role in decision.tasks.items():
            task = snapshot.tasks[key]
            label = {"related": "Related", "evidence": "Evidence", "review_after": "Review after"}[role]
            print(f"  {label}  {key} [{snapshot.state(key)}]")
            if key in reasons:
                reason = "Checkpoint reached." if role == "review_after" else project_findings.unavailable(task)
                print(f"    Review due  {reason}")
            elif role == "evidence":
                print(f"    {task.conclusion}  [{project_findings.maturity(task)}]")
                print(f"    See  {project_findings.source(task)}")


class Change(TypedDict):
    id: str
    before: dict[str, object] | None
    after: dict[str, object] | None


def changes(before: Snapshot, after: Snapshot) -> list[Change]:
    """Compare authored decisions. The task diff already accounts for changes in their evidence."""
    result: list[Change] = []
    for key in sorted(before.decisions.keys() | after.decisions.keys()):
        old = record(*before.decisions[key]) if key in before.decisions else None
        new = record(*after.decisions[key]) if key in after.decisions else None
        if old != new:
            result.append({"id": key, "before": old, "after": new})
    return result


def describe_change(change: Change) -> str:
    key, old, new = change["id"], change["before"], change["after"]
    if not new:
        return f"{key}  removed"
    if not old:
        return f"{key}  added [{new['status']}]  {new['choice']}"
    if old["status"] != new["status"]:
        return f"{key}  {old['status']} → {new['status']}  {new['choice']}"
    fields = ", ".join(field for field in new if old[field] != new[field])
    return f"{key} [{new['status']}]  changed {fields}"
