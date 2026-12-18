"""Browse design documents and the records that cite them."""

import argparse
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

from grant import check_docs, project_json
from grant.project_records import Snapshot


def arguments(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="action", required=True)
    _ = actions.add_parser("check", help="check links, index coverage and proposal metadata")
    for action, help_text, operand in (
        ("list", "list design specs", ""),
        ("proposals", "list declared proposals and their destinations", ""),
        ("show", "show a spec and its related work", "spec"),
        ("changes", "list Markdown changes since a local revision", "revision"),
    ):
        command = actions.add_parser(action, help=help_text, allow_abbrev=False)
        if operand:
            _ = command.add_argument("value", metavar=operand)
        _ = command.add_argument("--json", action="store_true", dest="as_json")


def changes(root: Path, revision: str, as_json: bool) -> int:
    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=root, stderr=subprocess.PIPE).decode()

    try:
        base = git("rev-parse", "--verify", "--end-of-options", revision + "^{commit}").strip()
        diff = git("diff", "--no-ext-diff", "--no-renames", "--name-status", "-z", base, "--", "*.md")
        untracked = git("ls-files", "--others", "--exclude-standard", "-z", "--", "*.md")
    except subprocess.CalledProcessError:
        print(f"Cannot compare documentation at {revision!r}. Check the local revision.", file=sys.stderr)
        return 1
    fields = iter(diff.split("\0")[:-1])
    paths = {path: kind for kind, path in zip(fields, fields, strict=True)}
    paths.update(dict.fromkeys(filter(None, untracked.split("\0")), "?"))
    rows = [{"path": name, "status": paths[name]} for name in sorted(paths)]
    if as_json:
        project_json.emit("docs", mode="changes", base=base, changes=rows)
    elif not rows:
        print("No Markdown changes.")
    else:
        for item in rows:
            print(f"{item['status']}  {item['path']}")
    return 0


def title(page: check_docs.Page) -> str:
    return next((h.title for h in page.headings.values() if h.level == 1), "")


def browse(
    pages: dict[Path, check_docs.Page],
    specs: set[Path],
    folder: Path,
    action: str,
    value: str,
    as_json: bool,
    snapshot: Snapshot | None = None,
) -> int:
    proposals, errors = check_docs.proposals(pages, specs, folder)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    if action == "list":
        inline = {str(p.path): p.status for p in proposals if p.path in specs}
        records = [
            {"path": str(path), "title": title(pages[path]), "proposal": inline.get(str(path))}
            for path in sorted(specs)
        ]
        if as_json:
            project_json.emit("docs", mode=action, specs=records)
        elif not records:
            print(f"No specs in {folder}.")
        else:
            for record in records:
                tag = f" [{record['proposal']}]" if record["proposal"] else ""
                print(f"{record['path']}{tag}  {record['title']}")
        return 0

    path = Path(value)
    if action == "show":
        if path not in specs:
            path = folder / path
        if path not in specs:
            print(f"Unknown spec {value!r} in {folder}.", file=sys.stderr)
            return 1
        proposals = [p for p in proposals if path.relative_to(folder).as_posix() in p.targets]
    details = [{**asdict(p), "path": str(p.path), "title": title(pages[p.path])} for p in proposals]
    if not as_json:
        if action == "show":
            print(f"{path}  {title(pages[path])}")
        elif not proposals:
            print("No declared proposals.")
        for p in proposals:
            print(f"Proposal  {p.path} [{p.status}]  {title(pages[p.path])}")
            print(f"  Lands in  {', '.join(p.targets)}")
            if p.reopens_when:
                print(f"  Reopens when  {p.reopens_when}")
    if action == "proposals":
        if as_json:
            project_json.emit("docs", mode=action, proposals=details)
        return 0

    assert snapshot is not None
    tasks: list[dict[str, object]] = []
    for key, task in snapshot.tasks.items():
        links = [link for group in task.evidence.values() for link in group if link.partition("#")[0] == str(path)]
        if not links:
            continue
        issues = snapshot.linked_issues(key)
        tasks.append({**project_json.task_ref(snapshot, key), "links": links, "issues": [i.id for i in issues]})
        if not as_json:
            print(f"Task  {key} [{snapshot.state(key)}]  {task.title}")
            for link in links:
                print(f"  See  {link}")
            for issue in issues:
                print(f"  Issue  {issue.id} [{issue.status}]  {issue.impact}")
    decisions = [d for _, d in snapshot.decisions.values() if d.source.partition("#")[0] == str(path)]
    if as_json:
        project_json.emit(
            "docs",
            mode=action,
            path=str(path),
            title=title(pages[path]),
            proposals=details,
            tasks=tasks,
            decisions=[d.model_dump() for d in decisions],
        )
    else:
        for decision in decisions:
            print(f"Decision  {decision.id} [{decision.status}]  {decision.choice}")
            print(f"  See  {decision.source}")
    return 0
