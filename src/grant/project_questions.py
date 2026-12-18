"""Connect research questions to current results and the work needed to test them."""

from collections import deque
from dataclasses import dataclass, field

from grant import project_findings, project_issues, project_json
from grant.project_records import Epic, Question, Snapshot, Task


@dataclass
class View:
    epic: Epic
    question: Question
    findings: list[tuple[str, Task]] = field(default_factory=list)
    experiments: list[str] = field(default_factory=list)
    unavailable: list[str] = field(default_factory=list)

    def record(self, snapshot: Snapshot) -> dict[str, object]:
        return {
            **self.question.model_dump(exclude={"tasks"}),
            "epic": self.epic.id,
            "epic_state": self.epic.state,
            "scope": self.epic.scope,
            "roadmap": self.epic.roadmap,
            "focus": self.epic.focus,
            "pause_reason": self.epic.pause_reason,
            "findings": [
                {"relation": relation, **project_findings.record(snapshot, task)} for relation, task in self.findings
            ],
            "issues": [i.id for i in snapshot.linked_issues(self.question.id)],
            "decisions": snapshot.linked_decisions(self.question.id),
            "experiments": self.experiments,
            "unavailable": self.unavailable,
        }


def select(snapshot: Snapshot, scope: str) -> list[View]:
    views: list[View] = []
    for epic in sorted(snapshot.epics, key=lambda e: (not e.focus, e.id)):
        for question in epic.questions:
            if scope and scope not in (epic.id, question.id):
                continue
            view = View(epic, question)
            for key, role in question.tasks.items():
                task = snapshot.tasks[key]
                if project_findings.current(task):
                    # An experiment can finish with any outcome. Only its author can classify it.
                    view.findings.append(("context" if role == "experiment" else role, task))
                elif role == "experiment" and task.status != "done":
                    view.experiments.append(key)
                else:
                    view.unavailable.append(key)
            views.append(view)
    if scope and not views and not any(e.id == scope for e in snapshot.epics):
        raise ValueError(f"unknown epic or question {scope!r}")
    return views


def work(snapshot: Snapshot, views: list[View]) -> list[Task]:
    """Follow outstanding prerequisites once across all selected experiments and reopened studies."""
    pending = deque(key for view in views for key in (*view.experiments, *view.unavailable))
    seen: dict[str, Task] = {}
    while pending:
        key = pending.popleft()
        if key in seen:
            continue
        task = snapshot.tasks[key]
        seen[key] = task
        pending.extend(task.blockers(snapshot.tasks))
    return list(seen.values())


def show(snapshot: Snapshot, scope: str, *, as_json: bool) -> None:
    views = select(snapshot, scope)
    tasks = work(snapshot, views)
    if as_json:
        project_json.emit(
            "question",
            scope=scope or None,
            questions=[v.record(snapshot) for v in views],
            tasks=[project_json.task_record(snapshot, t.id) for t in tasks],
        )
        return
    if not views:
        print("No research questions recorded.")
        return
    previous = None
    for view in views:
        epic, question = view.epic, view.question
        if epic.id != previous:
            if previous:
                print()
            print(f"{epic.id} [{epic.state}{', focus' if epic.focus else ''}]  {epic.scope}")
            print(f"  {epic.roadmap}")
            if epic.pause_reason:
                print(f"  Paused  {epic.pause_reason}")
            previous = epic.id
        print(f"\n  {question.id}  {question.prompt}")
        if snapshot.linked_decisions(question.id):
            print(f"    Choices  grant decisions {question.id}")
        project_issues.warnings(snapshot.linked_issues(question.id))
        if question.hypothesis:
            print(f"    Hypothesis  {question.hypothesis}")
        for relation, task in view.findings:
            print(f"    {relation.capitalize()}  {task.id}  {task.conclusion}")
            print(f"      Maturity  {project_findings.maturity(task)}")
            print(f"      Basis   {task.basis or 'Unspecified'}")
            print(f"      Limits  {task.limits or 'Unspecified'}")
            print(f"      See     {project_findings.source(task)}")
        if not view.findings:
            print("    No current findings linked.")
        for key in view.unavailable:
            print(f"    {key}  {project_findings.unavailable(snapshot.tasks[key])}")
        for unknown in question.unknowns:
            print(f"    Unknown  {unknown}")
        for key in view.experiments:
            stale = " / awaiting revalidation" if snapshot.tasks[key].conclusion else ""
            print(f"    Experiment  {key} [{snapshot.state(key)}]{stale}")
    if tasks:
        print("\nLinked work and prerequisites")
    for task in tasks:
        owner = snapshot.owners[task.id]
        print(f"  {task.id} [{snapshot.state(task.id)}]  {task.title}")
        if blockers := task.blockers(snapshot.tasks):
            print(f"    Waiting for  {', '.join(blockers)}")
        if owner.pause_reason:
            print(f"    Paused  {owner.pause_reason}")
        if task.progress:
            print(f"    Progress  {task.progress}")
            print(f"    Next{' on resumption' if owner.state == 'paused' else ''}  {task.next_step}")
        for item in task.external_dependencies:
            print(f"    External  {item.summary()}")
    if scope:
        print(f"\nCheck review status and held-out coverage with 'grant evidence {scope}'.")
    else:
        print("\nCheck review status and held-out coverage across the project with 'grant evidence'.")
