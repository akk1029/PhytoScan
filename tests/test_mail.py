"""Sending email, and the send-test-email command."""


def test_console_backend_only_logs(app):
    r = app.test_cli_runner().invoke(args=["send-test-email", "someone@example.com"])
    assert r.exit_code == 0 and "MAIL_BACKEND is console" in r.output
    assert app.extensions["sent_emails"][-1]["to"] == "someone@example.com"


def test_smtp_failure_is_reported_not_hidden(make_app):
    app = make_app(MAIL_BACKEND="smtp", SMTP_HOST="127.0.0.1", SMTP_PORT=9, SMTP_STARTTLS=False)
    r = app.test_cli_runner().invoke(args=["send-test-email", "someone@example.com"])
    assert r.exit_code != 0 and "Not sent:" in r.output


def test_sign_up_survives_a_mail_outage(make_app):
    """A broken mail server is logged; it never breaks sign-up."""
    app = make_app(MAIL_BACKEND="smtp", SMTP_HOST="127.0.0.1", SMTP_PORT=9, SMTP_STARTTLS=False)
    r = app.test_client().post("/auth/signup", json={"email": "a@example.com", "display_name": "A",
                                                     "password": "correct horse battery"})
    assert r.status_code == 200
