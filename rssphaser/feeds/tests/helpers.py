from xml.etree import ElementTree


def feed_url(token):
    return f"/f/{token}/rss.xml"


def parse_feed(response):
    return ElementTree.fromstring(response.content)  # noqa: S314 - the feed is our own output


def parse_items(response):
    return parse_feed(response).findall("./channel/item")


def item_guids(response):
    return [item.findtext("guid") for item in parse_items(response)]
