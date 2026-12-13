"""
Email verification code generation, hashing, cooldown, and verification service.
Used by both Registration Email Verification and Forgot Password flows.
"""

import datetime
import logging
import secrets
from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from .models import EmailVerificationCode

logger = logging.getLogger(__name__)

CODE_TTL_SECONDS = 600          # 10 minutes
RESEND_COOLDOWN_SECONDS = 60    # 60 seconds between resends
MAX_VERIFY_ATTEMPTS = 5         # Lock code after 5 wrong guesses


def get_resend_cooldown_remaining(email, purpose, session_token):
    """Return remaining cooldown seconds before a new code can be issued, or 0."""
    latest = (
        EmailVerificationCode.objects.filter(
            email__iexact=email,
            purpose=purpose,
            session_token=session_token,
        )
        .order_by('-created_at', '-id')
        .first()
    )
    if not latest:
        return 0
    elapsed = (timezone.now() - latest.created_at).total_seconds()
    remaining = int(RESEND_COOLDOWN_SECONDS - elapsed)
    return max(0, remaining)


def _send_verification_email(email, code, purpose, recipient_name=''):
    """Send the 6-digit verification code via Django's configured SMTP backend."""
    greeting = f"Hello {recipient_name}," if recipient_name else "Hello,"
    if purpose == EmailVerificationCode.PURPOSE_REGISTER:
        subject = "MSU-SND Room Reservation — Email Verification Code"
        body = (
            f"{greeting}\n\n"
            f"Thank you for registering with the MSU-SND Room Checker and Reservation System.\n\n"
            f"Your email verification code is: {code}\n\n"
            f"This code will expire in 10 minutes. If you did not request this account, "
            f"please ignore this email.\n\n"
            f"— MSU-SND Room Reservation System"
        )
    else:
        subject = "MSU-SND Room Reservation — Password Reset Verification Code"
        body = (
            f"{greeting}\n\n"
            f"We received a request to reset your password for the MSU-SND Room Checker "
            f"and Reservation System.\n\n"
            f"Your password reset verification code is: {code}\n\n"
            f"This code will expire in 10 minutes. If you did not request a password reset, "
            f"you can safely ignore this email.\n\n"
            f"— MSU-SND Room Reservation System"
        )

    send_mail(
        subject=subject,
        message=body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[email],
        fail_silently=False,
    )


def issue_verification_code(email, purpose, session_token, recipient_name='', send_email=True):
    """Issue a new 6-digit verification code and send it via Gmail SMTP.

    - Enforces RESEND_COOLDOWN_SECONDS per (email, purpose, session_token).
    - Invalidates any previous unused codes for the same (email, purpose).
    - Stores only a cryptographic hash of the code.
    - Returns (True, None) on success, or (False, error_message) on failure.
    """
    normalized_email = email.strip().lower()
    cooldown = get_resend_cooldown_remaining(normalized_email, purpose, session_token)
    if cooldown > 0:
        return False, f"Please wait {cooldown} seconds before requesting another code."

    raw_code = f"{secrets.randbelow(900000) + 100000:06d}"
    now = timezone.now()
    expires_at = now + datetime.timedelta(seconds=CODE_TTL_SECONDS)

    with transaction.atomic():
        # Invalidate all prior unused codes for this email and purpose
        EmailVerificationCode.objects.filter(
            email__iexact=normalized_email,
            purpose=purpose,
            is_used=False,
        ).update(is_used=True)

        record = EmailVerificationCode.objects.create(
            email=normalized_email,
            purpose=purpose,
            code_hash=make_password(raw_code),
            session_token=session_token,
            expires_at=expires_at,
        )

    if send_email:
        try:
            _send_verification_email(normalized_email, raw_code, purpose, recipient_name=recipient_name)
        except Exception:
            logger.warning("Failed to deliver %s verification email to %s", purpose, normalized_email)
            record.is_used = True
            record.save(update_fields=['is_used'])
            return False, (
                "We could not send the verification email right now. "
                "Please check your connection and try again."
            )

    return True, None


def verify_code(email, purpose, session_token, submitted_code):
    """Verify a submitted 6-digit code against the latest active record.

    Returns (True, None) if valid, or (False, error_message) otherwise.
    """
    normalized_email = email.strip().lower()
    cleaned_code = (submitted_code or '').strip()

    with transaction.atomic():
        record = (
            EmailVerificationCode.objects.select_for_update()
            .filter(
                email__iexact=normalized_email,
                purpose=purpose,
                session_token=session_token,
                is_used=False,
            )
            .order_by('-created_at', '-id')
            .first()
        )

        if not record:
            return False, "No active verification code found. Please request a new code."

        if timezone.now() > record.expires_at:
            record.is_used = True
            record.save(update_fields=['is_used'])
            return False, "This verification code has expired. Please request a new code."

        if record.attempts >= MAX_VERIFY_ATTEMPTS:
            record.is_used = True
            record.save(update_fields=['is_used'])
            return False, "Too many incorrect attempts. Please request a new verification code."

        if not check_password(cleaned_code, record.code_hash):
            record.attempts += 1
            if record.attempts >= MAX_VERIFY_ATTEMPTS:
                record.is_used = True
                record.save(update_fields=['attempts', 'is_used'])
                return False, "Too many incorrect attempts. Please request a new verification code."
            record.save(update_fields=['attempts'])
            remaining = MAX_VERIFY_ATTEMPTS - record.attempts
            return False, f"Incorrect verification code. {remaining} attempt(s) remaining."

        record.is_verified = True
        record.is_used = True
        record.save(update_fields=['is_verified', 'is_used'])
        return True, None
