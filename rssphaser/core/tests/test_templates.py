import re
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parents[2] / "templates"
# Emails are not pages of this site: mail clients ignore stylesheets, so their styles are inline.
EMAIL_TEMPLATES = TEMPLATES / "digests" / "email"


def test_project_templates_have_no_inline_script_or_style():
    paths = [path for path in TEMPLATES.rglob("*.html") if EMAIL_TEMPLATES not in path.parents]
    assert paths
    for path in paths:
        text = path.read_text()
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", text), path
        assert "<style" not in text and not re.search(r"\sstyle=", text), path
