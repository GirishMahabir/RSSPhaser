"""Adds the starter sources and keywords of a v1 config file to a workspace."""

from django.core.management.base import BaseCommand, CommandError

from rssphaser.accounts.models import Workspace
from rssphaser.core.quotas import skipped_for_quota_text
from rssphaser.core.starter import (
    StarterPackError,
    apply_starter_pack,
    default_pack_path,
    load_starter_pack,
)


class Command(BaseCommand):
    help = "Add the sources and keywords of a v1 config.yaml to a workspace; safe to repeat."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", required=True, help="the workspace's slug")
        parser.add_argument("--config", default=str(default_pack_path()), help="the config file")

    def handle(self, *args, workspace, config, **options):
        try:
            target = Workspace.objects.get(slug=workspace)
        except Workspace.DoesNotExist:
            raise CommandError(f"No workspace has the slug {workspace!r}.") from None
        try:
            pack = load_starter_pack(config)
            result = apply_starter_pack(target, pack)
        except StarterPackError as error:
            raise CommandError(str(error)) from None
        self.stdout.write(f"Added {result.sources} sources and {result.keywords} keywords.")
        if result.skipped_for_quota:
            self.stdout.write(skipped_for_quota_text(result.skipped_for_quota))
