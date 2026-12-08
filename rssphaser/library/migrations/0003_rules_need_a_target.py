import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    # Its own migration: PostgreSQL refuses to alter a table whose rows were deleted in the same
    # transaction while their foreign key checks are still pending.
    dependencies = [("library", "0002_delete_rules_without_target")]

    operations = [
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
