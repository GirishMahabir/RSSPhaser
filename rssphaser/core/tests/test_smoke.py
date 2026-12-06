from django.core.management import call_command


def test_system_check_passes(db):
    call_command("check")
