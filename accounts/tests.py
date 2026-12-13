"""
Tests for accounts Phase 4A: register, login, logout, profile.

Each test method has a one-line docstring explaining what it verifies.
Run with: python manage.py test accounts
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Profile

User = get_user_model()


class RegisterViewTests(TestCase):
    """Tests for the /accounts/register/ view."""

    def test_register_creates_user_and_profile_together(self):
        """A successful POST creates exactly one User and one linked Profile."""
        self.client.post(reverse('accounts:register'), {
            'username': 'newuser',
            'first_name': 'New',
            'last_name': 'User',
            'email': 'new@example.com',
            'user_type': 'student',
            'college_department': 'College of Computer Studies',
            'contact_number': '09123456789',
            'password1': 'Str0ngP@ss!',
            'password2': 'Str0ngP@ss!',
        })
        user = User.objects.get(username='newuser')
        self.assertTrue(Profile.objects.filter(user=user).exists())
        self.assertEqual(user.profile.user_type, 'student')
        self.assertEqual(user.profile.college_department, 'College of Computer Studies')

    def test_register_logs_user_in_after_success(self):
        """After a successful registration the user is immediately logged in."""
        response = self.client.post(reverse('accounts:register'), {
            'username': 'autouser',
            'first_name': 'Auto',
            'last_name': 'User',
            'email': 'auto@example.com',
            'user_type': 'faculty',
            'college_department': 'College of Education',
            'contact_number': '',
            'password1': 'Str0ngP@ss!',
            'password2': 'Str0ngP@ss!',
        })
        self.assertRedirects(response, '/', fetch_redirect_response=False)
        # Django sets _auth_user_id in the session when a user is logged in
        self.assertIn('_auth_user_id', self.client.session)

    def test_register_requires_valid_college_department(self):
        """Registering without selecting one of the 3 colleges is rejected."""
        response = self.client.post(reverse('accounts:register'), {
            'username': 'nocollegeuser',
            'first_name': 'No',
            'last_name': 'College',
            'email': 'nocollege@example.com',
            'user_type': 'student',
            'college_department': '',
            'contact_number': '',
            'password1': 'Str0ngP@ss!',
            'password2': 'Str0ngP@ss!',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='nocollegeuser').exists())

    def test_register_new_user_is_not_staff(self):
        """Users registered through the register form are never marked as staff."""
        self.client.post(reverse('accounts:register'), {
            'username': 'stafftest',
            'first_name': 'S',
            'last_name': 'T',
            'email': 'st@example.com',
            'user_type': 'student',
            'college_department': 'College of Agriculture',
            'contact_number': '',
            'password1': 'Str0ngP@ss!',
            'password2': 'Str0ngP@ss!',
        })
        user = User.objects.get(username='stafftest')
        self.assertFalse(user.is_staff)

    def test_duplicate_username_is_refused(self):
        """Submitting a username that already exists is rejected with an error."""
        User.objects.create_user(username='taken', password='pass12345')
        response = self.client.post(reverse('accounts:register'), {
            'username': 'taken',
            'first_name': 'A',
            'last_name': 'B',
            'email': 'unique@example.com',
            'user_type': 'student',
            'college_department': '',
            'contact_number': '',
            'password1': 'Str0ngP@ss!',
            'password2': 'Str0ngP@ss!',
        })
        self.assertEqual(response.status_code, 200)   # re-renders the form
        self.assertFalse(User.objects.filter(email='unique@example.com').exists())

    def test_duplicate_email_is_refused(self):
        """Submitting an email already in use is rejected with an error."""
        User.objects.create_user(username='first', email='same@example.com', password='pass12345')
        response = self.client.post(reverse('accounts:register'), {
            'username': 'second',
            'first_name': 'B',
            'last_name': 'C',
            'email': 'same@example.com',
            'user_type': 'student',
            'college_department': '',
            'contact_number': '',
            'password1': 'Str0ngP@ss!',
            'password2': 'Str0ngP@ss!',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='second').exists())

    def test_rollback_if_profile_save_fails(self):
        """If the Profile.objects.create() raises, the User is also rolled back.

        We simulate a DB error by patching Profile.objects.create to raise.
        """
        from unittest.mock import patch
        with patch('accounts.models.Profile.objects.create', side_effect=Exception("DB error")):
            self.client.post(reverse('accounts:register'), {
                'username': 'rollbackuser',
                'first_name': 'R',
                'last_name': 'U',
                'email': 'rollback@example.com',
                'user_type': 'student',
                'college_department': 'College of Computer Studies',
                'contact_number': '',
                'password1': 'Str0ngP@ss!',
                'password2': 'Str0ngP@ss!',
            })
        # The User must NOT exist because the transaction was rolled back
        self.assertFalse(User.objects.filter(username='rollbackuser').exists())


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
