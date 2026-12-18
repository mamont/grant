"""Browse design documents and the records that cite them."""

import argparse
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

from grant import check_docs, project_json
from grant.config import Layout, layout
from grant.project_records import Snapshot


def arguments(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="action", required=True)
    _ = actions.add_parser("check", help="check links, index coverage and proposal metadata")
    for action, help_text, operand in (
        ("list", "list design specs", ""),
        ("proposals", "list declared proposals and their destinations", ""),
        ("show", "show a spec and its related work", "spec"),
        ("changes", "review proposal metadata and Markdown changes since a local revision", "revision"),
    ):
        command = actions.add_parser(action, help=help_text, allow_abbrev=False)
        if operand:
            _ = command.add_argument("value", metavar=operand)
        _ = command.add_argument("--json", action="store_true", dest="as_json")


def proposal_changes(root: Path, base: str, paths: set[Path], config: Layout) -> list[dict[str, object]]:
    """Compare declarations by path using each revision's own spec directory."""
    folder = layout(root, base).specs
    moved = folder != config.specs
    paths = {
        path
        for path in paths
        if check_docs.is_design_page(path, folder) or check_docs.is_design_page(path, config.specs)
    }
    if not paths and not moved:
        return []
    tree = subprocess.check_output(["git", "--literal-pathspecs", "ls-tree", "-rz", base, "--", str(folder)], cwd=root)
    prior: dict[Path, check_docs.Page] = {}
    for entry in tree.decode().split("\0"):
        if not entry:
            continue
        metadata, name = entry.split("\t", 1)
        mode, _, oid = metadata.split()
        path = Path(name)
        if path.suffix != ".md" or mode not in ("100644", "100755") or not check_docs.is_design_page(path, folder):
            continue
        # Unchanged spec names still matter for validating destinations.
        prior[path] = check_docs.Page()
        if moved or path in paths:
            blob = subprocess.check_output(["git", "cat-file", "blob", oid], cwd=root)
            prior[path] = check_docs.parse(blob.decode(), design=True)

    def declarations(
        pages: dict[Path, check_docs.Page], directory: Path, label: str
    ) -> dict[Path, check_docs.Proposal]:
        changed = pages if moved else {path: pages[path] for path in sorted(paths & pages.keys())}
        records, errors = check_docs.proposals(changed, check_docs.design_specs(pages, directory), directory)
        if errors:
            raise ValueError(f"{label}: " + "\n".join(errors))
        return {p.path: p for p in records}

    before = declarations(prior, folder, base)
    current = check_docs.documents(root, config.specs, include_untracked=True)
    after = declarations(current, config.specs, "working tree")
    result: list[dict[str, object]] = []
    for path in sorted(before.keys() | after.keys()):
        old, new = before.get(path), after.get(path)
        if old == new:
            continue
        if not old:
            assert new is not None
            summary = f"declared [{new.status}]"
        elif not new:
            summary = f"declaration removed [{old.status}]"
        elif old.status != new.status:
            summary = f"{old.status} → {new.status}"
        else:
            fields = [
                key
                for key in ("remaining", "targets", "reopens_when", "decision")
                if getattr(old, key) != getattr(new, key)
            ]
            summary = "changed " + ", ".join(fields)
        result.append(
            {
                "path": str(path),
                "summary": summary,
                "before": {**asdict(old), "path": str(path)} if old else None,
                "after": {**asdict(new), "path": str(path)} if new else None,
            }
        )
    return result


def changes(root: Path, revision: str, as_json: bool, config: Layout) -> int:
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

    def print_paths() -> None:
        for item in rows:
            print(f"{item['status']}  {item['path']}")

    try:
        updates = proposal_changes(root, base, {Path(name) for name in paths}, config)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print(f"Cannot compare proposals: {exc}", file=sys.stderr)
        if not as_json:
            print("Markdown files")
            print_paths()
        return 1
    if as_json:
        project_json.emit("docs", mode="changes", base=base, changes=rows, proposal_changes=updates)
    elif not rows and not updates:
        print("No Markdown changes.")
    else:
        if updates:
            print("Proposal metadata")
            for update in updates:
                print(f"  {update['path']}  {update['summary']}")
            if rows:
                print("Markdown files")
        print_paths()
    return 0


def title(page: check_docs.Page) -> str:
    return next((h.title for h in page.headings.values() if h.level == 1), "")


def browse(
    root: Path,
    pages: dict[Path, check_docs.Page],
    config: Layout,
    action: str,
    value: str,
    as_json: bool,
    snapshot: Snapshot | None = None,
) -> int:
    folder = config.specs
    specs = check_docs.design_specs(pages, folder)
    proposals, errors = check_docs.current_proposals(root, pages, specs, config, snapshot)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    inline = {p.path: p for p in proposals if p.path in specs}
    if action == "list":
        records = [
            {
                "path": str(path),
                "title": title(pages[path]),
                "proposal": inline[path].status if path in inline else None,
                "remaining": inline[path].remaining if path in inline else None,
            }
            for path in sorted(specs)
        ]
        if as_json:
            project_json.emit("docs", mode=action, specs=records)
        elif not records:
            print(f"No specs in {folder}.")
        else:
            print("Tags describe in-place proposals only. Read each spec for implemented behavior.")
            for record in records:
                tag = record["proposal"] or "undeclared"
                print(f"{record['path']} [{tag}]  {record['title']}")
                if record["remaining"]:
                    print(f"  Remaining  {record['remaining']}")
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
            if path not in inline:
                print("In-place proposal  [undeclared]")
        elif not proposals:
            print("No declared proposals.")
        for p in proposals:
            if action == "show" and p.path == path:
                print(f"Proposal  [in place / {p.status}]")
            else:
                print(f"Proposal  {p.path} [{p.status}]  {title(pages[p.path])}")
            if p.remaining:
                print(f"  Remaining  {p.remaining}")
            if p.path not in specs:
                print(f"  Lands in  {', '.join(p.targets)}")
            if p.decision:
                print(f"  Revisit  {p.decision}  {p.reopens_when}")
            elif p.reopens_when:
                print(f"  Reopens when  {p.reopens_when}")
    if action == "proposals":
        undeclared = [str(path) for path in sorted(specs) if path not in inline]
        if as_json:
            project_json.emit("docs", mode=action, proposals=details, undeclared_specs=undeclared)
        elif undeclared:
            print(f"No in-place declaration for {len(undeclared)} of {len(specs)} specs. See 'grant docs list'.")
            print("Read each spec for implemented behavior and section-level plans.")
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
            proposal=inline[path].status if path in inline else None,
            proposals=details,
            tasks=tasks,
            decisions=[d.model_dump() for d in decisions],
        )
    else:
        for decision in decisions:
            print(f"Decision  {decision.id} [{decision.status}]  {decision.choice}")
            print(f"  See  {decision.source}")
    return 0
