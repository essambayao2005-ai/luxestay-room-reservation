"""
Views for user authentication and profile management.
Covers: register, login (with role-based redirect), logout (POST only),
and a profile page that also handles password changes.
"""

import secrets
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm, SetPasswordForm
from django.contrib.auth.hashers import make_password
from django.contrib.auth.views import LoginView, PasswordChangeView
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme

from .forms import (
    CustomAuthenticationForm,
    ForgotPasswordEmailForm,
    ProfileEditForm,
    RegisterForm,
    VerificationCodeForm,
)
from .models import EmailVerificationCode, Profile
from .permissions import get_profile
from .verification import (
    get_resend_cooldown_remaining,
    issue_verification_code,
    verify_code,
)

User = get_user_model()


# ---------------------------------------------------------------------------
# Register
# ---------------------------------------------------------------------------

def register(request):
    """Step 1 of registration: validate the form, store pending payload in the session,
    and send a 6-digit verification code to the user's Gmail address.
    No User or Profile is created until email verification succeeds.
    """
    if request.user.is_authenticated:
        return redirect('/manage/' if request.user.is_staff else '/')

    if request.method == 'POST':
        form = RegisterForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data['email']
            first_name = form.cleaned_data['first_name']
            session_token = secrets.token_urlsafe(24)

            sent, error_msg = issue_verification_code(
                email=email,
                purpose=EmailVerificationCode.PURPOSE_REGISTER,
                session_token=session_token,
                recipient_name=first_name,
            )
            if not sent:
                form.add_error(None, error_msg)
            else:
                request.session['pending_registration'] = {
                    'username': form.cleaned_data['username'],
                    'first_name': first_name,
                    'last_name': form.cleaned_data['last_name'],
                    'email': email,
                    'user_type': form.cleaned_data['user_type'],
                    'college_department': form.cleaned_data['college_department'],
                    'contact_number': form.cleaned_data.get('contact_number', ''),
                    'password_hash': make_password(form.cleaned_data['password1']),
                    'next_url': request.POST.get('next') or request.GET.get('next') or '',
                    'session_token': session_token,
                }
                request.session.modified = True
                messages.success(
                    request,
                    f"We sent a 6-digit verification code to {email}. "
                    "Please enter it below to complete your registration."
                )
                return redirect('accounts:register_verify')
    else:
        form = RegisterForm()

    return render(request, 'accounts/register.html', {
        'form': form,
        'page_title': 'Create Account',
        'next': request.GET.get('next', ''),
    })


def register_verify(request):
    """Step 2 of registration: verify the 6-digit email code (or resend with cooldown),
    then atomically create the User and Profile and log the user in.
    """
    if request.user.is_authenticated:
        return redirect('/manage/' if request.user.is_staff else '/')

    pending = request.session.get('pending_registration')
    if not pending or not pending.get('email') or not pending.get('session_token'):
        messages.error(request, "Your registration session has expired. Please fill out the form again.")
        return redirect('accounts:register')

    email = pending['email']
    session_token = pending['session_token']
    cooldown = get_resend_cooldown_remaining(
        email, EmailVerificationCode.PURPOSE_REGISTER, session_token
    )
    form = VerificationCodeForm()

    if request.method == 'POST':
        if 'resend' in request.POST:
            sent, error_msg = issue_verification_code(
                email=email,
                purpose=EmailVerificationCode.PURPOSE_REGISTER,
                session_token=session_token,
                recipient_name=pending.get('first_name', ''),
            )
            if sent:
                messages.success(request, f"A new verification code has been sent to {email}.")
            else:
                messages.error(request, error_msg)
            return redirect('accounts:register_verify')

        form = VerificationCodeForm(request.POST)
        if form.is_valid():
            ok, error_msg = verify_code(
                email=email,
                purpose=EmailVerificationCode.PURPOSE_REGISTER,
                session_token=session_token,
                submitted_code=form.cleaned_data['code'],
            )
            if not ok:
                form.add_error('code', error_msg)
            else:
                try:
                    with transaction.atomic():
                        if User.objects.filter(username__iexact=pending['username']).exists():
                            raise ValueError("Username was registered while awaiting verification.")
                        if User.objects.filter(email__iexact=email).exists():
                            raise ValueError("Email was registered while awaiting verification.")

                        user = User(
                            username=pending['username'],
                            first_name=pending['first_name'],
                            last_name=pending['last_name'],
                            email=email,
                            password=pending['password_hash'],
                            is_staff=False,
                            is_active=True,
                        )
                        user.save()

                        Profile.objects.create(
                            user=user,
                            user_type=pending['user_type'],
                            college_department=pending['college_department'],
                            contact_number=pending.get('contact_number', ''),
                        )

                    request.session.pop('pending_registration', None)
                    login(request, user)
                    messages.success(
                        request,
                        f"Welcome, {user.get_full_name() or user.username}! "
                        "Your email has been verified and your account has been created."
                    )

                    next_url = pending.get('next_url', '')
                    if next_url and not next_url.startswith('/manage') and url_has_allowed_host_and_scheme(
                        url=next_url,
                        allowed_hosts={request.get_host()},
                        require_https=request.is_secure(),
                    ):
                        return redirect(next_url)
                    return redirect('/')
                except ValueError as exc:
                    request.session.pop('pending_registration', None)
                    messages.error(request, str(exc))
                    return redirect('accounts:register')
                except Exception:
                    messages.error(
                        request,
                        "Account creation failed due to a system error. Please try again."
                    )

    return render(request, 'accounts/register_verify.html', {
        'form': form,
        'email': email,
        'cooldown_seconds': cooldown,
        'page_title': 'Verify Your Email',
    })


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------

class CustomLoginView(LoginView):
    """Django's built-in LoginView with role-safe account switching and redirects:
    1. redirect_authenticated_user=False — visiting /accounts/login/ allows switching
       accounts rather than trapping a user in a previous session.
    2. Switching accounts flushes the old session before binding the new user.
    3. Staff users always land on /manage/; non-staff go to safe ?next (excluding /manage/) or /.
    """
    template_name = 'accounts/login.html'
    authentication_form = CustomAuthenticationForm
    redirect_authenticated_user = False

    def form_valid(self, form):
        if self.request.user.is_authenticated:
            logout(self.request)
        return super().form_valid(form)

    def get_success_url(self):
        # Staff always land on the management dashboard
        if self.request.user.is_staff:
            return '/manage/'

        # For regular users, honour a safe ?next parameter (never /manage/)
        next_url = self.request.POST.get(
            'next',
            self.request.GET.get('next', '')
        )
        if next_url and not next_url.startswith('/manage') and url_has_allowed_host_and_scheme(
            url=next_url,
            allowed_hosts={self.request.get_host()},
            require_https=self.request.is_secure(),
        ):
            return next_url

        return settings.LOGIN_REDIRECT_URL  # '/'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['page_title'] = 'Sign In'
        ctx['next'] = self.request.GET.get('next', '')
        return ctx


# ---------------------------------------------------------------------------
# Logout
# ---------------------------------------------------------------------------

def logout_view(request):
    """Log the user out via POST only.

    GET requests are silently redirected to '/' without logging out.
    This prevents CSRF-based logout via a crafted link (section 10 requirement).
    """
    if request.method == 'POST':
        logout(request)
    return redirect('/')


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------

@login_required
def profile(request):
    """View and edit the logged-in user's profile information.

    Uses get_or_create so users who were created outside the registration form
    (e.g. admin1 via createsuperuser) do not crash with RelatedObjectDoesNotExist.

    email and user_type are LOCKED after registration — they are excluded from
    the form and cannot be changed through this view, even via crafted POST data.
    """
    user = request.user
    # get_or_create so admin1 / superusers without a Profile don't crash
    profile_obj, _ = Profile.objects.get_or_create(user=user)

    if request.method == 'POST':
        form = ProfileEditForm(
            request.POST,
            instance=profile_obj,
            user=user,
        )
        if form.is_valid():
            with transaction.atomic():
                # Update only unlocked User fields (name only — email is locked)
                user.first_name = form.cleaned_data['first_name']
                user.last_name = form.cleaned_data['last_name']
                user.save(update_fields=['first_name', 'last_name'])
                # Update Profile fields (user_type excluded — it is locked)
                profile = form.save(commit=False)
                # Re-assert the locked fields so POST injection has no effect
                profile.user_type = profile_obj.user_type
                profile.save()

            messages.success(request, "Your profile has been updated.")
            return redirect('accounts:profile')
    else:
        form = ProfileEditForm(instance=profile_obj, user=user)

    return render(request, 'accounts/profile.html', {
        'form': form,
        'profile': profile_obj,
        'page_title': 'My Profile',
    })


# ---------------------------------------------------------------------------
# Password Change (class-based so Django handles all edge cases)
# ---------------------------------------------------------------------------

class CustomPasswordChangeView(PasswordChangeView):
    """Password change form, reached from the profile page.

    On success, redirects back to the profile page and shows a toast message
    instead of the default /accounts/password_change/done/ page.
    Uses login_required indirectly: PasswordChangeView already requires login.
    """
    template_name = 'accounts/password_change.html'
    success_url = reverse_lazy('accounts:profile')

    def form_valid(self, form):
        messages.success(
            self.request,
            "Your password has been changed successfully."
        )
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['page_title'] = 'Change Password'
        return ctx


# ---------------------------------------------------------------------------
# Forgot Password / Email-Verified Password Reset
# ---------------------------------------------------------------------------

def forgot_password(request):
    """Step 1 of Forgot Password: accept Gmail username and issue a reset code
    without revealing whether the Gmail address is registered.
    """
    if request.method == 'POST':
        form = ForgotPasswordEmailForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data['email']
            session_token = secrets.token_urlsafe(24)
            user = User.objects.filter(email__iexact=email, is_active=True).first()

            if user:
                sent, error_msg = issue_verification_code(
                    email=email,
                    purpose=EmailVerificationCode.PURPOSE_PASSWORD_RESET,
                    session_token=session_token,
                    recipient_name=user.first_name,
                )
                if not sent:
                    form.add_error(None, error_msg)
                    return render(request, 'accounts/forgot_password.html', {
                        'form': form,
                        'page_title': 'Forgot Password',
                    })

            request.session['password_reset'] = {
                'email': email,
                'session_token': session_token,
                'verified': False,
            }
            request.session.modified = True
            messages.info(
                request,
                "If an active account is associated with that Gmail address, "
                "a 6-digit verification code has been sent."
            )
            return redirect('accounts:forgot_password_verify')
    else:
        form = ForgotPasswordEmailForm()

    return render(request, 'accounts/forgot_password.html', {
        'form': form,
        'page_title': 'Forgot Password',
    })


def forgot_password_verify(request):
    """Step 2 of Forgot Password: verify the 6-digit reset code."""
    reset_state = request.session.get('password_reset')
    if not reset_state or not reset_state.get('email') or not reset_state.get('session_token'):
        messages.error(request, "Your password reset session has expired. Please enter your Gmail address.")
        return redirect('accounts:forgot_password')

    email = reset_state['email']
    session_token = reset_state['session_token']
    cooldown = get_resend_cooldown_remaining(
        email, EmailVerificationCode.PURPOSE_PASSWORD_RESET, session_token
    )
    form = VerificationCodeForm()

    if request.method == 'POST':
        if 'resend' in request.POST:
            user = User.objects.filter(email__iexact=email, is_active=True).first()
            if user:
                sent, error_msg = issue_verification_code(
                    email=email,
                    purpose=EmailVerificationCode.PURPOSE_PASSWORD_RESET,
                    session_token=session_token,
                    recipient_name=user.first_name,
                )
                if not sent:
                    messages.error(request, error_msg)
                    return redirect('accounts:forgot_password_verify')
            messages.info(
                request,
                "If an active account is associated with that Gmail address, "
                "a new verification code has been sent."
            )
            return redirect('accounts:forgot_password_verify')

        form = VerificationCodeForm(request.POST)
        if form.is_valid():
            ok, error_msg = verify_code(
                email=email,
                purpose=EmailVerificationCode.PURPOSE_PASSWORD_RESET,
                session_token=session_token,
                submitted_code=form.cleaned_data['code'],
            )
            if not ok:
                form.add_error('code', error_msg)
            else:
                reset_state['verified'] = True
                request.session['password_reset'] = reset_state
                request.session.modified = True
                messages.success(request, "Email verified. Please enter your new password below.")
                return redirect('accounts:forgot_password_reset')

    return render(request, 'accounts/forgot_password_verify.html', {
        'form': form,
        'email': email,
        'cooldown_seconds': cooldown,
        'page_title': 'Verify Reset Code',
    })


def forgot_password_reset(request):
    """Step 3 of Forgot Password: set new password only after verified email code."""
    reset_state = request.session.get('password_reset')
    if (
        not reset_state
        or not reset_state.get('verified')
        or not reset_state.get('email')
        or not reset_state.get('session_token')
    ):
        messages.error(request, "Please verify your Gmail address before resetting your password.")
        return redirect('accounts:forgot_password')

    email = reset_state['email']
    session_token = reset_state['session_token']
    verified_record_exists = EmailVerificationCode.objects.filter(
        email__iexact=email,
        purpose=EmailVerificationCode.PURPOSE_PASSWORD_RESET,
        session_token=session_token,
        is_verified=True,
    ).exists()

    if not verified_record_exists:
        request.session.pop('password_reset', None)
        messages.error(request, "Verification session is invalid. Please start again.")
        return redirect('accounts:forgot_password')

    user = User.objects.filter(email__iexact=email, is_active=True).first()
    if not user:
        request.session.pop('password_reset', None)
        messages.error(request, "Unable to reset password for this account.")
        return redirect('accounts:forgot_password')

    if request.method == 'POST':
        form = SetPasswordForm(user, request.POST)
        if form.is_valid():
            with transaction.atomic():
                form.save()
                EmailVerificationCode.objects.filter(
                    email__iexact=email,
                    purpose=EmailVerificationCode.PURPOSE_PASSWORD_RESET,
                ).update(is_used=True)
            request.session.pop('password_reset', None)
            messages.success(
                request,
                "Your password has been reset successfully. You can now sign in with your new password."
            )
            return redirect('accounts:login')
    else:
        form = SetPasswordForm(user)

    return render(request, 'accounts/forgot_password_reset.html', {
        'form': form,
        'email': email,
        'page_title': 'Set New Password',
    })
