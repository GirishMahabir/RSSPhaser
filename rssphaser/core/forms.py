def error_text(form) -> str:
    """Every error message of a form joined into one line, for a flash message."""
    texts = []
    for field_errors in form.errors.values():
        texts.extend(field_errors)
    return " ".join(texts)
