from django.core.management.base import BaseCommand, CommandError

from rssphaser.accounts.models import User
from rssphaser.accounts.services import reset_second_factor


class Command(BaseCommand):
    help = (
        "Remove a user's second factor (app and recovery codes), for a lone administrator who "
        "lost the app; the user sets a new one at the next sign-in. The reset is audit-logged."
    )

    def add_arguments(self, parser):
        parser.add_argument("username", help="the user's name; capital letters do not matter")

    def handle(self, *args, username, **options):
        try:
            user = User.objects.get_by_natural_key(username)
        except User.DoesNotExist:
            raise CommandError(f"No user is named {username!r}.") from None
        removed = reset_second_factor(user, via="reset_second_factor command")
        if removed:
            self.stdout.write(f"Removed {removed} second factor entries of {user.get_username()}.")
        else:
            self.stdout.write(f"{user.get_username()} has no second factor; nothing changed.")
