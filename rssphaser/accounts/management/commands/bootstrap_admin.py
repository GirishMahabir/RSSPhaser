from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.management.base import BaseCommand, CommandError

from rssphaser.accounts.models import User
from rssphaser.core.env import Env

BCRYPT_PREFIXES = ("$2a$", "$2b$", "$2y$")


class Command(BaseCommand):
    help = "Create the first administrator from ADMIN_* environment variables (idempotent)."

    def handle(self, *args, **options):
        env = Env()
        if User.objects.filter(is_superuser=True).exists():
            self.stdout.write("Administrator already exists; nothing changed.")
            return
        username = env.str("ADMIN_USER")
        if username is None:
            self.stdout.write("ADMIN_USER not set; no administrator created.")
            return
        email = env.str("ADMIN_EMAIL", "")
        hashed = env.str("ADMIN_PASSWORD_HASH")
        try:
            password = env.secret("ADMIN_PASSWORD")
        except ImproperlyConfigured as exc:
            raise CommandError(str(exc)) from exc
        if (hashed is None) == (password is None):
            raise CommandError(
                "Set exactly one of ADMIN_PASSWORD_HASH and ADMIN_PASSWORD / ADMIN_PASSWORD_FILE"
            )
        if hashed is not None:
            if not hashed.startswith(BCRYPT_PREFIXES):
                raise CommandError("ADMIN_PASSWORD_HASH must be a bcrypt hash ($2a$, $2b$ or $2y$)")
            user = User(username=username, email=email, is_staff=True, is_superuser=True)
            user.password = "bcrypt$" + hashed
        else:
            user = User(username=username, email=email, is_staff=True, is_superuser=True)
            try:
                validate_password(password, user)
            except ValidationError as exc:
                raise CommandError("Invalid ADMIN_PASSWORD: " + " ".join(exc.messages)) from exc
            user.set_password(password)
        user.save()
        self.stdout.write(f"Administrator {username} created.")
