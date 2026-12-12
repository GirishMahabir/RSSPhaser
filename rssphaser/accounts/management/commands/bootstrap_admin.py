import re

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.management.base import BaseCommand, CommandError

from rssphaser.accounts.models import User, fold
from rssphaser.accounts.services import store_verified_email
from rssphaser.core.env import EXAMPLE_ADMIN_PASSWORDS, Env, refuse_example

BCRYPT_HASH = re.compile(r"^\$2[aby]\$\d\d\$[./A-Za-z0-9]{53}$")


class Command(BaseCommand):
    help = "Create the first administrator from ADMIN_* environment variables (idempotent)."

    def handle(self, *args, **options):
        env = Env()
        if User.objects.filter(is_superuser=True).exists():
            self.stdout.write("Administrator already exists; nothing changed.")
            return
        username = (env.str("ADMIN_USER") or "").strip()
        if not username:
            self.stdout.write("ADMIN_USER not set; no administrator created.")
            return
        email = (env.str("ADMIN_EMAIL") or "").strip()
        hashed, password = self.read_credentials(env)
        user = User(username=username, email=email, is_staff=True, is_superuser=True)
        self.set_credentials(user, hashed, password)
        self.refuse_duplicate(username, email)
        try:
            # The password is an already-computed hash.
            user.full_clean(exclude=["password"])
        except ValidationError as exc:
            raise CommandError("Invalid administrator: " + " ".join(exc.messages)) from exc
        user.save()
        store_verified_email(user)
        self.stdout.write(f"Administrator {username} created.")

    def read_credentials(self, env):
        """Return (bcrypt hash, plain password); exactly one of them is set."""
        try:
            hashed = (env.secret("ADMIN_PASSWORD_HASH") or "").strip() or None
            password = env.secret("ADMIN_PASSWORD")
            refuse_example("ADMIN_PASSWORD", password, EXAMPLE_ADMIN_PASSWORDS)
        except ImproperlyConfigured as exc:
            raise CommandError(str(exc)) from exc
        if (hashed is None) == (password is None):
            raise CommandError(
                "Set exactly one of ADMIN_PASSWORD_HASH and ADMIN_PASSWORD / ADMIN_PASSWORD_FILE"
            )
        return hashed, password

    def set_credentials(self, user, hashed, password):
        if hashed is None:
            try:
                validate_password(password, user)
            except ValidationError as exc:
                raise CommandError("Invalid ADMIN_PASSWORD: " + " ".join(exc.messages)) from exc
            user.set_password(password)
            return
        if not BCRYPT_HASH.fullmatch(hashed):
            raise CommandError(
                "ADMIN_PASSWORD_HASH must be a complete bcrypt hash "
                "($2a$, $2b$ or $2y$, cost, then 53 characters)"
            )
        user.password = "bcrypt$" + hashed

    def refuse_duplicate(self, username, email):
        clash = User.objects.filter(username_key=fold(username))
        if email:
            clash = clash | User.objects.filter(email_key=fold(email))
        if clash.exists():
            raise CommandError(
                f"A user with username {username!r} or email {email!r} already exists; "
                "choose different ADMIN_USER / ADMIN_EMAIL values"
            )
