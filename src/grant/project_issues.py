"""Surface evidence-backed limitations independently of task readiness."""

from collections.abc import Iterator
from typing import NamedTuple

from grant import project_json
from grant.project_records import Issue, Snapshot


def new_warnings(before: Snapshot, after: Snapshot, task: str) -> Iterator[dict[str, str]]:
    """Explain newly applicable limitations on a finding that otherwise stayed the same."""
    for issue in after.linked_issues(task):
        prior = before.issues.get(issue.id)
        if prior is None:
            reason = "added"
        elif prior.tasks.get(task) != "limits":
            reason = "linked"
        elif prior.status == "resolved" or (prior.status != "open" and issue.status == "open"):
            reason = "reopened"
        else:
            continue
        yield {"task": task, "issue": issue.id, "kind": reason, "status": issue.status, "impact": issue.impact}


def warnings(issues: list[Issue], indent: str = "    ") -> None:
    for issue in issues:
        print(f"{indent}Issue  {issue.id} [{issue.status}]  {issue.impact}")


def show(snapshot: Snapshot, scope: str, *, detail: bool, include_resolved: bool, as_json: bool) -> None:
    if detail:
        if scope not in snapshot.issues:
            raise ValueError(f"unknown issue {scope!r}")
        issue = snapshot.issues[scope]
        if as_json:
            project_json.emit("issue", issue=issue.model_dump())
            return
        print(f"{issue.id} [{issue.status} / {issue.kind}]  {issue.title}")
        if issue.affects:
            print(f"  Affects  {', '.join(issue.affects)}")
        for key, role in issue.tasks.items():
            print(f"  {role.replace('_', ' ').capitalize()}  {key}")
        print(f"  Observed  {issue.observation}")
        if issue.extent:
            print(f"  Extent  {issue.extent}")
        print(f"  Impact  {issue.impact}")
        for link in issue.evidence:
            print(f"  Evidence  {link}")
        if issue.diagnosis:
            print(f"  Diagnosis  {issue.diagnosis}")
            for link in issue.diagnosis_evidence or []:
                print(f"  Diagnosis evidence  {link}")
        if issue.mitigation:
            print(f"  Mitigation  {issue.mitigation}")
        if issue.rationale:
            print(f"  Accepted because  {issue.rationale}")
        if issue.resolution:
            print(f"  Resolution  {issue.resolution}")
        for link in issue.verification or []:
            print(f"  Verification  {link}")
        return

    issues = snapshot.linked_issues(scope, include_resolved=include_resolved, all_roles=True)
    if as_json:
        project_json.emit(
            "issues", scope=scope or None, include_resolved=include_resolved, issues=[i.model_dump() for i in issues]
        )
        return
    if not issues:
        print("No matching issues." if include_resolved else "No unresolved issues.")
        return
    for issue in issues:
        print(f"{issue.id} [{issue.status} / {issue.kind}]  {issue.title}")
        prefix = f"{', '.join(issue.affects)}  /  " if issue.affects else ""
        print(f"  {prefix}{issue.impact}")
        if scope in issue.tasks:
            print(f"  {issue.tasks[scope].replace('_', ' ').capitalize()}  {scope}")
    print("Inspect evidence with 'grant issue <id>'.")


class Change(NamedTuple):
    id: str
    before: Issue | None
    after: Issue | None

    def record(self) -> dict[str, object]:
        return {
            "id": self.id,
            "before": self.before.model_dump() if self.before else None,
            "after": self.after.model_dump() if self.after else None,
        }

    def describe(self) -> str:
        old, new = self.before, self.after
        if not new:
            return f"{self.id}  removed"
        if not old:
            return f"{self.id}  added [{new.status}]  {new.title}"
        if old.status != new.status:
            reopened = "reopened " if old.status == "resolved" else ""
            return f"{self.id}  {reopened}{old.status} → {new.status}  {new.title}"
        fields = ", ".join(k for k in Issue.model_fields if getattr(old, k) != getattr(new, k))
        return f"{self.id} [{new.status}]  changed {fields}"


def changes(before: Snapshot, after: Snapshot) -> Iterator[Change]:
    for key in sorted(before.issues.keys() | after.issues.keys()):
        old, new = before.issues.get(key), after.issues.get(key)
        if old != new:
            yield Change(key, old, new)
