from __future__ import annotations

import base64
import html
import logging
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol

import httpx

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)


class EmailSendError(RuntimeError):
    """Raised when sending a confirmation email fails."""


@dataclass
class EmailSendResult:
    provider: str
    provider_message_id: str
    already_sent: bool = False


def render_confirmation_email(
    *,
    business_name: str,
    customer_name: str,
    service_name: str,
    slot_label: str,
    language: str = "en-IN",
    calendar_link: str | None = None,
) -> tuple[str, str, str]:
    """Return (subject, plain_text, html_body) in EN, TE, or HI."""
    safe_biz = html.escape(business_name)
    safe_name = html.escape(customer_name or "Customer")
    safe_svc = html.escape(service_name)
    safe_slot = html.escape(slot_label)
    link_txt = f"\nCalendar link: {calendar_link}" if calendar_link else ""
    link_html = (
        f'<p><a href="{html.escape(calendar_link)}">View calendar invite</a></p>'
        if calendar_link
        else ""
    )

    if language == "te-IN":
        subject = f"అపాయింట్‌మెంట్ నిర్ధారణ — {business_name}"
        text = (
            f"నమస్కారం {customer_name or ''},\n\n"
            f"{business_name} లో మీ {service_name} అపాయింట్‌మెంట్ నిర్ధారించబడింది.\n"
            f"తేదీ & సమయం: {slot_label}{link_txt}\n\n"
            f"ఏవైనా మార్పులకు మమ్మల్ని సంప్రదించండి.\nధన్యవాదాలు!"
        )
        body_html = (
            f"<p>నమస్కారం {safe_name},</p>"
            f"<p><strong>{safe_biz}</strong> లో మీ <strong>{safe_svc}</strong> అపాయింట్‌మెంట్ నిర్ధారించబడింది.</p>"
            f"<p><strong>తేదీ & సమయం:</strong> {safe_slot}</p>{link_html}"
            f"<p>ధన్యవాదాలు!</p>"
        )
    elif language == "hi-IN":
        subject = f"अपॉइंटमेंट पुष्टि — {business_name}"
        text = (
            f"नमस्ते {customer_name or ''},\n\n"
            f"{business_name} में आपका {service_name} अपॉइंटमेंट कन्फर्म हो गया है।\n"
            f"तारीख और समय: {slot_label}{link_txt}\n\n"
            f"किसी भी बदलाव के लिए हमसे संपर्क करें।\nधन्यवाद!"
        )
        body_html = (
            f"<p>नमस्ते {safe_name},</p>"
            f"<p><strong>{safe_biz}</strong> में आपका <strong>{safe_svc}</strong> अपॉइंटमेंट कन्फर्म हो गया है।</p>"
            f"<p><strong>तारीख और समय:</strong> {safe_slot}</p>{link_html}"
            f"<p>धन्यवाद!</p>"
        )
    else:
        subject = f"Appointment Confirmed — {business_name}"
        text = (
            f"Hello {customer_name or 'there'},\n\n"
            f"Your {service_name} appointment with {business_name} is confirmed.\n"
            f"Date & time: {slot_label}{link_txt}\n\n"
            f"If you need to reschedule, please call us back.\nThank you!"
        )
        body_html = (
            f"<p>Hello {safe_name},</p>"
            f"<p>Your <strong>{safe_svc}</strong> appointment with <strong>{safe_biz}</strong> is confirmed.</p>"
            f"<p><strong>Date &amp; time:</strong> {safe_slot}</p>{link_html}"
            f"<p>If you need to reschedule, please call us back.</p><p>Thank you!</p>"
        )
    return subject, text, body_html


class EmailProvider(Protocol):
    async def send(
        self,
        *,
        to_email: str,
        subject: str,
        text_body: str,
        html_body: str,
        idempotency_key: str,
    ) -> EmailSendResult: ...


class MockEmailProvider:
    """In-memory provider for local tests; tracks idempotency keys to verify zero duplicates."""

    def __init__(self) -> None:
        self.sent: dict[str, dict] = {}
        self.fail_next_send: str | None = None
        self.send_call_count: int = 0

    async def send(
        self,
        *,
        to_email: str,
        subject: str,
        text_body: str,
        html_body: str,
        idempotency_key: str,
    ) -> EmailSendResult:
        if self.fail_next_send:
            msg = self.fail_next_send
            self.fail_next_send = None
            raise EmailSendError(msg)
        if idempotency_key in self.sent:
            return EmailSendResult(
                provider="mock",
                provider_message_id=self.sent[idempotency_key]["id"],
                already_sent=True,
            )
        self.send_call_count += 1
        msg_id = f"mock-email-{self.send_call_count}"
        self.sent[idempotency_key] = {
            "id": msg_id,
            "to": to_email,
            "subject": subject,
            "text": text_body,
            "html": html_body,
        }
        return EmailSendResult(provider="mock", provider_message_id=msg_id, already_sent=False)


class ResendEmailProvider:
    """Production Resend HTTP API client with native Idempotency-Key support."""

    API_URL = "https://api.resend.com/emails"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def send(
        self,
        *,
        to_email: str,
        subject: str,
        text_body: str,
        html_body: str,
        idempotency_key: str,
    ) -> EmailSendResult:
        clean_to = (to_email or "").strip().lower()
        if not clean_to or "@" not in clean_to or "." not in clean_to.split("@")[-1]:
            logger.warning("Email delivery skipped: invalid recipient email (key=%s)", idempotency_key)
            raise EmailSendError("Valid customer email address is required for confirmation")
        if clean_to == self.settings.email_from.strip().lower() or (
            self.settings.email_reply_to and clean_to == self.settings.email_reply_to.strip().lower()
        ):
            logger.warning("Email delivery blocked: recipient matches sender/reply-to (key=%s)", idempotency_key)
            raise EmailSendError("Customer recipient email cannot be EMAIL_FROM or EMAIL_REPLY_TO")
        if not self.settings.resend_api_key:
            logger.warning("Email delivery skipped: RESEND_API_KEY is not configured (key=%s)", idempotency_key)
            raise EmailSendError("RESEND_API_KEY is not configured")
        if not self.settings.email_from or "yourdomain" in self.settings.email_from.lower():
            logger.warning("Email delivery skipped: EMAIL_FROM is not configured (key=%s)", idempotency_key)
            raise EmailSendError("EMAIL_FROM is not configured with a verified sender domain")
        payload: dict = {
            "from": self.settings.email_from,
            "to": [to_email],
            "subject": subject,
            "text": text_body,
            "html": html_body,
        }
        if self.settings.email_reply_to:
            payload["reply_to"] = self.settings.email_reply_to
        headers = {
            "Authorization": f"Bearer {self.settings.resend_api_key}",
            "Content-Type": "application/json",
            "Idempotency-Key": idempotency_key[:250],
        }
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(self.API_URL, json=payload, headers=headers)
            if resp.status_code >= 400:
                logger.warning(
                    "Resend email delivery failed (status=%s, key=%s)",
                    resp.status_code,
                    idempotency_key,
                )
                raise EmailSendError(f"Resend API error {resp.status_code}")
            data = resp.json()
            msg_id = str(data.get("id", ""))
            logger.info("Resend email delivered (id=%s, key=%s)", msg_id, idempotency_key)
            return EmailSendResult(
                provider="resend",
                provider_message_id=msg_id,
                already_sent=False,
            )
        except EmailSendError:
            raise
        except Exception as exc:
            logger.warning("Resend email delivery error (key=%s): %s", idempotency_key, type(exc).__name__)
            raise EmailSendError(f"Email sending failed: {type(exc).__name__}") from exc


class GmailApiEmailProvider:
    """Optional Gmail API sender via OAuth2 refresh token."""

    SCOPES = ["https://www.googleapis.com/auth/gmail.send"]

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def send(
        self,
        *,
        to_email: str,
        subject: str,
        text_body: str,
        html_body: str,
        idempotency_key: str,
    ) -> EmailSendResult:
        import asyncio

        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        if not (
            self.settings.google_client_id
            and self.settings.google_client_secret
            and self.settings.google_refresh_token
        ):
            raise EmailSendError("Gmail API OAuth credentials are missing")

        def _send() -> str:
            creds = Credentials(
                token=None,
                refresh_token=self.settings.google_refresh_token,
                token_uri="https://oauth2.googleapis.com/token",
                client_id=self.settings.google_client_id,
                client_secret=self.settings.google_client_secret,
                scopes=self.SCOPES,
            )
            service = build("gmail", "v1", credentials=creds, cache_discovery=False)
            msg = EmailMessage()
            msg["To"] = to_email
            msg["From"] = self.settings.email_from
            msg["Subject"] = subject
            msg["X-Idempotency-Key"] = idempotency_key[:250]
            msg.set_content(text_body)
            msg.add_alternative(html_body, subtype="html")
            raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
            res = service.users().messages().send(userId="me", body={"raw": raw}).execute()
            return str(res.get("id", ""))

        try:
            msg_id = await asyncio.to_thread(_send)
            return EmailSendResult(provider="gmail", provider_message_id=msg_id, already_sent=False)
        except Exception as exc:
            logger.exception("Gmail API send failed")
            raise EmailSendError(f"Gmail API send failed: {exc}") from exc


_mock_email_singleton = MockEmailProvider()


def get_email_provider(settings: Settings | None = None) -> EmailProvider:
    s = settings or get_settings()
    if s.email_provider == "resend":
        return ResendEmailProvider(s)
    if s.email_provider == "gmail":
        return GmailApiEmailProvider(s)
    return _mock_email_singleton


def get_mock_email() -> MockEmailProvider:
    return _mock_email_singleton
