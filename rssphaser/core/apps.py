from django.apps import AppConfig
from django.core.management import call_command
from django.db.models.signals import post_migrate


def create_cache_table(sender, using, **kwargs):
    """Create the database cache table (allauth's rate limits need it) for the migrated database."""
    call_command("createcachetable", database=using, verbosity=0)


class CoreConfig(AppConfig):
    name = "rssphaser.core"
    label = "core"

    def ready(self):
        from rssphaser.core import audit_recorders  # noqa: F401  (connects the receivers)

        # sender=self: post_migrate is sent once per app, this keeps it to one run per migrate.
        post_migrate.connect(
            create_cache_table, sender=self, dispatch_uid="core_create_cache_table"
        )
