from django.apps import AppConfig


class DigestsConfig(AppConfig):
    name = "rssphaser.digests"
    label = "digests"

    def ready(self):
        from rssphaser.digests.services import collection_leaving
        from rssphaser.library.signals import collection_leaving as signal

        signal.connect(collection_leaving, dispatch_uid="digests.collection_leaving")
