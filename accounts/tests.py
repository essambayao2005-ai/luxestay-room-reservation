"""
Tests for accounts Phase 4A: register, login, logout, profile.

Each test method has a one-line docstring explaining what it verifies.
Run with: python manage.py test accounts
"""

import datetime
import re
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import EmailVerificationCode, Profile

User = get_user_model()


def _extract_code_from_outbox():
    """Extract the 6-digit verification code from the latest email in mail.outbox."""
    body = mail.outbox[-1].body
    match = re.search(r'\b(\d{6})\b', body)
    return match.group(1) if match else ''


class RegisterViewTests(TestCase):
    """Tests for the /accounts/register/ and /accounts/register/verify/ views."""

    def _valid_register_payload(self, **overrides):
        data = {
            'username': 'newuser',
            'first_name': 'New',
            'last_name': 'User',
            'email': 'newuser@gmail.com',
            'user_type': 'student',
            'college_department': 'College of Computer Studies',
            'contact_number': '09123456789',
            'password1': 'Str0ngP@ss!',
            'password2': 'Str0ngP@ss!',
        }
        data.update(overrides)
        return data

    def test_register_requires_verification_before_creating_account(self):
        """Step 1 sends code and does NOT create User until code is verified."""
        resp = self.client.post(reverse('accounts:register'), self._valid_register_payload())
        self.assertRedirects(resp, reverse('accounts:register_verify'), fetch_redirect_response=False)
        # User must NOT exist before verification
        self.assertFalse(User.objects.filter(username='newuser').exists())
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['newuser@gmail.com'])

        code = _extract_code_from_outbox()
        self.assertEqual(len(code), 6)

        # Step 2: verify code -> creates User + Profile and logs in
        verify_resp = self.client.post(reverse('accounts:register_verify'), {'code': code})
        self.assertRedirects(verify_resp, '/', fetch_redirect_response=False)

        user = User.objects.get(username='newuser')
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_staff)
        self.assertTrue(Profile.objects.filter(user=user).exists())
        self.assertEqual(user.profile.user_type, 'student')
        self.assertEqual(user.profile.college_department, 'College of Computer Studies')
        self.assertIn('_auth_user_id', self.client.session)

        # Confirm user can log out and log back in with the saved password
        self.client.post(reverse('accounts:logout'))
        login_ok = self.client.login(username='newuser', password='Str0ngP@ss!')
        self.assertTrue(login_ok)

    def test_register_rejects_non_gmail_domains(self):
        """Registration rejects @yahoo.com, @outlook.com, and institutional domains."""
        for bad_email in ('user@yahoo.com', 'user@outlook.com', 'user@msu.edu.ph', 'notanemail'):
            resp = self.client.post(
                reverse('accounts:register'),
                self._valid_register_payload(username='badmailuser', email=bad_email),
            )
            self.assertEqual(resp.status_code, 200)
            html = resp.content.decode()
            self.assertTrue(
                'Only @gmail.com email addresses are allowed.' in html
                or 'Enter a valid email address.' in html
            )
            self.assertFalse(User.objects.filter(username='badmailuser').exists())
            self.assertEqual(len(mail.outbox), 0)

    def test_register_wrong_and_expired_code_rejected(self):
        """Wrong or expired verification codes do not create the account."""
        self.client.post(reverse('accounts:register'), self._valid_register_payload())
        real_code = _extract_code_from_outbox()
        wrong_code = '000000' if real_code != '000000' else '111111'

        resp_wrong = self.client.post(reverse('accounts:register_verify'), {'code': wrong_code})
        self.assertEqual(resp_wrong.status_code, 200)
        self.assertIn('Incorrect verification code', resp_wrong.content.decode())
        self.assertFalse(User.objects.filter(username='newuser').exists())

        # Expire the code
        EmailVerificationCode.objects.filter(email='newuser@gmail.com').update(
            expires_at=timezone.now() - datetime.timedelta(minutes=1)
        )
        resp_exp = self.client.post(reverse('accounts:register_verify'), {'code': real_code})
        self.assertEqual(resp_exp.status_code, 200)
        self.assertIn('expired', resp_exp.content.decode())
        self.assertFalse(User.objects.filter(username='newuser').exists())

    def test_register_resend_cooldown_and_invalidates_previous_code(self):
        """Resend enforces 60s cooldown, and after cooldown issues a new code invalidating the old one."""
        self.client.post(reverse('accounts:register'), self._valid_register_payload())
        first_code = _extract_code_from_outbox()

        # Immediate resend blocked by cooldown
        resp_cd = self.client.post(reverse('accounts:register_verify'), {'resend': '1'}, follow=True)
        self.assertIn('Please wait', resp_cd.content.decode())
        self.assertEqual(len(mail.outbox), 1)

        # Backdate created_at past 60s cooldown
        EmailVerificationCode.objects.filter(email='newuser@gmail.com').update(
            created_at=timezone.now() - datetime.timedelta(seconds=65)
        )
        resp_resend = self.client.post(reverse('accounts:register_verify'), {'resend': '1'}, follow=True)
        self.assertIn('A new verification code has been sent', resp_resend.content.decode())
        self.assertEqual(len(mail.outbox), 2)
        second_code = _extract_code_from_outbox()

        # Old code must no longer work if different
        if first_code != second_code:
            resp_old = self.client.post(reverse('accounts:register_verify'), {'code': first_code})
            self.assertEqual(resp_old.status_code, 200)
            self.assertFalse(User.objects.filter(username='newuser').exists())

        # New code works
        resp_ok = self.client.post(reverse('accounts:register_verify'), {'code': second_code})
        self.assertRedirects(resp_ok, '/', fetch_redirect_response=False)
        self.assertTrue(User.objects.filter(username='newuser').exists())

    def test_register_requires_valid_college_department(self):
        """Registering without selecting one of the 3 colleges is rejected."""
        response = self.client.post(
            reverse('accounts:register'),
            self._valid_register_payload(username='nocollegeuser', college_department=''),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='nocollegeuser').exists())

    def test_duplicate_username_is_refused(self):
        """Submitting a username that already exists is rejected with an error."""
        User.objects.create_user(username='taken', password='pass12345')
        response = self.client.post(
            reverse('accounts:register'),
            self._valid_register_payload(username='taken', email='unique@gmail.com'),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(email='unique@gmail.com').exists())

    def test_duplicate_email_is_refused(self):
        """Submitting a Gmail already in use is rejected with an error."""
        User.objects.create_user(username='first', email='same@gmail.com', password='pass12345')
        response = self.client.post(
            reverse('accounts:register'),
            self._valid_register_payload(username='second', email='same@gmail.com'),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='second').exists())


class LoginViewTests(TestCase):
    """Tests for the /accounts/login/ view."""

    def setUp(self):
        """Create a normal user and a staff user for login tests."""
        self.user = User.objects.create_user(
            username='normaluser', password='Str0ngP@ss!'
        )
        self.staff = User.objects.create_user(
            username='adminuser', password='Str0ngP@ss!', is_staff=True
        )

    def test_normal_user_redirects_to_root(self):
        """After login, a normal (non-staff) user is sent to '/'."""
        response = self.client.post(reverse('accounts:login'), {
            'username': 'normaluser',
            'password': 'Str0ngP@ss!',
        })
        self.assertRedirects(response, '/', fetch_redirect_response=False)

    def test_staff_user_redirects_to_manage(self):
        """After login, a staff user is sent to /manage/ regardless of ?next."""
        response = self.client.post(reverse('accounts:login'), {
            'username': 'adminuser',
            'password': 'Str0ngP@ss!',
        })
        self.assertRedirects(response, '/manage/', fetch_redirect_response=False)

    def test_safe_next_is_honoured_for_normal_user(self):
        """A safe ?next URL on this site is followed after a normal-user login."""
        login_url = reverse('accounts:login') + '?next=/accounts/profile/'
        response = self.client.post(login_url, {
            'username': 'normaluser',
            'password': 'Str0ngP@ss!',
            'next': '/accounts/profile/',
        })
        self.assertRedirects(
            response, '/accounts/profile/', fetch_redirect_response=False
        )

    def test_unsafe_next_is_ignored(self):
        """An external ?next= URL (https://evil.com) is ignored; user goes to '/'."""
        login_url = reverse('accounts:login') + '?next=https://evil.com'
        response = self.client.post(login_url, {
            'username': 'normaluser',
            'password': 'Str0ngP@ss!',
            'next': 'https://evil.com',
        })
        # Should NOT redirect to the external URL
        self.assertNotEqual(response['Location'], 'https://evil.com')
        # Should end up at '/' (LOGIN_REDIRECT_URL)
        self.assertRedirects(response, '/', fetch_redirect_response=False)

    def test_staff_next_is_always_manage(self):
        """Staff always go to /manage/ even if a safe ?next= is supplied."""
        login_url = reverse('accounts:login') + '?next=/accounts/profile/'
        response = self.client.post(login_url, {
            'username': 'adminuser',
            'password': 'Str0ngP@ss!',
            'next': '/accounts/profile/',
        })
        self.assertRedirects(response, '/manage/', fetch_redirect_response=False)


class LogoutViewTests(TestCase):
    """Tests for the /accounts/logout/ view."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='logoutuser', password='Str0ngP@ss!'
        )
        self.client.login(username='logoutuser', password='Str0ngP@ss!')

    def test_logout_requires_post(self):
        """A GET request to the logout URL does NOT log the user out."""
        response = self.client.get(reverse('accounts:logout'))
        # Redirected to '/' but still logged in
        self.assertRedirects(response, '/', fetch_redirect_response=False)
        # Session should still contain the auth user (not logged out)
        self.assertIn('_auth_user_id', self.client.session)

    def test_post_logout_logs_user_out(self):
        """A POST request to the logout URL logs the user out and redirects to '/'."""
        response = self.client.post(reverse('accounts:logout'))
        self.assertRedirects(response, '/', fetch_redirect_response=False)
        self.assertNotIn('_auth_user_id', self.client.session)


class ProfileViewTests(TestCase):
    """Tests for the /accounts/profile/ view."""

    def setUp(self):
        """Create a normal user (with Profile) and a user without a Profile."""
        self.user = User.objects.create_user(
            username='profileuser', password='Str0ngP@ss!',
            first_name='Profile', last_name='User', email='pu@example.com'
        )
        Profile.objects.create(
            user=self.user, user_type='student',
            college_department='CS Dept', contact_number='09111111111'
        )

        # Simulates admin1: a user created via createsuperuser with no Profile
        self.no_profile_user = User.objects.create_user(
            username='noprofile', password='Str0ngP@ss!'
        )

    def test_anonymous_user_is_redirected_from_profile(self):
        """An unauthenticated request to /accounts/profile/ redirects to login."""
        response = self.client.get(reverse('accounts:profile'))
        self.assertRedirects(
            response,
            '/accounts/login/?next=/accounts/profile/',
            fetch_redirect_response=False,
        )

    def test_profile_page_loads_for_authenticated_user(self):
        """An authenticated user can access their profile page (HTTP 200)."""
        self.client.login(username='profileuser', password='Str0ngP@ss!')
        response = self.client.get(reverse('accounts:profile'))
        self.assertEqual(response.status_code, 200)

    def test_profile_page_works_for_user_without_a_profile(self):
        """A user with no Profile record (e.g. admin1) does not crash the page."""
        self.client.login(username='noprofile', password='Str0ngP@ss!')
        response = self.client.get(reverse('accounts:profile'))
        self.assertEqual(response.status_code, 200)
        # A Profile must have been created by get_or_create
        self.assertTrue(Profile.objects.filter(user=self.no_profile_user).exists())

    def test_profile_edit_saves_user_and_profile(self):
        """Posting to /accounts/profile/ updates editable fields (name, dept, contact)."""
        self.client.login(username='profileuser', password='Str0ngP@ss!')
        self.client.post(reverse('accounts:profile'), {
            'first_name': 'Updated',
            'last_name': 'Name',
            'college_department': 'College of Education',
            'contact_number': '09999999999',
        })
        self.user.refresh_from_db()
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.first_name, 'Updated')
        self.assertEqual(self.user.profile.college_department, 'College of Education')

    def test_email_locked_after_registration(self):
        """POSTing a different email to profile view does NOT change the user's email."""
        self.client.login(username='profileuser', password='Str0ngP@ss!')
        self.client.post(reverse('accounts:profile'), {
            'first_name': 'Profile',
            'last_name': 'User',
            'email': 'hacker@evil.com',          # attempt to change email
            'college_department': 'College of Computer Studies',
            'contact_number': '09111111111',
        })
        self.user.refresh_from_db()
        # Email must remain unchanged
        self.assertEqual(self.user.email, 'pu@example.com')

    def test_role_locked_after_registration(self):
        """POSTing a different user_type to profile view does NOT change the role."""
        self.client.login(username='profileuser', password='Str0ngP@ss!')
        self.client.post(reverse('accounts:profile'), {
            'first_name': 'Profile',
            'last_name': 'User',
            'user_type': 'faculty',              # attempt to change role
            'college_department': 'College of Computer Studies',
            'contact_number': '09111111111',
        })
        self.user.profile.refresh_from_db()
        # Role must remain 'student'
        self.assertEqual(self.user.profile.user_type, 'student')

    def test_profile_page_does_not_render_editable_email_or_role(self):
        """The profile GET response must not contain editable email or user_type inputs."""
        self.client.login(username='profileuser', password='Str0ngP@ss!')
        response = self.client.get(reverse('accounts:profile'))
        content = response.content.decode()
        # No <input name="email"> or <select name="user_type">
        self.assertNotIn('name="email"', content)
        self.assertNotIn('name="user_type"', content)


class AuthTemplateVisualTests(TestCase):
    """Tests for the redesigned login and register pages."""

    def test_login_page_renders_with_fields_csrf_and_background(self):
        """GET /accounts/login/ returns 200 with username, password, csrf, and msu_bg.jpg."""
        resp = self.client.get(reverse('accounts:login'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('csrfmiddlewaretoken', html)
        self.assertIn('name="username"', html)
        self.assertIn('name="password"', html)
        self.assertIn('msu_bg.jpg', html)
        self.assertIn('MSU-SND Room Reservation', html)

    def test_register_page_renders_with_all_fields_csrf_and_background(self):
        """GET /accounts/register/ returns 200 with all 9 fields, csrf, and msu_bg.jpg."""
        resp = self.client.get(reverse('accounts:register'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('csrfmiddlewaretoken', html)
        for field in (
            'username', 'first_name', 'last_name', 'email',
            'user_type', 'college_department', 'contact_number',
            'password1', 'password2',
        ):
            self.assertIn(f'name="{field}"', html)
        for college in (
            'College of Computer Studies',
            'College of Education',
            'College of Agriculture',
        ):
            self.assertIn(college, html)
        self.assertIn('msu_bg.jpg', html)

    def test_failed_login_rerenders_with_error_and_skips_intro(self):
        """A failed login re-renders the page with the error message and data-skip-intro=1."""
        resp = self.client.post(reverse('accounts:login'), {
            'username': 'nonexistent',
            'password': 'wrongpassword',
        })
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('data-skip-intro="1"', html)
        self.assertIn('Please enter a correct username and password', html)


class SessionIntegrityAndRoleSwitchingTests(TestCase):
    """Tests for server-restart session invalidation, role verification, and safe switching."""

    def setUp(self):
        self.student = User.objects.create_user(
            username='student_sess', password='Str0ngP@ss!', is_staff=False
        )
        Profile.objects.create(user=self.student, user_type='student')

        self.faculty = User.objects.create_user(
            username='faculty_sess', password='Str0ngP@ss!', is_staff=False
        )
        Profile.objects.create(user=self.faculty, user_type='faculty')

        self.staff = User.objects.create_user(
            username='staff_sess', password='Str0ngP@ss!', is_staff=True
        )

    def test_session_expires_at_browser_close_enabled(self):
        from django.conf import settings
        self.assertTrue(settings.SESSION_EXPIRE_AT_BROWSER_CLOSE)

    def test_server_restart_invalidates_previous_session(self):
        """Simulating a server restart (new SERVER_BOOT_ID) logs out stale sessions."""
        from django.test import override_settings

        self.client.login(username='student_sess', password='Str0ngP@ss!')
        self.assertIn('_auth_user_id', self.client.session)

        # Normal request before restart stays authenticated
        resp1 = self.client.get(reverse('accounts:profile'))
        self.assertEqual(resp1.status_code, 200)

        # Simulate server restart with a new SERVER_BOOT_ID
        with override_settings(SERVER_BOOT_ID='restarted-server-boot-id'):
            resp2 = self.client.get(reverse('accounts:profile'))
            # Should be logged out and redirected to login
            self.assertEqual(resp2.status_code, 302)
            self.assertIn('/accounts/login/', resp2['Location'])
            self.assertNotIn('_auth_user_id', self.client.session)

    def test_role_change_in_db_invalidates_stale_session(self):
        """If a user's staff status or role changes in DB, their stale session is invalidated."""
        self.client.login(username='student_sess', password='Str0ngP@ss!')
        self.assertEqual(self.client.session.get('_auth_role'), 'student')

        # Promote or change role externally
        self.student.is_staff = True
        self.student.save(update_fields=['is_staff'])

        resp = self.client.get(reverse('accounts:profile'))
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/accounts/login/', resp['Location'])
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_authenticated_user_can_visit_login_and_switch_to_another_role(self):
        """Visiting /accounts/login/ while signed in allows switching to another account."""
        self.client.login(username='student_sess', password='Str0ngP@ss!')

        # Login page is accessible (not trapped in redirect loop) and shows current user
        get_resp = self.client.get(reverse('accounts:login'))
        self.assertEqual(get_resp.status_code, 200)
        self.assertIn('student_sess', get_resp.content.decode())

        # Submit login as faculty
        post_resp = self.client.post(reverse('accounts:login'), {
            'username': 'faculty_sess',
            'password': 'Str0ngP@ss!',
        })
        self.assertRedirects(post_resp, '/', fetch_redirect_response=False)
        self.assertEqual(self.client.session.get('_auth_user_id'), str(self.faculty.pk))
        self.assertEqual(self.client.session.get('_auth_role'), 'faculty')

    def test_non_staff_with_manage_next_url_redirects_to_root(self):
        """A non-staff user logging in with ?next=/manage/ is NOT sent to /manage/."""
        resp = self.client.post(reverse('accounts:login') + '?next=/manage/reservations/', {
            'username': 'faculty_sess',
            'password': 'Str0ngP@ss!',
            'next': '/manage/reservations/',
        })
        self.assertRedirects(resp, '/', fetch_redirect_response=False)


class ForgotPasswordFlowTests(TestCase):
    """Tests for Gmail-verified Forgot Password / Password Reset and Gmail input UI."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='reset_user',
            email='resetuser@gmail.com',
            password='OldPassword123!',
            first_name='Reset',
        )
        self.other_user = User.objects.create_user(
            username='other_user',
            email='otheruser@gmail.com',
            password='OtherPassword123!',
            first_name='Other',
        )

    def test_gmail_fixed_suffix_rendered_on_register_and_forgot_password(self):
        """Register and Forgot Password render the fixed @gmail.com suffix widget."""
        for url_name in ('accounts:register', 'accounts:forgot_password'):
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 200)
            html = resp.content.decode()
            self.assertIn('@gmail.com', html)
            self.assertIn('data-gmail-wrapper', html)
            self.assertIn('data-gmail-hidden', html)

    def test_cannot_reset_password_without_verifying_code(self):
        """Direct GET/POST to reset page without verified code redirects to forgot_password."""
        resp = self.client.get(reverse('accounts:forgot_password_reset'))
        self.assertRedirects(resp, reverse('accounts:forgot_password'), fetch_redirect_response=False)

    def test_forgot_password_neutral_response_for_unregistered_gmail(self):
        """Unregistered Gmail does not send email and shows neutral confirmation."""
        resp = self.client.post(reverse('accounts:forgot_password'), {
            'email': 'doesnotexist@gmail.com',
        })
        self.assertRedirects(resp, reverse('accounts:forgot_password_verify'), fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 0)

    def test_forgot_password_full_verified_reset_flow(self):
        """Valid Gmail -> verify code -> set new password -> log in; other users unaffected."""
        resp1 = self.client.post(reverse('accounts:forgot_password'), {
            'email': 'resetuser@gmail.com',
        })
        self.assertRedirects(resp1, reverse('accounts:forgot_password_verify'), fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 1)
        code = _extract_code_from_outbox()

        # Wrong code fails
        wrong = '000000' if code != '000000' else '111111'
        resp_bad = self.client.post(reverse('accounts:forgot_password_verify'), {'code': wrong})
        self.assertEqual(resp_bad.status_code, 200)
        self.assertIn('Incorrect verification code', resp_bad.content.decode())

        # Correct code succeeds -> redirects to reset page
        resp2 = self.client.post(reverse('accounts:forgot_password_verify'), {'code': code})
        self.assertRedirects(resp2, reverse('accounts:forgot_password_reset'), fetch_redirect_response=False)

        # Set new password
        resp3 = self.client.post(reverse('accounts:forgot_password_reset'), {
            'new_password1': 'NewStrongPass!99',
            'new_password2': 'NewStrongPass!99',
        })
        self.assertRedirects(resp3, reverse('accounts:login'), fetch_redirect_response=False)

        # New password works, old password fails, other user unaffected
        self.assertFalse(self.client.login(username='reset_user', password='OldPassword123!'))
        self.assertTrue(self.client.login(username='reset_user', password='NewStrongPass!99'))
        self.client.post(reverse('accounts:logout'))
        self.assertTrue(self.client.login(username='other_user', password='OtherPassword123!'))
