"""Validate local Markdown and HTML references against the Git file list offline."""

import posixpath
import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt


class References(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []
        self.anchors: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for key, value in attrs:
            if not value:
                continue
            if key in ("href", "src"):
                self.links.append(value)
            elif key == "srcset":
                self.links.extend(
                    item.split()[0] for item in value.split(",") if item.strip()
                )
            elif key == "id" or (tag == "a" and key == "name"):
                self.anchors.add(value)


def parse(text: str) -> References:
    refs = References()
    heading = False
    for token in MarkdownIt().parse(text):
        if token.type == "html_block":
            refs.feed(token.content)
        elif token.type == "heading_open":
            heading = True
        elif token.type == "inline":
            children = token.children or []
            if heading:
                title = "".join(
                    t.content for t in children if t.type in ("text", "code_inline")
                )
                base = re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
                slug = base
                n = 0
                while slug in refs.anchors:
                    n += 1
                    slug = f"{base}-{n}"
                refs.anchors.add(slug)
                heading = False
            for child in children:
                if child.type == "html_inline":
                    refs.feed(child.content)
                elif child.type in ("link_open", "image"):
                    refs.links.append(
                        str(
                            child.attrGet(
                                "href" if child.type == "link_open" else "src"
                            )
                            or ""
                        )
                    )
    refs.close()
    return refs


def valid(source: str, link: str, paths: set[str], docs: dict[str, References]) -> bool:
    try:
        url = urlsplit(link)
    except ValueError:
        return False
    if url.scheme or url.netloc:
        return url.scheme in ("https", "http", "mailto", "tel") or link.startswith("//")
    path = unquote(url.path)
    target = (
        posixpath.normpath(posixpath.join(posixpath.dirname(source), path))
        if path
        else source
    )
    if target not in paths:
        return False
    return (
        not url.fragment
        or target not in docs
        or unquote(url.fragment) in docs[target].anchors
    )


def main() -> int:
    files = subprocess.check_output(["git", "ls-files", "-z"]).decode().split("\0")[:-1]
    paths = set(files) | {
        parent.as_posix() for f in files for parent in Path(f).parents
    }
    docs = {
        f: parse(Path(f).read_text(encoding="utf-8"))
        for f in files
        if f.endswith(".md") and ("/" not in f or f.startswith("docs/"))
    }
    errors = 0
    for source, refs in docs.items():
        for link in refs.links:
            if not valid(source, link, paths, docs):
                print(f"Broken link in {source!r}: {link.partition('?')[0]!r}")
                errors += 1
    print(f"Checked {len(docs)} documents; {errors} broken links")
    return int(errors != 0)


if __name__ == "__main__":
    raise SystemExit(main())
