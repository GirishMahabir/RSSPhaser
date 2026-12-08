"""Routes the v1 models to the "v1" database, read-only, and keeps them out of migrations."""

V1_ALIAS = "v1"
V1_APP_LABEL = "legacy_v1"


class V1WriteRefused(Exception):
    """Something tried to write to the v1 database, which v2 only ever reads."""


class V1Router:
    def db_for_read(self, model, **hints):
        return V1_ALIAS if model._meta.app_label == V1_APP_LABEL else None

    def db_for_write(self, model, **hints):
        if model._meta.app_label == V1_APP_LABEL:
            raise V1WriteRefused(f"{model.__name__} is read-only: v2 never writes to v1 data")
        return None

    def allow_relation(self, obj1, obj2, **hints):
        return None

    def allow_migrate(self, db, app_label, model_name=None, **hints):
        # v1 tables come from the restored dump; no v2 table belongs in that database.
        if app_label == V1_APP_LABEL or db == V1_ALIAS:
            return False
        return None
