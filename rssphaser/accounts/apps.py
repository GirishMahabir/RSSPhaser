from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = "rssphaser.accounts"
    label = "accounts"

    def ready(self):
        from rssphaser.accounts import signals  # noqa: F401
