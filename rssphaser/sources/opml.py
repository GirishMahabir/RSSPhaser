"""Reading and writing OPML, the list format feed readers use to move subscriptions."""

from xml.etree import ElementTree

from defusedxml import DefusedXmlException
from defusedxml import ElementTree as SafeElementTree


class OpmlError(Exception):
    """The data is not an OPML document that is safe to read."""


def parse_opml(data: bytes) -> list[tuple[str, str]]:
    """The (title, feed address) of every outline that has an ``xmlUrl``, folders included."""
    try:
        root = SafeElementTree.fromstring(data)
    except (DefusedXmlException, ElementTree.ParseError):
        raise OpmlError from None
    if root.tag != "opml":
        raise OpmlError
    feeds = []
    for outline in root.iter("outline"):
        address = (outline.get("xmlUrl") or "").strip()
        if address:
            title = outline.get("text") or outline.get("title") or ""
            feeds.append((title.strip(), address))
    return feeds


def export_opml(subscriptions) -> bytes:
    """An OPML 2.0 document with one outline per subscription; the library escapes the values."""
    root = ElementTree.Element("opml", version="2.0")
    head = ElementTree.SubElement(root, "head")
    ElementTree.SubElement(head, "title").text = "RSSPhaser subscriptions"
    body = ElementTree.SubElement(root, "body")
    for subscription in subscriptions:
        ElementTree.SubElement(
            body,
            "outline",
            type="rss",
            text=subscription.label,
            xmlUrl=subscription.source.config["url"],
        )
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
