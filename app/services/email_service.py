import logging
import smtplib
from email.message import EmailMessage

from app.config import settings

logger = logging.getLogger("staylocal.email")


def send_email(to_email: str, subject: str, body: str) -> bool:
    """Send email via configured SMTP, never logging message or recipient data."""
    if not settings.smtp_is_configured:
        logger.warning("Email delivery is not configured; notification was not sent.")
        return False

    msg = EmailMessage()
    msg["From"] = settings.email_from
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)

    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as server:
            server.starttls()
            server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(msg)
    except Exception:
        # SMTP exceptions may include recipient addresses or message metadata.
        # Report the failure without logging exception details or message content.
        logger.error("Email delivery failed; notification was not sent.")
        return False
    return True
