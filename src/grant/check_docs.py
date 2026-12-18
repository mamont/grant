"""Resolve Markdown evidence links and headings inside a Git checkout."""

import re
import subprocess
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import cast
from urllib.parse import unquote, urlsplit

import yaml
from markdown_it import MarkdownIt

from grant.config import Layout
from grant.project_records import Decision, Epic, Snapshot
from grant.yaml_loader import UniqueLoader

MARKDOWN = MarkdownIt().enable("table")


@dataclass(frozen=True)
class Heading:
    title: str
    line: int
    level: int


@dataclass
class Page:
    front_matter: str | None = None
    unterminated: bool = False
    proposal_hint: bool = False
    headings: dict[str, Heading] = field(default_factory=dict)
    links: list[tuple[int, str]] = field(default_factory=list)

    def section_links(self, anchor: str) -> list[str]:
        """Include subsections up to the next peer or higher heading."""
        start = self.headings[anchor]
        end = next((h.line for h in self.headings.values() if h.line > start.line and h.level <= start.level), None)
        return [link for line, link in self.links if line >= start.line and (end is None or line < end)]


def parse(text: str, *, design: bool = False) -> Page:
    page = Page()
    lines = text.splitlines(keepends=True) if design else []
    if lines and lines[0].strip() == "---":
        end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
        if end is None:
            page.unterminated = True
        else:
            page.front_matter = "".join(lines[1:end])
            # Blank metadata without shifting diagnostics or creating a Setext heading.
            text = "\n" * (end + 1) + "".join(lines[end + 1 :])
    if design:
        page.proposal_hint = bool(re.match(r"\s*(?:# [^\n]*\n\s*)?\*\*(?:Proposed|Partially implemented)\b", text))
    tokens = MARKDOWN.parse(text)
    for i, block in enumerate(tokens):
        if block.type != "inline" or not block.map or not block.children:
            continue
        if tokens[i - 1].type == "heading_open":
            title = "".join(t.content for t in block.children if t.type in ("text", "code_inline"))
            base = re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
            slug = base
            suffix = 0
            while slug in page.headings:
                suffix += 1
                slug = f"{base}-{suffix}"
            page.headings[slug] = Heading(title, block.map[0] + 1, int(tokens[i - 1].tag[1:]))

        line = block.map[0] + 1
        for token in block.children:
            if token.type in ("softbreak", "hardbreak"):
                line += 1
            elif token.type in ("link_open", "image"):
                attribute = "href" if token.type == "link_open" else "src"
                page.links.append((line, str(token.attrs[attribute])))
            elif token.type == "text":
                # Existing specs also use Obsidian's [[page-name]] shorthand.
                for match in re.finditer(r"\[\[[\w-]+\]\]", token.content):
                    page.links.append((line, match.group()))
    return page


def is_design_page(path: Path, folder: Path) -> bool:
    return folder in path.parents and (path.name != "README.md" or folder / "proposals" in path.parents)


def documents(root: Path, folder: Path, *, include_untracked: bool = False) -> dict[Path, Page]:
    options = ["-co", "--exclude-standard"] if include_untracked else []
    files = subprocess.check_output(["git", "ls-files", *options, "-z", "--", "*.md"], cwd=root)
    pages: dict[Path, Page] = {}
    for name in sorted(files.decode().split("\0")):
        path = Path(name)
        if (root / path).is_file() and (root / path).resolve().is_relative_to(root):
            pages[path] = parse((root / path).read_text(encoding="utf-8"), design=is_design_page(path, folder))
    return pages


def local_target(root: Path, pages: dict[Path, Page], source: Path, link: str) -> Path | None:
    if link.startswith("[[") and link.endswith("]]"):
        candidates = [p for p in pages if p.stem == link[2:-2]]
        if len(candidates) != 1:
            raise ValueError(f"expected one page matching {link}, found {len(candidates)}")
        return candidates[0]

    url = urlsplit(link)
    if url.scheme or url.netloc:
        return None

    path = unquote(url.path)
    anchor = unquote(url.fragment)
    base = root if path.startswith("/") else root / source.parent
    resolved = (base / path.lstrip("/") if path else root / source).resolve()
    if not resolved.is_relative_to(root) or not resolved.exists():
        raise ValueError(f"missing local target {link}")

    target = resolved.relative_to(root)
    if resolved.is_dir():
        readme = target / "README.md"
        if readme in pages:
            target = readme
        elif anchor:
            raise ValueError(f"cannot check heading #{anchor} without {readme}")
    if anchor and target in pages and anchor not in pages[target].headings:
        raise ValueError(f"missing heading #{anchor} in {target}")
    return target


def design_specs(pages: dict[Path, Page], specs: Path) -> set[Path]:
    """Only pages in the shared spec directory count toward design coverage."""
    return {
        path
        for path in pages
        if specs in path.parents and path.name != "README.md" and specs / "proposals" not in path.parents
    }


@dataclass(frozen=True)
class Proposal:
    path: Path
    status: str
    targets: list[str]
    reopens_when: str | None
    remaining: str | None
    decision: str | None


def proposal(path: Path, page: Page, specs: set[Path], folder: Path) -> Proposal | None:
    separate = path not in specs
    if separate and path.parent != folder / "proposals":
        raise ValueError("put proposals directly in the proposals directory")
    if page.unterminated:
        raise ValueError("unterminated front matter")
    if page.front_matter is None:
        if separate:
            raise ValueError("expected front matter with status and lands-in")
        return None
    raw = cast(object, yaml.load(page.front_matter, Loader=UniqueLoader))
    if not isinstance(raw, dict):
        raise ValueError("expected a front matter mapping")
    fields = cast(dict[str, object], raw)
    allowed = {"status", "lands-in"} if separate else {"proposal"}
    for key in fields:
        if key not in allowed | {"reopens-when", "remaining", "decision"}:
            raise ValueError(f"unknown proposal field {key!r}")

    def text(key: str) -> str | None:
        if key not in fields:
            return None
        value = fields[key]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"expected text in {key}")
        return value.strip()

    remaining = text("remaining")
    status = fields.get("status" if separate else "proposal")
    if not isinstance(status, str) or status not in ("proposed", "in-progress", "parked"):
        raise ValueError("expected proposal status proposed, in-progress or parked")
    condition = text("reopens-when")
    decision = text("decision")
    if status == "parked":
        if bool(condition) == bool(decision):
            raise ValueError("parked proposals require exactly one of reopens-when or decision")
    elif condition or decision:
        raise ValueError("reopens-when and decision only apply to parked proposals")
    value = fields.get("lands-in") if separate else path.relative_to(folder).as_posix()
    if not isinstance(value, str) or not value.strip():
        raise ValueError("lands-in must name at least one spec")
    targets = [name.strip() for name in value.split(",")] if separate else [value]
    seen: set[str] = set()
    for target in targets:
        name = target.removesuffix(" (new)")
        relative = Path(name)
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or relative.as_posix() != name
            or relative.suffix != ".md"
            or relative.name == "README.md"
            or relative.parts[0] == "proposals"
            or "\\" in name
        ):
            raise ValueError(f"invalid lands-in spec {target!r}")
        if name in seen:
            raise ValueError(f"duplicate lands-in spec {name}")
        seen.add(name)
        if target != name and folder / name in specs:
            raise ValueError(f"{name} already exists, remove (new)")
        if target == name and folder / name not in specs:
            raise ValueError(f"unknown lands-in spec {name}, mark a future spec with (new)")
    return Proposal(path, status, targets, condition, remaining, decision)


def proposals(pages: dict[Path, Page], specs: set[Path], folder: Path) -> tuple[list[Proposal], list[str]]:
    records: list[Proposal] = []
    errors: list[str] = []
    for path, page in pages.items():
        if path not in specs and folder / "proposals" not in path.parents:
            continue
        try:
            if record := proposal(path, page, specs, folder):
                records.append(record)
        except (ValueError, yaml.YAMLError, RecursionError, OverflowError) as exc:
            errors.append(f"{path}:1: {exc}")
    return records, errors


def tracked_decisions(root: Path, folder: Path) -> dict[str, Decision]:
    """Read only tracked epics when a proposal explicitly needs a decision."""
    names = subprocess.check_output(["git", "--literal-pathspecs", "ls-files", "-z", "--", str(folder)], cwd=root)
    decisions: dict[str, Decision] = {}
    for name in names.decode().split("\0"):
        source = Path(name)
        if source.parent != folder or source.suffix not in (".yaml", ".yml"):
            continue
        path = root / source
        if not path.exists():
            continue
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root):
            raise ValueError(f"{source}: expected a regular epic file inside the checkout")
        try:
            raw = cast(object, yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueLoader))
            epic = Epic.model_validate(raw)
        except (ValueError, OSError, yaml.YAMLError, RecursionError, OverflowError) as exc:
            raise ValueError(f"{source}: {exc}") from exc
        for item in epic.decisions:
            if item.id in decisions:
                raise ValueError(f"{source}: duplicate decision {item.id}")
            decisions[item.id] = item
    return decisions


def current_proposals(
    root: Path, pages: dict[Path, Page], specs: set[Path], config: Layout, snapshot: Snapshot | None = None
) -> tuple[list[Proposal], list[str]]:
    records, errors = proposals(pages, specs, config.specs)
    if not any(record.decision for record in records):
        return records, errors
    try:
        decisions = (
            {key: pair[1] for key, pair in snapshot.decisions.items()}
            if snapshot
            else tracked_decisions(root, config.records)
        )
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        return records, [*errors, str(exc)]
    for i, record in enumerate(records):
        if not record.decision:
            continue
        decision = decisions.get(record.decision)
        if not decision:
            errors.append(f"{record.path}:1: unknown tracked decision {record.decision!r}")
        elif decision.status != "deferred":
            errors.append(f"{record.path}:1: decision {decision.id} must be deferred, found {decision.status}")
        else:
            records[i] = replace(record, reopens_when=decision.revisit)
    return records, errors


def check(root: Path, pages: dict[Path, Page], config: Layout) -> int:
    folder = config.specs
    specs = design_specs(pages, folder)
    records, errors = current_proposals(root, pages, specs, config)
    index = folder / "README.md"
    indexed: set[Path] = set()
    expected = {path for path in specs if pages[path].proposal_hint}
    proposal_links: set[str] = set()
    if index in pages:
        for anchor, heading in pages[index].headings.items():
            if re.match(r"^(Proposals|Proposed)\b", heading.title, re.IGNORECASE):
                proposal_links.update(pages[index].section_links(anchor))
    count = 0
    for source, page in pages.items():
        for line, link in page.links:
            try:
                target = local_target(root, pages, source, link)
            except (ValueError, OSError) as exc:
                errors.append(f"{source}:{line}: {exc}")
                continue
            if target is not None:
                count += 1
                if source == index:
                    indexed.add(target)
                    if link in proposal_links and target in specs:
                        expected.add(target)
    if specs and index not in pages:
        errors.append(f"{index}:1: missing design index")
    else:
        for path in sorted(specs - indexed):
            errors.append(f"{index}:1: missing link to {path}")
    if not errors:
        declared = {folder / name for record in records for name in record.targets}
        for path in sorted(expected - declared):
            print(f"Warning: {path} signals proposed work but has no declared proposal.", file=sys.stderr)
    for error in errors:
        print(error, file=sys.stderr)
    print(f"Checked {len(pages)} Markdown files, {count} local links, {len(specs)} specs. Errors: {len(errors)}.")
    return int(bool(errors))
