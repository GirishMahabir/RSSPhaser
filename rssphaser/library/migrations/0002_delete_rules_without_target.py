from django.db import migrations


def delete_rules_without_target(apps, schema_editor):
    """Such rules were invisible and could not be deleted, yet counted toward the quota."""
    apps.get_model("library", "AutoSaveRule").objects.filter(target__isnull=True).delete()


class Migration(migrations.Migration):
    dependencies = [("library", "0001_initial")]

    operations = [migrations.RunPython(delete_rules_without_target, migrations.RunPython.noop)]
