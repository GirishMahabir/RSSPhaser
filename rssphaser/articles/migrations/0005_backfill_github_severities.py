"""Copy the severity each stored GitHub advisory already carries into the facts table.

The existing advisories then show their severity badge at once; the first hourly sweep sets
their bonuses. Historical models only: this migration must not import app code.
"""

from django.db import migrations
from django.utils import timezone

SEVERITIES = ("low", "medium", "high", "critical")
BATCH_SIZE = 500


def copy_github_severities(apps, schema_editor):
    article_model = apps.get_model("articles", "Article")
    info_model = apps.get_model("articles", "VulnerabilityInfo")
    advisories = article_model.objects.filter(source__kind="github_advisories")
    severities = _severities_by_identifier(advisories)
    identifiers = sorted(severities)
    for start in range(0, len(identifiers), BATCH_SIZE):
        batch = identifiers[start : start + BATCH_SIZE]
        _store_batch(info_model, {identifier: severities[identifier] for identifier in batch})


def _severities_by_identifier(advisories) -> dict[str, str]:
    severities = {}
    rows = advisories.only("identifiers", "extra").iterator(chunk_size=BATCH_SIZE)
    for article in rows:
        severity = _severity_of(article)
        if severity is None:
            continue
        for identifier in article.identifiers:
            severities[identifier] = severity
    return severities


def _severity_of(article) -> str | None:
    severity = article.extra.get("severity")
    if severity in SEVERITIES:
        return severity
    return None


def _store_batch(info_model, severities: dict[str, str]) -> None:
    existing = {
        info.identifier: info for info in info_model.objects.filter(identifier__in=severities)
    }
    now = timezone.now()
    for identifier, info in existing.items():
        info.github_severity = severities[identifier]
        info.updated_at = now  # bulk_update skips auto_now
    info_model.objects.bulk_update(existing.values(), ["github_severity", "updated_at"])
    missing = sorted(set(severities) - set(existing))
    new_rows = [
        info_model(identifier=identifier, github_severity=severities[identifier])
        for identifier in missing
    ]
    info_model.objects.bulk_create(new_rows, ignore_conflicts=True)


class Migration(migrations.Migration):
    dependencies = [
        ("articles", "0004_article_signal_bonus"),
    ]

    operations = [
        migrations.RunPython(copy_github_severities, migrations.RunPython.noop),
    ]
