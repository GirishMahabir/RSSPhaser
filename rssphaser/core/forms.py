def error_messages(form) -> list[str]:
    """Every error message of a form, field by field."""
    messages = []
    for field_errors in form.errors.values():
        messages.extend(field_errors)
    return messages


def error_text(form) -> str:
    """Every error message of a form joined into one line, for a flash message."""
    return " ".join(error_messages(form))
