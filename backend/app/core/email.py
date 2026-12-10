"""Email delivery interface and implementations (NoOp for dev/test, Manual for closed beta, SMTP for production)."""
from __future__ import annotations

import smtplib
from email.message import EmailMessage
from typing import Protocol

from app.config import Settings


class EmailSender(Protocol):
    def send_verification_email(self, email: str, token: str) -> None: ...
    def send_password_reset_email(self, email: str, token: str) -> None: ...


class NoOpEmailSender:
    """Development/test sender (never logs tokens or user PII; disallowed in production)."""

    def send_verification_email(self, email: str, token: str) -> None:
        return None

    def send_password_reset_email(self, email: str, token: str) -> None:
        return None


class ManualEmailSender:
    """Closed-beta manual verification sender (allowed in production; sends and logs nothing)."""

    def send_verification_email(self, email: str, token: str) -> None:
        return None

    def send_password_reset_email(self, email: str, token: str) -> None:
        return None


class SmtpEmailSender:
    """SMTP email provider configured strictly via environment variables."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        from_email: str,
        base_url: str,
        username: str = "",
        password: str = "",
        use_tls: bool = True,
        timeout: float = 10.0,
    ) -> None:
        if not host.strip():
            raise ValueError("SMTP_HOST must be configured for SmtpEmailSender.")
        if not from_email.strip():
            raise ValueError("SMTP_FROM_EMAIL must be configured for SmtpEmailSender.")
        self.host = host.strip()
        self.port = port
        self.from_email = from_email.strip()
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.use_tls = use_tls
        self.timeout = timeout

    def _send(self, *, to_email: str, subject: str, body: str) -> None:
        msg = EmailMessage()
        msg["From"] = self.from_email
        msg["To"] = to_email
        msg["Subject"] = subject
        msg.set_content(body)

        with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as server:
            if self.use_tls:
                server.starttls()
            if self.username:
                server.login(self.username, self.password)
            server.send_message(msg)

    def send_verification_email(self, email: str, token: str) -> None:
        link = f"{self.base_url}/verify-email?token={token}"
        self._send(
            to_email=email,
            subject="AFTERHOURS — Xác minh địa chỉ email của bạn",
            body=(
                "Chào bạn,\n\n"
                "Vui lòng xác minh địa chỉ email để hoàn tất tài khoản AFTERHOURS:\n"
                f"{link}\n\n"
                "Liên kết có hiệu lực trong 24 giờ. Nếu bạn không yêu cầu, hãy bỏ qua email này.\n"
            ),
        )

    def send_password_reset_email(self, email: str, token: str) -> None:
        link = f"{self.base_url}/reset-password?token={token}"
        self._send(
            to_email=email,
            subject="AFTERHOURS — Đặt lại mật khẩu",
            body=(
                "Chào bạn,\n\n"
                "Sử dụng liên kết sau để đặt lại mật khẩu tài khoản AFTERHOURS:\n"
                f"{link}\n\n"
                "Liên kết có hiệu lực trong 1 giờ. Nếu bạn không yêu cầu, hãy bỏ qua email này.\n"
            ),
        )


def build_email_sender(settings: Settings) -> EmailSender:
    if settings.email_provider == "smtp":
        return SmtpEmailSender(
            host=settings.smtp_host,
            port=settings.smtp_port,
            from_email=settings.smtp_from_email,
            base_url=settings.app_base_url,
            username=settings.smtp_user,
            password=settings.smtp_password,
            use_tls=settings.smtp_use_tls,
        )
    if settings.email_provider == "manual":
        return ManualEmailSender()
    if settings.app_env == "production":
        raise RuntimeError(
            "EMAIL_PROVIDER=noop cannot be used when APP_ENV=production; configure SMTP or EMAIL_PROVIDER=manual."
        )
    return NoOpEmailSender()
