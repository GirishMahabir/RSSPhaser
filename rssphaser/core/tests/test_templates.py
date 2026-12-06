import re
from pathlib import Path


def test_project_templates_have_no_inline_script_or_style():
    paths = list(Path("rssphaser/templates").rglob("*.html"))
    assert paths
    for path in paths:
        text = path.read_text()
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", text), path
        assert "<style" not in text and not re.search(r"\sstyle=", text), path
