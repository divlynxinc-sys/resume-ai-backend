import logging
import os
import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Optional

import httpx
import resend

logger = logging.getLogger(__name__)

def _load_template(template_name: str) -> str:
    base_dir = Path(__file__).resolve().parent.parent
    template_path = base_dir / "email_templates" / template_name
    try:
        return template_path.read_text(encoding="utf-8").replace(
            "{{YEAR}}", str(datetime.now(timezone.utc).year)
        )
    except FileNotFoundError:
        return "<html><body><p>Your code is: <strong>{{OTP_CODE}}</strong></p></body></html>"


def _send_via_resend(to_email: str, subject: str, html_body: str) -> bool:
    api_key = os.getenv("RESEND_API_KEY")
    if not api_key:
        return False
    try:
        resend.api_key = api_key
        from_email = os.getenv("RESEND_FROM_EMAIL", "JobSynkai <noreply@jobsynk.co>")
        resend.Emails.send({
            "from": from_email,
            "to": [to_email],
            "subject": subject,
            "html": html_body,
        })
        return True
    except Exception as e:
        # Common in test/sandbox setups: Resend's `onboarding@resend.dev` sender can
        # only deliver to the account owner's verified email, so any other recipient
        # raises here. Never let an email-provider failure crash the request — fall
        # through to SMTP, then to the dev-console fallback.
        print(f"[email] Resend send failed for {to_email}: {e}")
        return False


def _send_via_smtp(to_email: str, subject: str, html_body: str, plain_text: str, *, report_error: bool = True) -> bool:
    smtp_host = os.getenv("SMTP_HOST")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    smtp_user = os.getenv("SMTP_USERNAME")
    smtp_password = os.getenv("SMTP_PASSWORD")
    from_email = os.getenv("SMTP_FROM_EMAIL")
    use_tls = os.getenv("SMTP_USE_TLS", "true").lower() == "true"

    if not smtp_host or not smtp_user or not smtp_password or not from_email:
        return False

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_email
    msg["To"] = to_email
    msg.set_content(plain_text)
    msg.add_alternative(html_body, subtype="html")

    try:
        # timeout prevents a hung SMTP connection from blocking the request thread.
        with smtplib.SMTP(host=smtp_host, port=smtp_port, timeout=15) as server:
            if use_tls:
                server.starttls()
            server.login(smtp_user, smtp_password)
            server.send_message(msg)
        return True
    except Exception as e:
        if report_error:
            print(f"[email] SMTP send failed for {to_email}: {e}")
        else:
            logger.warning("Signup email SMTP delivery failed (%s)", type(e).__name__)
        return False


def send_otp_email(to_email: str, otp_code: str, *, subject: Optional[str] = None, template: str = "otp_login.html") -> None:
    html_template = _load_template(template)
    html_body = html_template.replace("{{OTP_CODE}}", otp_code)
    final_subject = subject or "Your Jobsynk AI verification code"
    plain_text = f"Your verification code is: {otp_code}"

    # Try Resend first, fall back to SMTP, then dev console
    if _send_via_resend(to_email, final_subject, html_body):
        return
    if _send_via_smtp(to_email, final_subject, html_body, plain_text):
        return

    print(f"[DEV] OTP for {to_email}: {otp_code}")


def send_signup_otp_email(to_email: str, code: str, expiry_minutes: int, delivery_id: str) -> bool:
    html = _load_template("otp_signup.html").replace("{{OTP_CODE}}", code)
    html = html.replace("{{EXPIRY_MINUTES}}", str(expiry_minutes))
    subject = "Verify your email - Jobsynk AI"
    text = f"Your verification code is: {code}\nThis code expires in {expiry_minutes} minutes."
    return _deliver_signup_email(to_email, subject, html, text, delivery_id)


def send_signup_existing_account_email(to_email: str, login_url: str, reset_url: str, delivery_id: str) -> bool:
    """Sent instead of a code when someone starts signup with an address that already has an account."""
    html = _load_template("signup_existing_account.html").replace("{{LOGIN_URL}}", login_url).replace("{{RESET_URL}}", reset_url)
    text = (
        "Someone, probably you, tried to sign up with this email address, but it already has a Jobsynk AI account.\n"
        f"Sign in: {login_url}\nForgot your password: {reset_url}\n"
        "If this was not you, you can ignore this email."
    )
    return _deliver_signup_email(to_email, "You already have a Jobsynk AI account", html, text, delivery_id)


def _deliver_signup_email(to_email: str, subject: str, html: str, text: str, delivery_id: str) -> bool:
    """Both signup mails take this one path, so the two cases cost the same time and fail the same way."""
    api_key = os.getenv("RESEND_API_KEY")
    if api_key:
        try:
            result = httpx.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {api_key}", "Idempotency-Key": delivery_id},
                json={"from": os.getenv("RESEND_FROM_EMAIL", "JobSynkai <noreply@jobsynk.co>"),
                      "to": [to_email], "subject": subject, "html": html, "text": text},
                timeout=8.0,
            )
        except httpx.HTTPError as exc:
            logger.warning("Signup email Resend request failed (%s)", type(exc).__name__)
            return False
        if result.is_success:
            return True
        logger.warning("Signup email Resend returned HTTP %s", result.status_code)
        if result.status_code in (408, 409) or result.status_code >= 500:
            return False
    try:
        delivered = _send_via_smtp(to_email, subject, html, text, report_error=False)
    except ValueError:
        logger.error("Signup email SMTP configuration is invalid")
        return False
    if not delivered:
        logger.error("Signup email delivery unavailable after checking configured providers")
    return delivered


def send_password_reset_email(to_email: str, reset_link: str) -> None:
    html_template = _load_template("password_reset.html")
    html_body = html_template.replace("{{RESET_LINK}}", reset_link)
    subject = "Reset your Jobsynk AI password"
    plain_text = f"Reset your password: {reset_link}\nThis link expires in 30 minutes."

    if _send_via_resend(to_email, subject, html_body):
        return
    if _send_via_smtp(to_email, subject, html_body, plain_text):
        return

    print(f"[DEV] Password reset link for {to_email}: {reset_link}")


def send_password_changed_email(to_email: str) -> None:
    html_body = (
        "<html><body style=\"font-family:sans-serif\">"
        "<p>Your Jobsynk AI password was just changed.</p>"
        "<p>If this wasn't you, contact support immediately.</p>"
        "</body></html>"
    )
    subject = "Your Jobsynk AI password was changed"
    plain_text = "Your Jobsynk AI password was just changed. If this wasn't you, contact support immediately."

    if _send_via_resend(to_email, subject, html_body):
        return
    if _send_via_smtp(to_email, subject, html_body, plain_text):
        return

    print(f"[DEV] Password-changed notice for {to_email}")
