"""Show what an open PR declares separately from branch and description matches."""

import subprocess
from collections import defaultdict
from collections.abc import Iterator
from functools import cached_property
from itertools import groupby
from pathlib import Path
from typing import Literal

from markdown_it.token import Token
from pydantic import BaseModel, Field, TypeAdapter

from grant import check_docs, project_json
from grant.project_records import Snapshot

Role = Literal["completes", "follow_up", "conflict", "branch", "mention"]
DECLARATIONS: dict[str, Role] = {"completes:": "completes", "follow-up:": "follow_up"}
LIMIT = 50


def declarations(tokens: list[Token]) -> Iterator[tuple[str, Role]]:
    """Accept an entire labeled line of comma-separated code spans. Never infer scope from prose."""
    for newline, group in groupby(tokens, lambda t: t.type in ("softbreak", "hardbreak")):
        if newline:
            continue
        line = list(group)
        if line[0].type != "text" or len(line) % 2:
            continue
        role = DECLARATIONS.get(line[0].content.strip().lower())
        if not role or any(t.type != "text" or t.content.strip() != "," for t in line[2::2]):
            continue
        if all(t.type == "code_inline" for t in line[1::2]):
            for token in line[1::2]:
                yield token.content, role


class PullRequest(BaseModel):
    number: int
    title: str
    body: str
    url: str
    branch: str = Field(alias="headRefName")
    draft: bool = Field(alias="isDraft")

    @property
    def suffix(self) -> str:
        return self.branch.rsplit("/", 1)[-1]

    @cached_property
    def references(self) -> dict[str, Role]:
        roles: dict[str, Role] = {self.suffix: "branch"}
        blocks = check_docs.MARKDOWN.parse(self.body)
        quotes = 0
        for index, block in enumerate(blocks):
            if block.tag == "blockquote":
                quotes += block.nesting
            if block.type != "inline" or not block.children:
                continue
            for token in block.children:
                if token.type == "code_inline":
                    _ = roles.setdefault(token.content, "mention")
            if quotes or blocks[index - 1].type != "paragraph_open":
                continue
            for key, role in declarations(block.children):
                previous = roles[key]
                roles[key] = role if previous in ("branch", "mention", role) else "conflict"
        return roles

    def record(self, snapshot: Snapshot) -> dict[str, object]:
        # Preserve the original branch and mention lists for version 1 readers.
        known = self.references.keys() & snapshot.tasks.keys()
        return {
            **self.model_dump(exclude={"body"}),
            "branch_task": project_json.task_ref(snapshot, self.suffix) if self.suffix in known else None,
            "mentions": [project_json.task_ref(snapshot, k) for k in sorted(known - {self.suffix})],
            "scope": {k: self.references[k] for k in known if self.references[k] not in ("branch", "mention")},
        }


def open_prs(root: Path) -> list[PullRequest]:
    result = subprocess.run(
        [
            "gh",
            "pr",
            "list",
            "--state",
            "open",
            "--limit",
            str(LIMIT + 1),
            "--json",
            "number,title,body,url,headRefName,isDraft",
        ],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=20,
    )
    if result.returncode:
        raise ValueError(f"GitHub check failed: {result.stderr.strip()}")
    return TypeAdapter(list[PullRequest]).validate_json(result.stdout)


def hint(prs: list[PullRequest], key: str) -> str:
    labels: dict[Role, str] = {
        "completes": "In scope for PR",
        "follow_up": "Follow-up to PR",
        "conflict": "Conflicting scope in PR",
        "branch": "Check PR",
        "mention": "Mentioned in PR",
    }
    groups: defaultdict[Role, list[str]] = defaultdict(list)
    for pr in prs[:LIMIT]:
        if role := pr.references.get(key):
            groups[role].append(f"#{pr.number}")
    return "".join(
        f"{labels[role]} {', '.join(numbers)}{' first' if role == 'branch' else ''} / "
        for role, numbers in groups.items()
    )


def show(prs: list[PullRequest], snapshot: Snapshot) -> None:
    print("\nOpen PRs (possible overlap, task states from this checkout)")
    for pr in prs[:LIMIT]:
        draft = " draft" if pr.draft else ""
        link = ""
        if pr.suffix in snapshot.tasks and pr.references[pr.suffix] == "branch":
            link = f" [{pr.suffix}, {snapshot.state(pr.suffix)}]"
        print(f"  #{pr.number}{draft}{link} {' '.join(pr.title.split())}")
        print(f"    {pr.url}")
        groups: defaultdict[Role, list[str]] = defaultdict(list)
        for key in sorted(pr.references.keys() & snapshot.tasks.keys()):
            groups[pr.references[key]].append(f"{key} [{snapshot.state(key)}]")
        for role, label in (
            ("completes", "Completes on merge"),
            ("follow_up", "Follow-up"),
            ("conflict", "Conflicting scope"),
            ("mention", "Description mentions"),
        ):
            if role in groups:
                print(f"    {label}  {', '.join(groups[role])}")
    if not prs:
        print("  None.")
    if len(prs) > LIMIT:
        print("  Partial list. Check GitHub for additional PRs.")
