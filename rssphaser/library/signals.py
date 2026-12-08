"""Signals the library sends, so other apps can react without the library importing them."""

from django.dispatch import Signal

# Sent inside the transaction, before a collection is deleted or leaves its workspace.
# Arguments: `collection`, `reason` (a translated sentence for the user) and `disable_all`
# (True when the collection keeps existing elsewhere, so nothing may keep using it).
collection_leaving = Signal()
