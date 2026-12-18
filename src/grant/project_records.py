"""Typed tracker records shared by the project views."""

from dataclasses import dataclass, field
from functools import cached_property
from typing import Annotated, ClassVar, Literal, get_args, override
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Lane = Literal["research", "design", "implementation", "evaluation", "tooling"]
LANES: tuple[Lane, ...] = get_args(Lane)
Role = Literal["spec", "findings", "code", "tests", "verification", "report", "usage", "data"]
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]
Links = Annotated[list[str], Field(min_length=1)]


class Checkout(BaseModel):
    branch: str
    commit: str | None
    dirty: bool

    @override
    def __str__(self) -> str:
        suffix = " + tracked changes" if self.dirty else ""
        return f"{self.branch} @ {self.commit[:10] if self.commit else '(initial)'}{suffix}"


class TrackerModel(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(
        extra="forbid", strict=True, str_strip_whitespace=True, str_min_length=1
    )


class ExternalDependency(TrackerModel):
    kind: Literal["review", "decision", "data", "access", "infrastructure", "external"]
    description: str
    action: str

    def summary(self) -> str:
        return f"[{self.kind}] {self.description}  Action  {self.action}"


class Record(TrackerModel):
    id: Identifier


class Maturity(TrackerModel):
    """Describe the sample used for one result. These dimensions vary independently."""

    origin: Literal["real", "synthetic", "mixed"]
    review: Literal["unreviewed", "hand_labeled", "human_reviewed", "mixed", "unspecified"] = "unspecified"
    split: Literal["development", "held_out", "mixed", "unspecified"] = "unspecified"

    def summary(self) -> str:
        review = "review unspecified" if self.review == "unspecified" else self.review.replace("_", "-")
        split = "split unspecified" if self.split == "unspecified" else self.split.replace("_", "-")
        return f"{self.origin} / {review} / {split}"


class Task(Record):
    title: str
    lane: Lane
    status: Literal["planned", "in_progress", "done"]
    depends_on: list[Identifier]
    external_dependencies: list[ExternalDependency] = Field(default_factory=list)
    acceptance: Annotated[list[str], Field(min_length=1)]
    evidence: dict[Role, Links] = Field(default_factory=dict)
    progress: str | None = None
    next_step: str | None = None
    conclusion: str | None = None
    basis: str | None = None
    limits: str | None = None
    maturity: Maturity | None = None
    no_contract: str | None = None

    def blockers(self, tasks: dict[str, "Task"]) -> list[str]:
        return [key for key in self.depends_on if key in tasks and tasks[key].status != "done"]

    def validation_errors(self) -> list[str]:
        errors: list[str] = []
        if len(self.depends_on) != len(set(self.depends_on)):
            errors.append("depends_on: repeated prerequisite")
        for i, item in enumerate(self.external_dependencies):
            if item in self.external_dependencies[:i]:
                errors.append(f"external_dependencies.{i}: repeated condition")
        if self.status == "done" and self.external_dependencies:
            errors.append("external_dependencies: resolve outstanding conditions before marking work done")
        if (self.maturity or self.basis or self.limits) and not (self.conclusion and self.basis and self.limits):
            field = "maturity" if self.maturity else "evidence"
            errors.append(f"{field}: provide conclusion, basis and limits together when describing the evidence")
        if self.no_contract and (self.lane != "implementation" or "spec" in self.evidence):
            errors.append("no_contract: only applies to implementation work without a spec")
        if self.progress or self.next_step:
            if self.status != "in_progress":
                errors.append("progress and next_step only apply to in_progress work")
            if not (self.progress and self.next_step and self.evidence):
                errors.append("provide progress, next_step and supporting evidence together")
        if self.status != "done":
            return errors
        required = {
            "research": ["findings"],
            "design": ["spec"],
            "implementation": ["code"] if self.no_contract else ["code", "spec"],
            "evaluation": ["report"],
            "tooling": ["code", "usage"],
        }
        for role in required[self.lane]:
            if role not in self.evidence:
                errors.append(f"evidence.{role}: required for completed {self.lane} work")
        if self.lane in ("implementation", "tooling") and not ({"tests", "verification"} & self.evidence.keys()):
            errors.append("evidence: provide tests or documented verification")
        if self.lane == "evaluation" and not self.conclusion:
            errors.append("conclusion: summarize the evaluation result")
        return errors


class Issue(Record):
    title: str
    kind: Literal["implementation", "model", "evaluation", "data", "design"]
    status: Literal["open", "diagnosed", "mitigated", "accepted", "resolved"]
    affects: Annotated[list[Identifier], Field(min_length=1)]
    tasks: dict[Identifier, Literal["limits", "observed_in", "mitigated_by"]] = Field(default_factory=dict)
    observation: str
    impact: str
    evidence: Links
    diagnosis: str | None = None
    mitigation: str | None = None
    rationale: str | None = None
    resolution: str | None = None
    verification: Links | None = None

    def matches(self, keys: set[str], *, all_roles: bool) -> bool:
        return not keys.isdisjoint(self.affects) or any(
            key in keys and (all_roles or role == "limits") for key, role in self.tasks.items()
        )

    def validation_errors(self) -> list[str]:
        errors: list[str] = []
        if self.status == "diagnosed" and not self.diagnosis:
            errors.append("diagnosis: required for diagnosed issues")
        if self.status == "open" and self.diagnosis:
            errors.append("diagnosis: use diagnosed once the cause is known")
        for name, status in (
            ("mitigation", "mitigated"),
            ("rationale", "accepted"),
            ("resolution", "resolved"),
            ("verification", "resolved"),
        ):
            if self.status == status and not getattr(self, name):
                errors.append(f"{name}: required for {status} issues")
            elif self.status != status and getattr(self, name):
                errors.append(f"{name}: only applies to {status} issues")
        return errors


class Question(Record):
    prompt: str
    hypothesis: str | None = None
    unknowns: list[str] = Field(default_factory=list)
    tasks: dict[Identifier, Literal["supports", "challenges", "context", "experiment"]] = Field(default_factory=dict)


class Decision(Record):
    status: Literal["proposed", "accepted", "deferred", "rejected"]
    choice: str
    rationale: str
    alternatives: list[str] = Field(default_factory=list)
    revisit: str
    source: str
    questions: list[Identifier] = Field(default_factory=list)
    tasks: dict[Identifier, Literal["related", "evidence", "review_after"]] = Field(default_factory=dict)


class Epic(Record):
    capability: str
    scope: str
    roadmap: str
    state: Literal["planned", "active", "paused", "completed"]
    focus: bool = False
    pause_reason: str | None = None
    questions: list[Question] = Field(default_factory=list)
    decisions: list[Decision] = Field(default_factory=list)
    tasks: list[Task] = Field(default_factory=list)

    @property
    def section(self) -> str:
        return unquote(urlsplit(self.roadmap).fragment)

    def task_state(self, task: Task, tasks: dict[str, Task]) -> str:
        if self.state == "paused" and task.status != "done":
            return "paused"
        if task.status == "planned":
            return "blocked" if task.external_dependencies or task.blockers(tasks) else "ready"
        return task.status


@dataclass
class Snapshot:
    epics: list[Epic]
    issues: dict[str, Issue] = field(default_factory=dict)

    @cached_property
    def tasks(self) -> dict[str, Task]:
        return {t.id: t for e in self.epics for t in e.tasks}

    @cached_property
    def owners(self) -> dict[str, Epic]:
        return {t.id: e for e in self.epics for t in e.tasks}

    @cached_property
    def decisions(self) -> dict[str, tuple[Epic, Decision]]:
        return {d.id: (e, d) for e in self.epics for d in e.decisions}

    def linked_decisions(self, key: str) -> list[str]:
        return [d.id for _, d in self.decisions.values() if key in d.tasks or key in d.questions]

    @cached_property
    def issue_scopes(self) -> dict[str, set[str]]:
        """Roll links up to questions and epics without tagging unrelated findings."""
        scopes = {key: {key} for key in self.tasks}
        for epic in self.epics:
            keys = {epic.id, *(t.id for t in epic.tasks)}
            for question in epic.questions:
                scopes[question.id] = {question.id, *question.tasks}
                keys.update(scopes[question.id])
            scopes[epic.id] = keys
        return scopes

    def linked_issues(self, scope: str = "", *, include_resolved: bool = False, all_roles: bool = False) -> list[Issue]:
        if scope and scope not in self.issue_scopes:
            raise ValueError(f"unknown epic, question or task {scope!r}")
        return [
            issue
            for issue in self.issues.values()
            if (include_resolved or issue.status != "resolved")
            and (not scope or issue.matches(self.issue_scopes[scope], all_roles=all_roles))
        ]

    @property
    def focus(self) -> Epic | None:
        return next((e for e in self.epics if e.focus), None)

    def state(self, key: str) -> str:
        if key not in self.tasks:
            return "absent"
        owner = self.owners[key]
        state = owner.task_state(self.tasks[key], self.tasks)
        if state == "ready" and owner.state == "planned":
            return "ready in planned epic"
        return state
