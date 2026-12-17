"""Stable JSON fields shared by the read-only tracker views."""

import json

from grant.project_records import Epic, Snapshot, Task


def emit(command: str, **fields: object) -> None:
    # Serialize completely before writing so failures cannot leave partial JSON on stdout.
    print(json.dumps({"schema_version": 1, "command": command, **fields}, ensure_ascii=False, sort_keys=True))


def epic_record(epic: Epic, *, include_questions: bool = False) -> dict[str, object]:
    return epic.model_dump(
        mode="json", exclude={"tasks", "decisions"} if include_questions else {"tasks", "decisions", "questions"}
    )


def task_ref(snapshot: Snapshot, key: str) -> dict[str, object]:
    task = snapshot.tasks[key]
    owner = snapshot.owners[key]
    return {
        "id": key,
        "title": task.title,
        "lane": task.lane,
        "epic": owner.id,
        "epic_state": owner.state,
        "status": task.status,
        "state": owner.task_state(task, snapshot.tasks),
    }


def task_record(snapshot: Snapshot, key: str) -> dict[str, object] | None:
    if key not in snapshot.tasks:
        return None
    task = snapshot.tasks[key]
    record = task.model_dump(mode="json")
    if task.status != "done":
        record.update(conclusion=None, basis=None, limits=None, maturity=None)
    return {
        **record,
        **task_ref(snapshot, key),
        "awaiting_revalidation": bool(task.conclusion and task.status != "done"),
        "blocked_by": task.blockers(snapshot.tasks),
    }


def external(snapshot: Snapshot, task: Task) -> list[dict[str, object]]:
    return [
        {"task": task_ref(snapshot, task.id), **item.model_dump(mode="json")} for item in task.external_dependencies
    ]
