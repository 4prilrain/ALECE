"""Group available guides and route repository-only links outside the site."""

import posixpath
import re
from pathlib import Path


def on_config(config):
    pages = {
        p.relative_to(config.docs_dir).as_posix()
        for p in Path(config.docs_dir).rglob("*.md")
    }
    groups = {
        "使用指南": ["compatibility", "limitations", "troubleshooting", "faq"],
        "设计与复核": [
            "preview",
            "interaction",
            "preferred-parts",
            "external-parts",
            "layout-review",
            "pcb-rules/README",
        ],
        "开发与验证": [
            "cli",
            "cli.en",
            "architecture/README",
            "architecture",
            "adr/README",
            "validation/README",
            "build",
            "ci",
            "release",
        ],
    }
    config.nav = [{"开始使用": "index.md"}]
    pages.discard("index.md")
    for title, names in groups.items():
        entries = [name + ".md" for name in names if name + ".md" in pages]
        if entries:
            config.nav.append({title: entries})
            pages.difference_update(entries)
    if pages:
        config.nav.append({"更多资料": sorted(pages)})


def on_page_markdown(markdown, page, config, **kwargs):
    def resolve(match):
        path = posixpath.normpath(posixpath.join(page.file.src_uri, "..", match[1]))
        if not path.startswith("../"):
            return match[0]
        return f"]({config.repo_url}/blob/main/{path[3:]})"

    return re.sub(r"\]\((\.\./[^)\s]+)\)", resolve, markdown)
