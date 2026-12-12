from django.apps import AppConfig


class FeedsConfig(AppConfig):
    name = "rssphaser.feeds"
    label = "feeds"

    def ready(self):
        from rssphaser.feeds.services import revoke_collection_links
        from rssphaser.library.signals import collection_leaving

        collection_leaving.connect(revoke_collection_links, dispatch_uid="feeds.collection_leaving")
