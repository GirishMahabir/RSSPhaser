"""Print a third-party notices file for every distribution installed in this Python.

Standard library only, so the image build can run it without installing anything.
Usage: python third_party_notices.py > THIRD_PARTY_NOTICES.txt
"""

import importlib.metadata
import re

LICENSE_FILE_NAME = re.compile(r"^(licen[cs]e|copying|notice)", re.IGNORECASE)
LICENSE_CLASSIFIER_PREFIX = "License :: "
UNKNOWN = "UNKNOWN"
SEPARATOR = "=" * 72


def license_summary(metadata):
    """The licence expression, else a short License field, else the trove classifiers."""
    expression = metadata.get("License-Expression")
    if expression:
        return expression
    field = (metadata.get("License") or "").strip()
    if field and "\n" not in field:
        return field
    classifiers = [
        classifier.removeprefix(LICENSE_CLASSIFIER_PREFIX)
        for classifier in metadata.get_all("Classifier", [])
        if classifier.startswith(LICENSE_CLASSIFIER_PREFIX)
    ]
    return "; ".join(classifiers) or UNKNOWN


def is_declared_license_file(path):
    """True for files in `<name>.dist-info/licenses/` or licence files directly in `.dist-info`."""
    parts = path.parts
    if len(parts) < 2 or not parts[0].endswith(".dist-info"):
        return False
    if parts[1] == "licenses":
        return len(parts) > 2
    return len(parts) == 2 and bool(LICENSE_FILE_NAME.match(path.name))


def license_texts(distribution):
    """The text of every licence file the distribution declares, in file-name order."""
    paths = [path for path in distribution.files or [] if is_declared_license_file(path)]
    files = [distribution.locate_file(path) for path in sorted(paths)]
    return [file.read_bytes().decode(errors="replace").strip() for file in files if file.is_file()]


def notice_block(distribution):
    metadata = distribution.metadata
    lines = [
        SEPARATOR,
        f"Name: {metadata['Name']}",
        f"Version: {metadata['Version']}",
        f"License: {license_summary(metadata)}",
    ]
    for text in license_texts(distribution):
        lines += ["", text]
    return "\n".join(lines)


def distinct_distributions():
    """One distribution per name, sorted by lower-cased name."""
    by_name = {}
    for distribution in importlib.metadata.distributions():
        name = distribution.metadata.get("Name")
        if name:  # a broken metadata directory has no Name; there is nothing to list
            by_name.setdefault(name.lower(), distribution)
    return [by_name[name] for name in sorted(by_name)]


def main():
    blocks = [notice_block(distribution) for distribution in distinct_distributions()]
    print("\n\n".join(blocks))


if __name__ == "__main__":
    main()
