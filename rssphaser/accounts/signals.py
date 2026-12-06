from django.db.models.signals import post_save, pre_delete
from django.dispatch import receiver

from rssphaser.accounts.models import User, Workspace
from rssphaser.accounts.services import ensure_personal_workspace


@receiver(post_save, sender=User, dispatch_uid="accounts_personal_workspace")
def create_personal_workspace(sender, instance, created, raw=False, **kwargs):
    if created and not raw:
        ensure_personal_workspace(instance)


@receiver(pre_delete, sender=User, dispatch_uid="accounts_delete_personal_workspace")
def delete_personal_workspace(sender, instance, **kwargs):
    # Databases that cannot defer constraint checks (MariaDB) first set the nullable
    # personal_owner to NULL, which the kind/owner check constraint rejects. Deleting the
    # personal workspace first leaves that update with nothing to do.
    Workspace.objects.filter(personal_owner=instance).delete()
