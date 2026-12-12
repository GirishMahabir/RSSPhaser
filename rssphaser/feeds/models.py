from django.conf import settings
from django.db import models
from django.utils import timezone


class FeedLink(models.Model):
    """A private, revocable pull link for a workspace's inbox or one collection.

    Only the token's hash is stored.
    """

    class Scope(models.TextChoices):
        INBOX = "inbox"
        COLLECTION = "collection"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="feed_links"
    )
    workspace = models.ForeignKey(
        "accounts.Workspace", on_delete=models.CASCADE, related_name="feed_links"
    )
    label = models.CharField(max_length=100)
    token_hash = models.CharField(max_length=64, unique=True)
    scope = models.CharField(max_length=16, choices=Scope, default=Scope.INBOX)
    # Set exactly when the scope is "collection"; deleting the collection deletes its links.
    collection = models.ForeignKey(
        "library.Collection",
        null=True,
        on_delete=models.CASCADE,
        related_name="feed_links",
    )
    created_at = models.DateTimeField(default=timezone.now)
    last_used_at = models.DateTimeField(null=True)
    revoked_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(scope="inbox", collection__isnull=True)
                | models.Q(scope="collection", collection__isnull=False),
                name="feed_link_scope_matches_collection",
            )
        ]

    def __str__(self):
        return self.label
