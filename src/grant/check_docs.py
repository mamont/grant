"""Resolve Markdown evidence links and headings inside a Git checkout."""

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt

MARKDOWN = MarkdownIt().enable("table")


@dataclass(frozen=True)
class Heading:
    title: str
    line: int
    level: int


@dataclass
class Page:
    headings: dict[str, Heading] = field(default_factory=dict)
    links: list[tuple[int, str]] = field(default_factory=list)

    def section_links(self, anchor: str) -> list[str]:
        """Include subsections up to the next peer or higher heading."""
        start = self.headings[anchor]
        end = next((h.line for h in self.headings.values() if h.line > start.line and h.level <= start.level), None)
        return [link for line, link in self.links if line >= start.line and (end is None or line < end)]


def parse(text: str) -> Page:
    page = Page()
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


def documents(root: Path) -> dict[Path, Page]:
    files = subprocess.check_output(["git", "ls-files", "-z", "--", "*.md"], cwd=root)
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
    return {path for path in pages if path.parent == specs and path.name != "README.md"}
