from django.conf import settings
from django.db import models


class Profile(models.Model):
    USER_TYPES = [
        ('student', 'Student / Organization Officer'),
        ('faculty', 'Faculty / Instructor'),
    ]

    COLLEGE_CHOICES = [
        ('College of Computer Studies', 'College of Computer Studies'),
        ('College of Education', 'College of Education'),
        ('College of Agriculture', 'College of Agriculture'),
    ]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name='profile')
    user_type = models.CharField(max_length=20, choices=USER_TYPES, default='student')
    college_department = models.CharField(max_length=100, blank=True)
    contact_number = models.CharField(max_length=20, blank=True)

    def __str__(self):
        return f"{self.user.username} ({self.get_user_type_display()})"


class EmailVerificationCode(models.Model):
    """Stores hashed, expiring 6-digit verification codes for registration
    and password reset, scoped to a specific purpose and browser session token.
    """

    PURPOSE_REGISTER = 'register'
    PURPOSE_PASSWORD_RESET = 'password_reset'
    PURPOSE_CHOICES = [
        (PURPOSE_REGISTER, 'Registration Verification'),
        (PURPOSE_PASSWORD_RESET, 'Password Reset'),
    ]

    email = models.EmailField(db_index=True)
    purpose = models.CharField(max_length=20, choices=PURPOSE_CHOICES, db_index=True)
    code_hash = models.CharField(max_length=128)
    session_token = models.CharField(max_length=64, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    is_used = models.BooleanField(default=False)
    is_verified = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f"{self.email} [{self.purpose}] (verified={self.is_verified}, used={self.is_used})"