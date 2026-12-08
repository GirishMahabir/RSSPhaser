import json
from dataclasses import asdict
from datetime import UTC, datetime, time

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from rssphaser.core.models import InstanceSettings
from rssphaser.legacy_v1.cli import find_owner, read_v1_snapshot
from rssphaser.legacy_v1.compare import Comparison, compare


def parse_moment(text: str) -> datetime:
    """An ISO date or datetime; a value without a zone is UTC."""
    try:
        moment = parse_datetime(text)
        if moment is None:
            day = parse_date(text)
            moment = day and datetime.combine(day, time.min)
    except ValueError:
        moment = None
    if moment is None:
        raise CommandError(f"{text!r} is not an ISO date or datetime.")
    return moment if timezone.is_aware(moment) else moment.replace(tzinfo=UTC)


NEAR_EDGES_HEADING = (
    "Near the window edges (unconfirmed: the two pollers ran at different moments; "
    "check them by hand)"
)


class Command(BaseCommand):
    help = (
        "Compare the items v1 and v2 matched in a time window, from a restored v1 database. "
        "It reports differences and exits 0; the go/no-go checklist judges them. Identifiers near "
        "the window edges are unconfirmed, not explained: check them by hand."
    )

    def add_arguments(self, parser):
        parser.add_argument("--owner", required=True, help="the user whose inbox is compared")
        parser.add_argument("--since", required=True, help="window start (ISO date or datetime)")
        parser.add_argument("--until", help="window end, exclusive (default: now)")
        parser.add_argument(
            "--edge-minutes",
            type=int,
            help="how close to a window edge a one-sided item is 'near an edge' "
            "(default: the instance poll interval)",
        )
        parser.add_argument(
            "--json", action="store_true", dest="as_json", help="print one JSON object"
        )

    def handle(self, *args, owner, since, until, edge_minutes, as_json, **options):
        window_start = parse_moment(since)
        window_end = parse_moment(until) if until else timezone.now()
        if window_start >= window_end:
            raise CommandError("--since must be earlier than --until.")
        if edge_minutes is None:
            edge_minutes = InstanceSettings.get().poll_interval_minutes
        comparison = compare(
            read_v1_snapshot(),
            find_owner(owner),
            since=window_start,
            until=window_end,
            edge_minutes=edge_minutes,
        )
        if as_json:
            self._print_json(comparison)
        else:
            self._print_text(comparison)

    def _print_json(self, comparison: Comparison) -> None:
        self.stdout.write(json.dumps(asdict(comparison), default=datetime.isoformat))

    def _print_text(self, comparison: Comparison) -> None:
        self.stdout.write(f"matched: {comparison.matched}")
        self.stdout.write(f"only in v1: {len(comparison.only_in_v1)}")
        self.stdout.write(f"only in v2: {len(comparison.only_in_v2)}")
        self.stdout.write(f"near edges: {len(comparison.near_edges)}")
        self._print_list("Only in v1", comparison.only_in_v1)
        self._print_list("Only in v2", comparison.only_in_v2)
        self._print_list(NEAR_EDGES_HEADING, comparison.near_edges)

    def _print_list(self, heading: str, dedup_ids: tuple[str, ...]) -> None:
        if not dedup_ids:
            return
        self.stdout.write(f"\n{heading}")
        for dedup_id in dedup_ids:
            self.stdout.write(f"  {dedup_id}")
