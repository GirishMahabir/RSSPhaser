from django.db.models.signals import post_save
from django.dispatch import receiver

from rssphaser.accounts.models import User
from rssphaser.accounts.services import ensure_personal_workspace


@receiver(post_save, sender=User, dispatch_uid="accounts_personal_workspace")
def create_personal_workspace(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        ensure_personal_workspace(instance)
