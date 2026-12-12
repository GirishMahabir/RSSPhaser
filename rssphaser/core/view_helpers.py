"""What views of any app share: reporting form and service errors as messages."""

from django.contrib import messages

from rssphaser.core.forms import error_messages


def report_invalid(request, form) -> None:
    """Show every error of an invalid form as an error message."""
    for message in error_messages(form):
        messages.error(request, message)


def report_refused(request, error) -> None:
    """Show why a service refused (its ValidationError) as an error message."""
    for message in error.messages:
        messages.error(request, message)
