"""Seeds, or with --remove deletes, the data for the load-test benchmarks."""

from django.core.management.base import BaseCommand, CommandError

from rssphaser.loadtest import seeding


class Command(BaseCommand):
    help = "Create load-test users, shared sources, subscriptions, wordlists and inbox items."

    def add_arguments(self, parser):
        parser.add_argument("--users", type=int, default=20)
        parser.add_argument("--sources", type=int, default=400)
        parser.add_argument("--items-per-workspace", type=int, default=5000)
        parser.add_argument(
            "--allow-admin",
            action="store_true",
            help="also allow exactly one other user, who must be an active superuser",
        )
        parser.add_argument(
            "--remove", action="store_true", help="delete what an earlier run created"
        )

    def handle(self, *args, remove, **options):
        if remove:
            seeding.remove()
            self.stdout.write("Removed the load-test users, workspaces and sources.")
            return
        plan = seeding.SeedPlan(
            users=options["users"],
            sources=options["sources"],
            items_per_workspace=options["items_per_workspace"],
            allow_admin=options["allow_admin"],
        )
        try:
            seeding.seed(plan)
        except seeding.SeedRefused as refusal:
            raise CommandError(str(refusal)) from refusal
        self.stdout.write(
            f"Seeded {plan.users} users, {plan.sources} sources, "
            f"{plan.items_per_workspace} inbox items per workspace."
        )
