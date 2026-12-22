"""Regression checks for the offline link validator."""

import unittest

from tools.check_links import parse, valid


class LinkTests(unittest.TestCase):
    def test_markup(self):
        refs = parse("""[see][ref] ![image](plot.svg) `[](ignored)`

[ref]: ../README.md

```
[example](missing)
```

<a href="#part"><img src="photo.png"></a>
<source srcset="a.png 1x, b.png 2x">
""")
        self.assertEqual(
            refs.links,
            ["../README.md", "plot.svg", "#part", "photo.png", "a.png", "b.png"],
        )

    def test_targets(self):
        docs = {
            "docs/a.md": parse("## 示例\n\n## 示例"),
            "README.md": parse("# Quick start"),
        }
        paths = set(docs) | {"docs/a b.svg"}
        for link in (
            "#示例-1",
            "../README.md#quick-start",
            "a%20b.svg?v=2",
            "https://example.org",
        ):
            self.assertTrue(valid("docs/a.md", link, paths, docs), link)
        for link in (
            "#missing",
            "../readme.md",
            "../../README.md",
            "../README.md#typo",
            "missing.png",
        ):
            self.assertFalse(valid("docs/a.md", link, paths, docs), link)
