"""The one way the application sends email."""

import logging
from smtplib import SMTPException

import pytest
from django.core import mail

from rssphaser.core import mail as app_mail


def test_absolute_url_starts_with_the_public_base_url(settings):
    settings.PUBLIC_BASE_URL = "https://feeds.example.org/"
    assert app_mail.absolute_url("/admin/health/") == "https://feeds.example.org/admin/health/"


def test_subject_adds_the_prefix_and_flattens_the_line():
    assert app_mail.subject("You have been\n  invited") == "[RSSPhaser] You have been invited"


def test_send_delivers_text_and_html_to_the_recipients():
    sent = app_mail.send("Hello", "plain", to=["a@example.org"], html="<p>rich</p>")

    assert sent is True
    (message,) = mail.outbox
    assert message.subject == "[RSSPhaser] Hello"
    assert (message.to, message.body) == (["a@example.org"], "plain")
    assert message.alternatives[0].content == "<p>rich</p>"


def test_send_hides_bcc_recipients_from_each_other():
    app_mail.send("Alert", "text", bcc=["a@example.org", "b@example.org"])
    (message,) = mail.outbox
    assert (message.to, message.bcc) == ([], ["a@example.org", "b@example.org"])


@pytest.mark.parametrize("error", [OSError("connection refused"), SMTPException("refused")])
def test_send_reports_a_failure_instead_of_raising(monkeypatch, caplog, error):
    def refuse(self, *args, **kwargs):
        raise error

    monkeypatch.setattr("django.core.mail.message.EmailMessage.send", refuse)

    with caplog.at_level(logging.WARNING, "rssphaser.core.mail"):
        assert app_mail.send("Hello", "plain", to=["a@example.org"]) is False

    assert "Could not send the email" in caplog.text
    assert mail.outbox == []
