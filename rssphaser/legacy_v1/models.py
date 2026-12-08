"""Read-only mirrors of the v1 tables (app/models.py), which v2 never creates or writes.

Column names, lengths and nullability match v1 exactly. v1 stores naive datetimes that are UTC.
"""

# Nullable text columns mirror v1's schema (the reader turns NULL into ""), and these models are
# never shown, so they have no __str__.
# ruff: noqa: DJ001, DJ008

from django.db import models


class V1Source(models.Model):
    id = models.AutoField(primary_key=True)
    name = models.CharField(max_length=255)
    url = models.CharField(max_length=1024)
    enabled = models.BooleanField()
    etag = models.CharField(max_length=512, null=True)
    last_modified = models.CharField(max_length=255, null=True)
    last_poll_at = models.DateTimeField(null=True)
    last_duration_ms = models.IntegerField(null=True)
    last_status = models.CharField(max_length=32, null=True)
    last_error = models.TextField(null=True)
    last_match_count = models.IntegerField(default=0)
    created_at = models.DateTimeField()

    class Meta:
        managed = False
        db_table = "sources"


class V1Keyword(models.Model):
    id = models.AutoField(primary_key=True)
    term = models.CharField(max_length=512)
    mode = models.CharField(max_length=16)
    enabled = models.BooleanField()
    created_at = models.DateTimeField()

    class Meta:
        managed = False
        db_table = "keywords"


class V1Match(models.Model):
    id = models.AutoField(primary_key=True)
    source_id = models.IntegerField()
    dedup_id = models.CharField(max_length=255, unique=True)
    title = models.CharField(max_length=1024, default="")
    link = models.CharField(max_length=2048, default="")
    body = models.TextField(null=True)
    author = models.CharField(max_length=255, null=True)
    source_name = models.CharField(max_length=255, null=True)
    published_at = models.DateTimeField(null=True)
    fetched_at = models.DateTimeField()

    class Meta:
        managed = False
        db_table = "matches"


class V1AppState(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    value = models.CharField(max_length=512)

    class Meta:
        managed = False
        db_table = "app_state"
