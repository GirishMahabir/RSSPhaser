import django.db.models.deletion
from django.db import migrations, models


def delete_rules_without_target(apps, schema_editor):
    """Such rules were invisible and could not be deleted, yet counted toward the quota."""
    apps.get_model("library", "AutoSaveRule").objects.filter(target__isnull=True).delete()


class Migration(migrations.Migration):
    # PostgreSQL refuses to alter a table whose rows were deleted in the same transaction while
    # their foreign key checks are still pending.
    atomic = False
    dependencies = [("library", "0001_initial")]

    operations = [
        migrations.RunPython(delete_rules_without_target, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="autosaverule",
            name="target",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="auto_save_rules",
                to="library.collection",
            ),
        ),
    ]
