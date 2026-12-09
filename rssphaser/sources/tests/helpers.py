"""Test doubles shared by the adapter tests."""


class FakeHttp:
    """Stands in for SafeHttpClient: answers with prepared results in order, records requests."""

    def __init__(self, *results, error=None):
        self.results = list(results)
        self.error = error
        self.calls = []

    def get(self, url, *, etag=None, last_modified=None, headers=None):
        self.calls.append(
            {"url": url, "etag": etag, "last_modified": last_modified, "headers": headers}
        )
        if self.error:
            raise self.error
        return self.results.pop(0)
