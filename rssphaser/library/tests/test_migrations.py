import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

# Accounts is held back too: later accounts migrations add required columns that the older
# library state knows nothing about.
BEFORE = [("library", "0001_initial"), ("accounts", "0003_workspace_general_list")]
AFTER = [("library", "0003_rules_need_a_target")]


def migrate_to(targets):
    executor = MigrationExecutor(connection)
    executor.migrate(targets)
    return executor.loader.project_state(targets).apps


@pytest.fixture
def latest_schema_afterwards():
    """Leave the database fully migrated for the tests that follow."""
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("latest_schema_afterwards")
def test_rules_without_target_are_deleted_and_the_others_kept():
    old_apps = migrate_to(BEFORE)
    workspace_model = old_apps.get_model("accounts", "Workspace")
    collection_model = old_apps.get_model("library", "Collection")
    rule_model = old_apps.get_model("library", "AutoSaveRule")
    workspace = workspace_model.objects.create(kind="team", name="Home", slug="home")
    collection = collection_model.objects.create(workspace=workspace, name="Reading", name_key="r")
    kept = rule_model.objects.create(workspace=workspace, name="Kept", target=collection)
    rule_model.objects.create(workspace=workspace, name="Orphan", target=None)

    new_apps = migrate_to(AFTER)

    rules = new_apps.get_model("library", "AutoSaveRule").objects.all()
    assert [rule.pk for rule in rules] == [kept.pk]
