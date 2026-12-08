"""Keep secrets out of logs: some links carry a secret in the URL path.

Each entry of SECRET_PATHS names one such link. To protect another, add one line.
"""

import re

# Fixed patterns, no user input. The keys use the characters of the tokens that Django, allauth
# and secrets.token_urlsafe produce (letters, digits, "-", "_" and ":").
SECRET_PATHS = (
    # The feed address a reader subscribes to.
    (re.compile(r"/f/[\w-]+/"), "/f/[redacted]/"),
    # Invitations and password resets: whoever holds the key can set the password.
    (
        re.compile(r"/accounts/password/reset/key/[^/\s]+/"),
        "/accounts/password/reset/key/[redacted]/",
    ),
    # The link in an email-confirmation message.
    (re.compile(r"/accounts/confirm-email/[\w:-]+/"), "/accounts/confirm-email/[redacted]/"),
)


def redact(text: str) -> str:
    """Replace the secret in every link of SECRET_PATHS found in ``text``."""
    for pattern, placeholder in SECRET_PATHS:
        text = pattern.sub(placeholder, text)
    return text
