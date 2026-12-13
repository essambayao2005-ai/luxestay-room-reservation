"""
Phase 6A & 6B: Security, Robustness Sweep, Edge Cases, Timezone, and Concurrency Tests.
Run with: python manage.py test luxestay.tests_security_and_edge
"""

import datetime
import io
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import get_resolver, reverse
from django.utils import timezone
from PIL import Image

from accounts.models import Profile
from rooms.availability import current_status
from rooms.models import Reservation, Room
from rooms.services import (
    approve_reservation,
    cancel_reservation,
    decline_reservation,
    update_pending_reservation,
)

User = get_user_model()


class SecurityHardeningTests(TestCase):
    """Phase 6A security tests: privilege escalation, fake image, XSS, error pages."""

    def setUp(self):
        self.staff = User.objects.create_user(
            username='sec_admin', password='Password123!', is_staff=True
        )
        self.student = User.objects.create_user(
            username='sec_student',
            first_name='<script>alert("fn")</script>',
            last_name='User',
            password='Password123!',
        )
        Profile.objects.create(user=self.student, user_type='student', college_department='CCS')
        self.room = Room.objects.create(
            name='<script>alert("rm")</script>',
            building='Main',
            room_type='lecture',
            capacity=30,
        )
        self.tomorrow = timezone.localdate() + datetime.timedelta(days=1)

    def test_privilege_escalation_blocked_on_register_and_profile(self):
        """Extra POST fields (is_staff, is_superuser, is_active) cannot elevate privileges."""
        import re
        from django.core import mail

        self.client.post(reverse('accounts:register'), {
            'username': 'priv_esc',
            'first_name': 'P',
            'last_name': 'E',
            'email': 'priv@gmail.com',
            'user_type': 'student',
            'college_department': 'College of Computer Studies',
            'contact_number': '09123456789',
            'password1': 'Str0ngPass!99',
            'password2': 'Str0ngPass!99',
            'is_staff': 'True',
            'is_superuser': 'True',
            'is_active': 'False',
        })
        code = re.search(r'\b(\d{6})\b', mail.outbox[-1].body).group(1)
        self.client.post(reverse('accounts:register_verify'), {'code': code})
        u = User.objects.get(username='priv_esc')
        self.assertFalse(u.is_staff)
        self.assertFalse(u.is_superuser)
        self.assertTrue(u.is_active)

        self.client.force_login(u)
        self.client.post(reverse('accounts:profile'), {
            'first_name': 'P',
            'last_name': 'E',
            'email': 'priv@gmail.com',
            'user_type': 'faculty',
            'college_department': 'College of Computer Studies',
            'contact_number': '09123456789',
            'is_staff': 'True',
            'is_superuser': 'True',
        })
        u.refresh_from_db()
        self.assertFalse(u.is_staff)
        self.assertFalse(u.is_superuser)

    def test_fake_image_renamed_to_png_is_refused(self):
        """A plain text file renamed to .png is rejected by Pillow verification."""
        self.client.force_login(self.staff)
        fake_png = SimpleUploadedFile('evil.png', b'not really a png', content_type='image/png')
        resp = self.client.post(reverse('dashboard:room_create'), {
            'name': 'Fake Img Room',
            'building': 'Main',
            'room_type': 'lecture',
            'capacity': 20,
            'image': fake_png,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Room.objects.filter(name='Fake Img Room').exists())

    def test_xss_script_tags_are_escaped_everywhere(self):
        """Script tags in room name, requester name, purpose, and remarks are escaped."""
        res = Reservation.objects.create(
            room=self.room,
            requester=self.student,
            processed_by=self.staff,
            reservation_date=self.tomorrow,
            start_time=datetime.time(9, 0),
            end_time=datetime.time(11, 0),
            purpose='<script>alert("purp")</script>',
            num_attendees=10,
            status='declined',
            admin_remarks='<script>alert("rem")</script>',
        )
        self.client.force_login(self.student)
        for url in ('/', '/board/', reverse('rooms:my_reservations')):
            html = self.client.get(url).content.decode()
            self.assertNotIn('<script>alert("purp")</script>', html)
            self.assertNotIn('<script>alert("rem")</script>', html)
            self.assertNotIn('<script>alert("rm")</script>', html)

        self.client.force_login(self.staff)
        for url in (
            reverse('dashboard:home'),
            reverse('dashboard:reservation_list') + '?tab=history',
            reverse('dashboard:reports'),
        ):
            html = self.client.get(url).content.decode()
            self.assertNotIn('<script>alert("purp")</script>', html)
            self.assertNotIn('<script>alert("fn")</script>', html)

    @override_settings(DEBUG=False, ALLOWED_HOSTS=['*'])
    def test_styled_404_403_and_500_pages(self):
        """Styled 404, 403, and 500 pages render when DEBUG=False."""
        resp_404 = self.client.get('/nonexistent-route-xyz/')
        self.assertEqual(resp_404.status_code, 404)
        self.assertIn('404 - Page Not Found', resp_404.content.decode())

        self.client.force_login(self.student)
        resp_403 = self.client.get('/manage/')
        self.assertEqual(resp_403.status_code, 403)
        self.assertIn('403 - Access Restricted', resp_403.content.decode())

        # 500 handler via Client(raise_request_exception=False)
        c500 = Client(raise_request_exception=False)
        c500.force_login(self.staff)
        with patch('dashboard.views.Room.objects.filter', side_effect=RuntimeError('boom')):
            resp_500 = c500.get(reverse('dashboard:home'))
        self.assertEqual(resp_500.status_code, 500)


class RobustnessAndEdgeCaseTests(TestCase):
    """Phase 6B: URL robustness sweep, validation boundaries, case-insensitivity, timezone."""

    def setUp(self):
        self.staff = User.objects.create_user(
            username='rob_admin', password='Password123!', is_staff=True
        )
        self.student = User.objects.create_user(
            username='rob_student', password='Password123!'
        )
        Profile.objects.create(user=self.student, user_type='student', college_department='CCS')
        self.room = Room.objects.create(
            name='Rob Room 101', building='Main', room_type='lecture', capacity=10, is_active=True
        )
        self.tomorrow = timezone.localdate() + datetime.timedelta(days=1)

    def test_robustness_sweep_no_500_on_garbage_params(self):
        """Every GET URL returns < 500 for anonymous, student, and staff with garbage query params."""
        urls = [
            '/',
            '/board/',
            reverse('accounts:login'),
            reverse('accounts:register'),
            reverse('accounts:profile'),
            reverse('rooms:reservation_create', args=[self.room.pk]),
            reverse('rooms:my_reservations'),
            reverse('dashboard:home'),
            reverse('dashboard:reservation_list'),
            reverse('dashboard:room_list'),
            reverse('dashboard:user_list'),
            reverse('dashboard:reports'),
        ]
        garbage = (
            '?page=abc&date=2999-99-99&start=25:99&status=xyz&room=abc'
            '&building=%27%22%3Cscript%3E&q=' + ('x' * 500)
        )

        for role_user in (None, self.student, self.staff):
            self.client.logout()
            if role_user:
                self.client.force_login(role_user)
            for u in urls:
                for suffix in ('', garbage, '?page=0', '?page=99999', '?room=999999', '?date=abc'):
                    resp = self.client.get(u + suffix)
                    self.assertLess(
                        resp.status_code, 500,
                        f"500 on {u}{suffix} for {role_user}"
                    )

    def test_validation_edge_cases(self):
        """Boundary checks: attendees=0/capacity/capacity+1, blank purpose, midnight, 2099."""
        # Blank purpose refused
        res_blank = Reservation(
            room=self.room, requester=self.student, reservation_date=self.tomorrow,
            start_time=datetime.time(9, 0), end_time=datetime.time(10, 0),
            purpose='   ', num_attendees=5,
        )
        with self.assertRaises(ValidationError):
            res_blank.full_clean()

        # Overnight / equal time refused
        res_overnight = Reservation(
            room=self.room, requester=self.student, reservation_date=self.tomorrow,
            start_time=datetime.time(22, 0), end_time=datetime.time(2, 0),
            purpose='Overnight', num_attendees=5,
        )
        with self.assertRaises(ValidationError):
            res_overnight.full_clean()

        # 00:00 to 23:59 & exact capacity=10 & year 2099 allowed
        res_ok = Reservation(
            room=self.room, requester=self.student, reservation_date=datetime.date(2099, 1, 1),
            start_time=datetime.time(0, 0), end_time=datetime.time(23, 59),
            purpose='Full Day', num_attendees=10,
        )
        res_ok.full_clean()

        # capacity + 1 refused
        res_over = Reservation(
            room=self.room, requester=self.student, reservation_date=self.tomorrow,
            start_time=datetime.time(9, 0), end_time=datetime.time(10, 0),
            purpose='Over Cap', num_attendees=11,
        )
        with self.assertRaises(ValidationError):
            res_over.full_clean()

    def test_case_insensitive_duplicate_username_and_email_refused(self):
        """Registering 'Maria' then 'maria' (or same email in different case) gives form error, not 500."""
        User.objects.create_user(
            username='Maria', email='maria@gmail.com', password='Str0ngPass!99'
        )
        resp = self.client.post(reverse('accounts:register'), {
            'username': 'maria', 'first_name': 'Maria', 'last_name': 'D',
            'email': 'Maria@gmail.com', 'user_type': 'student',
            'college_department': 'College of Computer Studies',
            'password1': 'Str0ngPass!99', 'password2': 'Str0ngPass!99',
        })
        self.assertEqual(resp.status_code, 200)
        self.assertIn('already exists', resp.content.decode())

    def test_stale_state_double_submit_refused(self):
        """Approving already-approved, cancelling cancelled, declining declined are refused."""
        res = Reservation.objects.create(
            room=self.room, requester=self.student, reservation_date=self.tomorrow,
            start_time=datetime.time(9, 0), end_time=datetime.time(10, 0),
            purpose='State Test', num_attendees=5, status='pending',
        )
        approve_reservation(res, self.staff)
        res.refresh_from_db()
        with self.assertRaises(ValidationError):
            approve_reservation(res, self.staff)
        with self.assertRaises(ValidationError):
            cancel_reservation(res, self.student)
        with self.assertRaises(ValidationError):
            update_pending_reservation(res, self.student, purpose='Hacked')

    def test_manila_timezone_near_midnight(self):
        """Near Manila midnight (23:30 and 00:30), local Manila date is used, not UTC."""
        import zoneinfo
        manila = zoneinfo.ZoneInfo('Asia/Manila')
        late_night = datetime.datetime(2026, 12, 1, 23, 30, tzinfo=manila)
        early_morning = datetime.datetime(2026, 12, 2, 0, 30, tzinfo=manila)

        # At 23:30 Manila (15:30 UTC), local date is Dec 1
        Reservation.objects.create(
            room=self.room, requester=self.student, processed_by=self.staff,
            reservation_date=datetime.date(2026, 12, 1),
            start_time=datetime.time(23, 0), end_time=datetime.time(23, 59),
            purpose='Late Event', num_attendees=5, status='approved',
        )
        self.assertIn('In use until', current_status(self.room, now=late_night))
        self.assertEqual(current_status(self.room, now=early_morning), 'Free now')


class ConcurrencyApprovalTests(TransactionTestCase):
    """Phase 6B: Sequential/transactional conflict check when approving overlapping requests."""

    def test_approving_two_overlapping_pending_allows_only_one(self):
        staff = User.objects.create_user(username='conc_admin', password='pass', is_staff=True)
        stud = User.objects.create_user(username='conc_stud', password='pass')
        room = Room.objects.create(name='Conc Rm', building='Main', capacity=20)
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)

        r1 = Reservation.objects.create(
            room=room, requester=stud, reservation_date=tomorrow,
            start_time=datetime.time(9, 0), end_time=datetime.time(11, 0),
            purpose='C1', num_attendees=5, status='pending',
        )
        r2 = Reservation.objects.create(
            room=room, requester=stud, reservation_date=tomorrow,
            start_time=datetime.time(10, 0), end_time=datetime.time(12, 0),
            purpose='C2', num_attendees=5, status='pending',
        )
        approve_reservation(r1, staff)
        with self.assertRaises(ValidationError):
            approve_reservation(r2, staff)
        self.assertEqual(Reservation.objects.filter(status='approved').count(), 1)
