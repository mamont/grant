"""Resolve Markdown evidence links and headings inside a Git checkout."""

import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast
from urllib.parse import unquote, urlsplit

import yaml
from markdown_it import MarkdownIt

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
    headings: dict[str, Heading] = field(default_factory=dict)
    links: list[tuple[int, str]] = field(default_factory=list)

    def section_links(self, anchor: str) -> list[str]:
        """Include subsections up to the next peer or higher heading."""
        start = self.headings[anchor]
        end = next((h.line for h in self.headings.values() if h.line > start.line and h.level <= start.level), None)
        return [link for line, link in self.links if line >= start.line and (end is None or line < end)]


def parse(text: str) -> Page:
    page = Page()
    lines = text.splitlines(keepends=True)
    if lines and lines[0].strip() == "---":
        end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
        if end is None:
            page.unterminated = True
        else:
            page.front_matter = "".join(lines[1:end])
            # Blank metadata without shifting diagnostics or creating a Setext heading.
            text = "\n" * (end + 1) + "".join(lines[end + 1 :])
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


def documents(root: Path, *, include_untracked: bool = False) -> dict[Path, Page]:
    options = ["-co", "--exclude-standard"] if include_untracked else []
    files = subprocess.check_output(["git", "ls-files", *options, "-z", "--", "*.md"], cwd=root)
    pages: dict[Path, Page] = {}
    for name in sorted(files.decode().split("\0")):
        path = Path(name)
        if (root / path).is_file() and (root / path).resolve().is_relative_to(root):
            pages[path] = parse((root / path).read_text(encoding="utf-8"))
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
    if not separate and not re.search(r"^proposal\s*:", page.front_matter, re.MULTILINE):
        return None
    raw = cast(object, yaml.load(page.front_matter, Loader=UniqueLoader))
    if not isinstance(raw, dict):
        raise ValueError("expected a front matter mapping")
    fields = cast(dict[str, object], raw)
    if not separate and "proposal" not in fields:
        return None
    status = fields.get("status" if separate else "proposal")
    if not isinstance(status, str) or status not in ("proposed", "in-progress", "parked"):
        raise ValueError("expected proposal status proposed, in-progress or parked")
    condition = fields.get("reopens-when")
    if condition is not None and (not isinstance(condition, str) or not condition.strip()):
        raise ValueError("expected text in reopens-when")
    if (status == "parked") != bool(condition):
        raise ValueError("reopens-when is required only for parked proposals")
    if not separate and "lands-in" in fields:
        raise ValueError("an in-place proposal already has an owner, omit lands-in")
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
    return Proposal(path, status, targets, condition)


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


def check(root: Path, pages: dict[Path, Page], folder: Path) -> int:
    specs = design_specs(pages, folder)
    _, errors = proposals(pages, specs, folder)
    index = folder / "README.md"
    indexed: set[Path] = set()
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
    if specs and index not in pages:
        errors.append(f"{index}:1: missing design index")
    else:
        for path in sorted(specs - indexed):
            errors.append(f"{index}:1: missing link to {path}")
    for error in errors:
        print(error, file=sys.stderr)
    print(f"Checked {len(pages)} Markdown files, {count} local links, {len(specs)} specs. Errors: {len(errors)}.")
    return int(bool(errors))
