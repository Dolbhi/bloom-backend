from unittest.mock import Mock, patch

from django.core.exceptions import ImproperlyConfigured
from django.core.mail import EmailMessage
from django.test import SimpleTestCase, override_settings

from config.settings import validate_email_config
from core.smtp import EmailDeliveryError, send

SMTP_BACKEND = "django.core.mail.backends.smtp.EmailBackend"


def make_message():
    return EmailMessage(
        subject="Verify your email",
        body="Click the link.",
        from_email="Bloom <no-reply@bloom.app>",
        to=["jane@example.com"],
    )


class SendEmailTests(SimpleTestCase):
    @patch("core.smtp.get_connection")
    def test_creates_connection_with_configured_timeout(self, get_connection):
        connection = Mock()
        get_connection.return_value = connection
        message = make_message()
        message.send = Mock(return_value=1)

        with override_settings(EMAIL_TIMEOUT=7):
            sent = send(message)

        get_connection.assert_called_once_with(timeout=7)
        self.assertEqual(sent, 1)
        self.assertIs(message.connection, connection)

    @patch("core.smtp.get_connection")
    def test_reuses_supplied_connection(self, get_connection):
        connection = Mock()
        message = make_message()
        message.send = Mock(return_value=1)

        send(message, connection=connection)

        get_connection.assert_not_called()
        self.assertIs(message.connection, connection)

    @patch("core.smtp.get_connection")
    def test_logs_successful_delivery(self, get_connection):
        get_connection.return_value = Mock()
        message = make_message()
        message.send = Mock(return_value=1)

        with self.assertLogs("core.smtp", level="INFO") as logs:
            send(message)

        self.assertIn("jane@example.com", "\n".join(logs.output))

    @patch("core.smtp.get_connection")
    def test_warns_when_backend_sends_nothing(self, get_connection):
        get_connection.return_value = Mock()
        message = make_message()
        message.send = Mock(return_value=0)

        with self.assertLogs("core.smtp", level="WARNING") as logs:
            sent = send(message)

        self.assertEqual(sent, 0)
        self.assertIn("jane@example.com", "\n".join(logs.output))

    @override_settings(SMTP_FAIL_SILENTLY=True)
    @patch("core.smtp.get_connection")
    def test_failure_is_swallowed_when_silent(self, get_connection):
        get_connection.return_value = Mock()
        message = make_message()
        message.send = Mock(side_effect=OSError("connection refused"))

        with self.assertLogs("core.smtp", level="ERROR"):
            sent = send(message)

        self.assertEqual(sent, 0)

    @override_settings(SMTP_FAIL_SILENTLY=False)
    @patch("core.smtp.get_connection")
    def test_failure_raises_when_not_silent(self, get_connection):
        get_connection.return_value = Mock()
        message = make_message()
        message.send = Mock(side_effect=OSError("connection refused"))

        with self.assertLogs("core.smtp", level="ERROR"):
            with self.assertRaises(EmailDeliveryError):
                send(message)

    @override_settings(SMTP_FAIL_SILENTLY=True)
    @patch("core.smtp.get_connection")
    def test_failure_is_logged_with_context(self, get_connection):
        get_connection.return_value = Mock()
        message = make_message()
        message.send = Mock(side_effect=OSError("boom"))

        with self.assertLogs("core.smtp", level="ERROR") as logs:
            send(message)

        output = "\n".join(logs.output)
        self.assertIn("Verify your email", output)
        self.assertIn("jane@example.com", output)


class EmailConfigurationTests(SimpleTestCase):
    def test_rejects_tls_and_ssl_together(self):
        with self.assertRaises(ImproperlyConfigured):
            validate_email_config(SMTP_BACKEND, "smtp.example.com", True, True, True)

    def test_smtp_requires_host_in_production(self):
        with self.assertRaises(ImproperlyConfigured):
            validate_email_config(SMTP_BACKEND, "", True, False, False)

    def test_smtp_allows_missing_host_in_debug(self):
        validate_email_config(SMTP_BACKEND, "", True, False, True)

    def test_non_smtp_backend_needs_no_host(self):
        validate_email_config(
            "django.core.mail.backends.console.EmailBackend", "", False, False, False
        )

    def test_valid_smtp_configuration_passes(self):
        validate_email_config(SMTP_BACKEND, "smtp.example.com", True, False, False)
