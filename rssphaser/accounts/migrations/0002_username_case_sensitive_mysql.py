from django.db import migrations


def make_username_case_sensitive(apps, schema_editor):
    """Match SQLite and PostgreSQL, where "Ann" and "ann" are different usernames.

    MariaDB/MySQL default collations compare case-insensitively, which would make the unique
    username index reject "ann" once "Ann" exists.
    """
    if schema_editor.connection.vendor != "mysql":
        return
    schema_editor.execute(
        "ALTER TABLE accounts_user MODIFY username varchar(150) "
        "CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL"
    )


class Migration(migrations.Migration):
    atomic = False  # MySQL DDL cannot run in a transaction
    dependencies = [("accounts", "0001_initial")]

    operations = [migrations.RunPython(make_username_case_sensitive, migrations.RunPython.noop)]
