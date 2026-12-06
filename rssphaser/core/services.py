from datetime import datetime, timedelta

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from rssphaser.core.models import Event, SchedulerLease


def record_event(kind: str, *, workspace=None, payload: dict | None = None) -> Event:
    return Event.objects.create(kind=kind, workspace=workspace, payload=payload or {})


def acquire_lease(name: str, holder: str, ttl_seconds: int, now: datetime | None = None) -> bool:
    """Take or renew the lease; False when another holder's lease is still valid."""
    now = now or timezone.now()
    expires_at = now + timedelta(seconds=ttl_seconds)
    changed = SchedulerLease.objects.filter(
        Q(name=name) & (Q(holder=holder) | Q(expires_at__lte=now))
    ).update(holder=holder, expires_at=expires_at)
    if changed:
        return True
    if SchedulerLease.objects.filter(name=name).exists():
        return False
    try:
        with transaction.atomic():
            SchedulerLease.objects.create(name=name, holder=holder, expires_at=expires_at)
    except IntegrityError:
        return False
    return True


def release_lease(name: str, holder: str, now: datetime | None = None) -> None:
    """Expire the lease at once, but only when the caller holds it."""
    now = now or timezone.now()
    SchedulerLease.objects.filter(name=name, holder=holder).update(expires_at=now)
