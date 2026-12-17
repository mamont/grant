"""Advisory follow-ups for valid project records, including net changes to handoff notes."""

from collections.abc import Iterator
from dataclasses import asdict, dataclass

from grant import project_decisions, project_json
from grant.project_records import Checkout, Snapshot, Task


@dataclass(frozen=True)
class Notice:
    kind: str
    epic: str | None
    task: str | None
    message: str
    action: str
    prerequisite: str | None = None
    decision: str | None = None


def follow_up(task: Task, epic: str, before: Snapshot | None) -> Iterator[Notice]:
    """Compare work by ID, even when a sibling task or the epic's scope changed."""
    doing = task.status == "in_progress"
    if doing and not task.progress:
        yield Notice(
            "missing_progress",
            epic,
            task.id,
            "Work is in progress without a handoff.",
            "Record progress, the next step and supporting evidence.",
        )
    if before is None or task.id not in before.tasks:
        return
    old = before.tasks[task.id]
    owner = before.owners[task.id]
    if owner.state != "active" or owner.id != epic or old.status != task.status:
        return
    unchanged = [item for item in task.external_dependencies if item in old.external_dependencies]
    if unchanged:
        yield Notice(
            "unchanged_external",
            epic,
            task.id,
            "Same external condition at both revisions. " + " ".join(item.description for item in unchanged),
            "Confirm this is still needed. " + " ".join(item.action for item in unchanged),
        )
    elif doing and task.next_step and (task.progress, task.next_step) == (old.progress, old.next_step):
        message = "Progress and next step match the baseline."
        action = "Confirm the next step. " + task.next_step
        if task.external_dependencies:
            message += " " + " ".join(item.description for item in task.external_dependencies)
            action = " ".join(item.action for item in task.external_dependencies)
        yield Notice("unchanged_progress", epic, task.id, message, action)


def notices(snapshot: Snapshot, before: Snapshot | None) -> Iterator[Notice]:
    active = [e for e in snapshot.epics if e.state == "active"]
    if active and not snapshot.focus:
        yield Notice(
            "missing_focus",
            None,
            None,
            "Active epics have no primary focus.",
            "Choose a primary epic if one question takes priority.",
        )
    for owner, decision in snapshot.decisions.values():
        for key, reason in project_decisions.review_reasons(snapshot, decision).items():
            message = "Review task completed." if reason == "review_after_done" else "Decision evidence unavailable."
            yield Notice(
                "decision_review",
                owner.id,
                key,
                f"{key}  {message}",
                f"Check 'grant decisions {decision.id}'. {decision.revisit}",
                decision=decision.id,
            )
    # A study cited by several questions needs a single follow-up, even across epics.
    cited = {key for e in active for q in e.questions for key in q.tasks}
    for epic in active:
        if all(t.status == "done" for t in epic.tasks):
            yield Notice(
                "no_open_work",
                epic.id,
                None,
                "All tracked tasks are done." if epic.tasks else "No tasks are tracked.",
                "Define the next task or review whether this scope should stay active.",
            )
        for task in epic.tasks:
            yield from follow_up(task, epic.id, before)
            for key in task.blockers(snapshot.tasks):
                owner = snapshot.owners[key]
                if owner.state != "active":
                    yield Notice(
                        "inactive_prerequisite",
                        epic.id,
                        task.id,
                        f"Waiting on {key} in {owner.state} epic {owner.id}.",
                        f"Check 'grant deps {task.id}' and review the priority of {owner.id}.",
                        prerequisite=key,
                    )

    for key, task in snapshot.tasks.items():
        owner = snapshot.owners[key]
        if owner.state != "active" and key not in cited:
            continue
        if task.status != "done" and task.conclusion:
            yield Notice(
                "awaiting_revalidation",
                owner.id,
                key,
                "The previous conclusion is withdrawn.",
                "Check the evidence and revalidate the result before relying on it.",
            )
        if task.status != "done" or (task.lane not in ("research", "evaluation") and key not in cited):
            continue
        if not task.conclusion:
            yield Notice(
                "missing_conclusion",
                owner.id,
                key,
                "Completed work has no recorded conclusion.",
                f"Check 'grant show {key}' and summarize the result, including negative outcomes.",
            )
        elif not task.basis:
            yield Notice(
                "missing_basis",
                owner.id,
                key,
                "The finding lacks a basis and limits.",
                f"Check 'grant findings {key}' and describe the sample, method and remaining uncertainty.",
            )


def focus_tasks(snapshot: Snapshot) -> set[str]:
    """Include indirect unfinished prerequisites as well as findings from other epics."""
    focus = snapshot.focus
    if not focus:
        return set()
    keys = {key for q in focus.questions for key in q.tasks}
    pending = [task.id for task in focus.tasks]
    seen: set[str] = set()
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        if snapshot.owners[key].state == "active":
            pending.extend(snapshot.tasks[key].blockers(snapshot.tasks))
    return keys | seen


def show(
    snapshot: Snapshot,
    current: Checkout,
    revision: str,
    base: str | None,
    before: Snapshot | None,
    skipped: str | None,
    *,
    as_json: bool,
) -> None:
    focus = snapshot.focus
    priority = focus_tasks(snapshot)

    def affects_focus(item: Notice) -> bool:
        return bool(focus and (item.epic == focus.id or item.task in priority))

    items = sorted(
        notices(snapshot, before), key=lambda item: (not affects_focus(item), item.epic or "", item.task or "")
    )
    if as_json:
        project_json.emit(
            "health",
            checkout=current.model_dump(),
            revision=revision,
            base=base,
            comparison_skipped=skipped,
            focus=focus.id if focus else None,
            notices=[{**asdict(n), "affects_focus": affects_focus(n)} for n in items],
        )
        return
    print(f"Project health  {current}")
    if base:
        print(f"Compared with {revision} ({base[:10]}). Matching records can still reflect ongoing work.")
    else:
        print(f"History comparison skipped for {revision}. {skipped}")
    print(f"Advisories  {len(items)}" if items else "No advisories for the checks run.")
    for item in items:
        label = " / ".join(part for part in (item.epic, item.decision or item.task) if part) or "project"
        prefix = f"[focus {focus.id}] " if focus and affects_focus(item) else ""
        print(f"  {prefix}{label}  {item.message}")
        print(f"    {item.action}")
