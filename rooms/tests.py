"""
Comprehensive unit and integration tests for rooms, availability, and services.
Tests run against an isolated test database without relying on real production/seed data.
"""

import datetime
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.test import TestCase, RequestFactory
from django.urls import reverse
from django.utils import timezone

from accounts.models import Profile
from accounts.permissions import staff_required, get_user_reservation_or_404, get_profile
from rooms.availability import get_buildings, rooms_with_status, day_schedule, current_status, current_status_map
from rooms.models import Room, Reservation
from django.core.management import call_command
from rooms.services import (
    create_reservation,
    update_pending_reservation,
    cancel_reservation,
    approve_reservation,
    decline_reservation,
    complete_reservation,
    complete_expired_reservations,
)


class RoomBackendFoundationTests(TestCase):
    def setUp(self):
        # Create users
        self.staff_user = User.objects.create_user(
            username='staff_tester',
            email='staff@msu.edu.ph',
            password='TestPassword123!',
            is_staff=True,
        )
        self.student_user = User.objects.create_user(
            username='student_tester',
            email='student@msu.edu.ph',
            password='TestPassword123!',
            is_staff=False,
        )
        self.other_user = User.objects.create_user(
            username='other_tester',
            email='other@msu.edu.ph',
            password='TestPassword123!',
            is_staff=False,
        )

        # Profiles
        Profile.objects.create(
            user=self.student_user,
            user_type='student',
            college_department='Computer Science',
            contact_number='09111111111',
        )

        # Rooms
        self.lab_room = Room.objects.create(
            name='Lab 101',
            building='IT Building',
            room_type='laboratory',
            capacity=40,
            is_active=True,
        )
        self.lecture_room = Room.objects.create(
            name='Lecture 201',
            building='CS Building',
            room_type='lecture',
            capacity=50,
            is_active=True,
        )
        self.inactive_room = Room.objects.create(
            name='Old Room',
            building='Storage Building',
            room_type='lecture',
            capacity=20,
            is_active=False,
        )

        # Reference dates
        self.today = timezone.localdate()
        self.tomorrow = self.today + datetime.timedelta(days=1)
        self.yesterday = self.today - datetime.timedelta(days=1)

    def test_overlap_is_blocked(self):
        """Creating a reservation that overlaps an approved reservation must raise ValidationError."""
        # 1. Existing approved reservation: 10:00 - 12:00
        create_reservation(
            room=self.lab_room,
            requester=self.student_user,
            reservation_date=self.tomorrow,
            start_time=datetime.time(10, 0),
            end_time=datetime.time(12, 0),
            purpose='Approved Session',
            num_attendees=25,
        )
        # Approve it
        res_approved = Reservation.objects.get(purpose='Approved Session')
        approve_reservation(res_approved, self.staff_user)

        # 2. Attempt to create overlapping reservation: 11:00 - 13:00 (overlaps 11:00-12:00)
        with self.assertRaises(ValidationError):
            create_reservation(
                room=self.lab_room,
                requester=self.other_user,
                reservation_date=self.tomorrow,
                start_time=datetime.time(11, 0),
                end_time=datetime.time(13, 0),
                purpose='Overlapping Attempt',
                num_attendees=20,
            )

    def test_back_to_back_is_allowed(self):
        """Back-to-back bookings (one ends exactly when next starts) must be allowed."""
        # Baseline approved: 10:00 - 12:00
        res1 = create_reservation(
            room=self.lab_room,
            requester=self.student_user,
            reservation_date=self.tomorrow,
            start_time=datetime.time(10, 0),
            end_time=datetime.time(12, 0),
            purpose='Base Block',
            num_attendees=20,
        )
        approve_reservation(res1, self.staff_user)

        # Preceding back-to-back: 08:00 - 10:00 (ends when base starts)
        res_before = create_reservation(
            room=self.lab_room,
            requester=self.other_user,
            reservation_date=self.tomorrow,
            start_time=datetime.time(8, 0),
            end_time=datetime.time(10, 0),
            purpose='Before Block',
            num_attendees=20,
        )
        self.assertIsNotNone(res_before.pk)

        # Following back-to-back: 12:00 - 14:00 (starts when base ends)
        res_after = create_reservation(
            room=self.lab_room,
            requester=self.other_user,
            reservation_date=self.tomorrow,
            start_time=datetime.time(12, 0),
            end_time=datetime.time(14, 0),
            purpose='After Block',
            num_attendees=20,
        )
        self.assertIsNotNone(res_after.pk)

    def test_end_time_before_start_time_refused(self):
        """End time equal to or earlier than start time must be rejected."""
        with self.assertRaises(ValidationError):
            create_reservation(
                room=self.lab_room,
                requester=self.student_user,
                reservation_date=self.tomorrow,
                start_time=datetime.time(14, 0),
                end_time=datetime.time(13, 0),
                purpose='Invalid Times',
                num_attendees=20,
            )

        with self.assertRaises(ValidationError):
            create_reservation(
                room=self.lab_room,
                requester=self.student_user,
                reservation_date=self.tomorrow,
                start_time=datetime.time(14, 0),
                end_time=datetime.time(14, 0),
                purpose='Same Time',
                num_attendees=20,
            )

    def test_past_date_refused_on_create_and_edit(self):
        """Submitting or editing a reservation with a date in the past must be rejected."""
        # On create
        with self.assertRaises(ValidationError):
            create_reservation(
                room=self.lab_room,
                requester=self.student_user,
                reservation_date=self.yesterday,
                start_time=datetime.time(10, 0),
                end_time=datetime.time(12, 0),
                purpose='Past Reservation',
                num_attendees=20,
            )

        # On update of pending reservation
        pending_res = create_reservation(
            room=self.lab_room,
            requester=self.student_user,
            reservation_date=self.tomorrow,
            start_time=datetime.time(10, 0),
            end_time=datetime.time(12, 0),
            purpose='Valid Tomorrow',
            num_attendees=20,
        )

        with self.assertRaises(ValidationError):
            update_pending_reservation(
                pending_res,
                self.student_user,
                reservation_date=self.yesterday,
            )

    def test_attendees_above_capacity_refused(self):
        """Number of attendees exceeding room capacity must be rejected."""
        # Lab capacity is 40; attempt 41
        with self.assertRaises(ValidationError):
            create_reservation(
                room=self.lab_room,
                requester=self.student_user,
                reservation_date=self.tomorrow,
                start_time=datetime.time(10, 0),
                end_time=datetime.time(12, 0),
                purpose='Over Capacity Event',
                num_attendees=41,
            )

    def test_approve_refuses_conflict(self):
        """Approving a pending request that conflicts with an already-approved booking must be refused."""
        # 1. Approved reservation: 10:00 - 12:00
        res_approved = create_reservation(
            room=self.lab_room,
            requester=self.student_user,
            reservation_date=self.tomorrow,
            start_time=datetime.time(10, 0),
            end_time=datetime.time(12, 0),
            purpose='First Approved',
            num_attendees=20,
        )
        approve_reservation(res_approved, self.staff_user)

        # 2. Conflicting pending reservation created bypassing clean() (e.g. submitted concurrently)
        res_conflict = Reservation.objects.create(
            room=self.lab_room,
            requester=self.other_user,
            reservation_date=self.tomorrow,
            start_time=datetime.time(11, 0),
            end_time=datetime.time(13, 0),
            purpose='Conflicting Pending',
            num_attendees=20,
            status='pending',
        )

        with self.assertRaises(ValidationError):
            approve_reservation(res_conflict, self.staff_user)

    def test_approve_refuses_past_reservation(self):
        """Approving a reservation whose scheduled end time is in the past must be refused."""
        # Create a pending reservation in the past bypassing clean()
        past_res = Reservation.objects.create(
            room=self.lab_room,
            requester=self.student_user,
            reservation_date=self.yesterday,
            start_time=datetime.time(10, 0),
            end_time=datetime.time(12, 0),
            purpose='Past Unapproved Event',
            num_attendees=20,
            status='pending',
        )

        with self.assertRaises(ValidationError):
            approve_reservation(past_res, self.staff_user)

    def test_decline_needs_remarks(self):
        """Declining a reservation requires non-empty admin remarks."""
        pending_res = create_reservation(
            room=self.lab_room,
            requester=self.student_user,
            reservation_date=self.tomorrow,
            start_time=datetime.time(10, 0),
            end_time=datetime.time(12, 0),
            purpose='To be declined',
            num_attendees=20,
        )

        # Empty remarks rejected
        with self.assertRaises(ValidationError):
            decline_reservation(pending_res, self.staff_user, remarks='')

        with self.assertRaises(ValidationError):
            decline_reservation(pending_res, self.staff_user, remarks='   ')

        # Valid remarks accepted
        declined_res = decline_reservation(
            pending_res, self.staff_user, remarks='Lab is reserved for scheduled maintenance.'
        )
        self.assertEqual(declined_res.status, 'declined')
        self.assertEqual(declined_res.admin_remarks, 'Lab is reserved for scheduled maintenance.')
        self.assertEqual(declined_res.processed_by, self.staff_user)

    def test_non_owner_cannot_cancel_or_update(self):
        """Users cannot edit or cancel reservations belonging to other users."""
        pending_res = create_reservation(
            room=self.lab_room,
            requester=self.student_user,
            reservation_date=self.tomorrow,
            start_time=datetime.time(10, 0),
            end_time=datetime.time(12, 0),
            purpose='Student Session',
            num_attendees=20,
        )

        # Other user cannot cancel
        with self.assertRaises(PermissionDenied):
            cancel_reservation(pending_res, self.other_user)

        # Other user cannot update
        with self.assertRaises(PermissionDenied):
            update_pending_reservation(pending_res, self.other_user, purpose='Hacked Purpose')

        # Owner can cancel
        cancelled_res = cancel_reservation(pending_res, self.student_user)
        self.assertEqual(cancelled_res.status, 'cancelled')

    def test_user_without_profile_does_not_crash_get_profile(self):
        """get_profile() must return None gracefully when a user has no Profile."""
        # staff_user was created without a Profile
        profile = get_profile(self.staff_user)
        self.assertIsNone(profile)

        # student_user has a Profile
        student_profile = get_profile(self.student_user)
        self.assertIsNotNone(student_profile)
        self.assertEqual(student_profile.user_type, 'student')

        # Anonymous/None user handling
        self.assertIsNone(get_profile(None))

    def test_rooms_with_status_marks_occupied(self):
        """rooms_with_status() must mark rooms as occupied only if an approved reservation overlaps."""
        # Approve slot on Lab 101 tomorrow: 10:00 - 12:00
        res = create_reservation(
            room=self.lab_room,
            requester=self.student_user,
            reservation_date=self.tomorrow,
            start_time=datetime.time(10, 0),
            end_time=datetime.time(12, 0),
            purpose='Occupied Test',
            num_attendees=20,
        )
        approve_reservation(res, self.staff_user)

        # Query overlapping slot: 11:00 - 13:00 tomorrow
        rooms = list(
            rooms_with_status(
                date=self.tomorrow,
                start_time=datetime.time(11, 0),
                end_time=datetime.time(13, 0),
            )
        )

        lab_result = next(r for r in rooms if r.name == 'Lab 101')
        lecture_result = next(r for r in rooms if r.name == 'Lecture 201')

        self.assertTrue(lab_result.is_occupied)
        self.assertFalse(lecture_result.is_occupied)
        # Inactive rooms must never be listed
        self.assertFalse(any(r.name == 'Old Room' for r in rooms))

    def test_day_schedule_uses_one_query(self):
        """day_schedule() must fetch and group all approved reservations for a date in exactly 1 query."""
        # Seed 3 approved reservations across rooms
        for i, room in enumerate([self.lab_room, self.lecture_room]):
            res = create_reservation(
                room=room,
                requester=self.student_user,
                reservation_date=self.tomorrow,
                start_time=datetime.time(8 + i * 2, 0),
                end_time=datetime.time(10 + i * 2, 0),
                purpose=f'Schedule Block {i}',
                num_attendees=20,
            )
            approve_reservation(res, self.staff_user)

        # Measure query count
        with self.assertNumQueries(1):
            schedule = day_schedule(self.tomorrow)

        self.assertIn(self.lab_room, schedule)
        self.assertIn(self.lecture_room, schedule)

    def test_current_status(self):
        """current_status() correctly returns 'Free now' or 'In use until H:MM AM/PM'."""
        today = timezone.localdate()
        mock_now = timezone.make_aware(datetime.datetime.combine(today, datetime.time(14, 0)))

        # Initial status: Free now
        self.assertEqual(current_status(self.lab_room, now=mock_now), "Free now")

        # Create active approved reservation spanning mock_now (13:00 to 15:00)
        start = datetime.time(13, 0)
        end = datetime.time(15, 0)

        # Use objects.create to bypass clean() date/time restrictions for exact mock
        Reservation.objects.create(
            room=self.lab_room,
            requester=self.student_user,
            processed_by=self.staff_user,
            reservation_date=today,
            start_time=start,
            end_time=end,
            purpose='Current In Use Event',
            num_attendees=20,
            status='approved',
        )

        status_str = current_status(self.lab_room, now=mock_now)
        self.assertTrue(status_str.startswith("In use until"))

    def test_current_status_map_uses_one_query(self):
        """current_status_map() resolves statuses for multiple rooms in a single query."""
        today = timezone.localdate()
        mock_now = timezone.make_aware(datetime.datetime.combine(today, datetime.time(14, 0)))

        # Initial: empty rooms list
        self.assertEqual(current_status_map([]), {})

        # Create active approved reservation on lab_room spanning mock_now
        start = datetime.time(13, 0)
        end = datetime.time(15, 0)
        Reservation.objects.create(
            room=self.lab_room,
            requester=self.student_user,
            processed_by=self.staff_user,
            reservation_date=today,
            start_time=start,
            end_time=end,
            purpose='Batch Status Event',
            num_attendees=10,
            status='approved',
        )

        rooms = [self.lab_room, self.lecture_room]

        # Must execute exactly ONE query for reservations
        with self.assertNumQueries(1):
            status_map = current_status_map(rooms, now=mock_now)

        self.assertIn(self.lab_room.pk, status_map)
        self.assertIn(self.lecture_room.pk, status_map)
        self.assertTrue(status_map[self.lab_room.pk].startswith("In use until"))
        self.assertEqual(status_map[self.lecture_room.pk], "Free now")


    def test_get_user_reservation_or_404(self):
        """get_user_reservation_or_404() returns reservation only to its owner and raises 404 otherwise."""
        res = create_reservation(
            room=self.lab_room,
            requester=self.student_user,
            reservation_date=self.tomorrow,
            start_time=datetime.time(10, 0),
            end_time=datetime.time(12, 0),
            purpose='Owner Check',
            num_attendees=20,
        )

        # Owner gets it
        found = get_user_reservation_or_404(self.student_user, res.pk)
        self.assertEqual(found.pk, res.pk)

        # Non-owner raises Http404 (not 403)
        with self.assertRaises(Http404):
            get_user_reservation_or_404(self.other_user, res.pk)

        # Non-existent ID raises Http404
        with self.assertRaises(Http404):
            get_user_reservation_or_404(self.student_user, 999999)

    def test_staff_required_decorator(self):
        """staff_required view decorator redirects anonymous and blocks non-staff with 403."""
        factory = RequestFactory()

        @staff_required
        def dummy_admin_view(request):
            return "Staff Access Granted"

        from django.contrib.sessions.middleware import SessionMiddleware
        from django.contrib.messages.middleware import MessageMiddleware

        def apply_middleware(req):
            SessionMiddleware(lambda r: None).process_request(req)
            MessageMiddleware(lambda r: None).process_request(req)

        # 1. Unauthenticated request -> redirects to login
        req_anon = factory.get('/manage/')
        from django.contrib.auth.models import AnonymousUser
        req_anon.user = AnonymousUser()
        resp = dummy_admin_view(req_anon)
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/accounts/login/', resp.url)

        # 2. Authenticated non-staff -> raises PermissionDenied (403)
        req_student = factory.get('/manage/')
        req_student.user = self.student_user
        apply_middleware(req_student)
        with self.assertRaises(PermissionDenied):
            dummy_admin_view(req_student)

        # 3. Authenticated staff -> succeeds
        req_staff = factory.get('/manage/')
        req_staff.user = self.staff_user
        apply_middleware(req_staff)
        result = dummy_admin_view(req_staff)
        self.assertEqual(result, "Staff Access Granted")

    def test_get_buildings(self):
        """get_buildings() returns distinct buildings of active rooms."""
        buildings = get_buildings()
        self.assertIn('CS Building', buildings)
        self.assertIn('IT Building', buildings)
        self.assertNotIn('Storage Building', buildings)  # inactive


# ---------------------------------------------------------------------------
# Template rendering tests (Phase 3A) — sidebar and topbar partials
# ---------------------------------------------------------------------------

class SidebarTopbarRenderTests(TestCase):
    """
    Verify that partials/sidebar.html and partials/topbar.html render without
    raising any exception for the three user roles: anonymous visitor, a normal
    authenticated user (requester), and a staff/administrator user.

    Uses RequestFactory to build a fake GET request and Django's
    render_to_string() to exercise the full template engine path.
    """

    def setUp(self):
        self.factory = RequestFactory()

        # Staff user (admin-style, no Profile needed)
        self.staff_user = User.objects.create_user(
            username='sidebar_staff', password='pass', is_staff=True
        )

        # Normal authenticated user WITH a Profile
        self.requester = User.objects.create_user(
            username='sidebar_requester', password='pass'
        )
        Profile.objects.create(
            user=self.requester,
            user_type='faculty',
            college_department='CCS',
            contact_number='09001234567',
        )

    def _make_request(self, user, path='/design-preview/'):
        """Build a minimal GET request with the given user attached."""
        from django.contrib.auth.models import AnonymousUser
        from django.contrib.sessions.backends.db import SessionStore
        from django.contrib.messages.storage.fallback import FallbackStorage

        request = self.factory.get(path)
        request.user = user if user is not None else AnonymousUser()
        # Attach session and message storage so {% csrf_token %} and messages work
        request.session = SessionStore()
        request._messages = FallbackStorage(request)
        return request

    def _render(self, template_name, request):
        """Render a template with request in context; return the HTML string."""
        from django.template.loader import render_to_string
        return render_to_string(template_name, request=request)

    # --- Anonymous visitor ---

    def test_sidebar_anonymous_no_error(self):
        """sidebar.html renders for an unauthenticated (visitor) user."""
        from django.contrib.auth.models import AnonymousUser
        req = self._make_request(AnonymousUser())
        html = self._render('partials/sidebar.html', req)
        self.assertIn('/accounts/login/', html)
        self.assertNotIn('NoReverseMatch', html)

    def test_topbar_anonymous_no_error(self):
        """topbar.html renders for an unauthenticated (visitor) user."""
        from django.contrib.auth.models import AnonymousUser
        req = self._make_request(AnonymousUser())
        html = self._render('partials/topbar.html', req)
        self.assertIn('topbar', html)

    # --- Authenticated requester ---

    def test_sidebar_requester_no_error(self):
        """sidebar.html renders for an authenticated non-staff user."""
        req = self._make_request(self.requester)
        html = self._render('partials/sidebar.html', req)
        self.assertIn('/my-reservations/', html)
        self.assertNotIn('NoReverseMatch', html)

    def test_topbar_requester_no_error(self):
        """topbar.html renders for an authenticated non-staff user."""
        req = self._make_request(self.requester)
        html = self._render('partials/topbar.html', req)
        self.assertIn('topbar', html)

    # --- Staff / administrator ---

    def test_sidebar_staff_no_error(self):
        """sidebar.html renders for a staff/administrator user."""
        req = self._make_request(self.staff_user)
        html = self._render('partials/sidebar.html', req)
        self.assertIn('/manage/', html)
        self.assertNotIn('NoReverseMatch', html)

    def test_topbar_staff_no_error(self):
        """topbar.html renders for a staff/administrator user."""
        req = self._make_request(self.staff_user)
        html = self._render('partials/topbar.html', req)
        self.assertIn('topbar', html)

    # --- Staff user WITHOUT a Profile (matches admin1 in production) ---

    def test_sidebar_staff_no_profile_no_error(self):
        """sidebar.html renders for a staff user who has no Profile row (e.g. admin1)."""
        staff_no_profile = User.objects.create_user(
            username='sidebar_staff_noprofile', password='pass', is_staff=True
        )
        req = self._make_request(staff_no_profile)
        html = self._render('partials/sidebar.html', req)
        self.assertIn('Administrator', html)
        self.assertNotIn('NoReverseMatch', html)


# ---------------------------------------------------------------------------
# Room List View & Search Tests (Phase 3B)
# ---------------------------------------------------------------------------

class RoomListViewTests(TestCase):
    """
    Integration tests for room_list view, availability search form,
    available-only filter, building/capacity filters, validation errors,
    and visitor privacy guarantees.
    """

    def setUp(self):
        self.staff_user = User.objects.create_user(
            username='view_tester_staff', password='pass', is_staff=True
        )
        self.student_user = User.objects.create_user(
            username='secret_requester_john', password='pass'
        )

        self.it_lab = Room.objects.create(
            name='IT Test Lab',
            building='IT Building',
            room_type='laboratory',
            capacity=30,
            is_active=True,
        )
        self.cs_lecture = Room.objects.create(
            name='CS Lecture Hall',
            building='CS Building',
            room_type='lecture',
            capacity=60,
            is_active=True,
        )
        self.inactive_room = Room.objects.create(
            name='Old Storage',
            building='Storage',
            room_type='conference',
            capacity=10,
            is_active=False,
        )

        self.tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        self.secret_purpose = "Confidential Departmental Meeting XYZ"

        # Approved reservation on IT Test Lab tomorrow 09:00 - 11:00
        Reservation.objects.create(
            room=self.it_lab,
            requester=self.student_user,
            processed_by=self.staff_user,
            reservation_date=self.tomorrow,
            start_time=datetime.time(9, 0),
            end_time=datetime.time(11, 0),
            purpose=self.secret_purpose,
            num_attendees=25,
            status='approved',
        )

    def test_room_list_public_access_and_renders_active_rooms(self):
        """Anonymous visitor can access room list; active rooms are displayed, inactive excluded."""
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rooms/room_list.html')
        content = response.content.decode()
        self.assertIn('IT Test Lab', content)
        self.assertIn('CS Lecture Hall', content)
        self.assertNotIn('Old Storage', content)

    def test_room_list_slot_search_marks_occupied_and_orders_available_first(self):
        """Searching a slot overlapping an approved booking marks the room Occupied and lists available first."""
        date_str = self.tomorrow.isoformat()
        response = self.client.get(
            f'/?date={date_str}&start_time=10:00&end_time=12:00'
        )
        self.assertEqual(response.status_code, 200)
        rooms = list(response.context['rooms'])
        self.assertEqual(len(rooms), 2)
        # CS Lecture Hall is free (available first)
        self.assertEqual(rooms[0].name, 'CS Lecture Hall')
        self.assertFalse(rooms[0].is_occupied)
        # IT Test Lab overlaps (occupied second)
        self.assertEqual(rooms[1].name, 'IT Test Lab')
        self.assertTrue(rooms[1].is_occupied)

        content = response.content.decode()
        self.assertIn('Occupied for slot', content)
        self.assertIn('Available for slot', content)

    def test_room_list_available_only_filter(self):
        """When available_only=on, occupied rooms are excluded from the result list."""
        date_str = self.tomorrow.isoformat()
        response = self.client.get(
            f'/?date={date_str}&start_time=10:00&end_time=12:00&available_only=on'
        )
        self.assertEqual(response.status_code, 200)
        rooms = list(response.context['rooms'])
        self.assertEqual(len(rooms), 1)
        self.assertEqual(rooms[0].name, 'CS Lecture Hall')
        self.assertNotIn('IT Test Lab', response.content.decode())

    def test_room_list_building_and_capacity_filters(self):
        """Filtering by campus building and minimum capacity filters rooms properly."""
        # Building filter
        res_bldg = self.client.get('/?building=CS+Building')
        self.assertEqual(res_bldg.status_code, 200)
        self.assertEqual(len(res_bldg.context['rooms']), 1)
        self.assertEqual(res_bldg.context['rooms'][0].name, 'CS Lecture Hall')

        # Capacity filter (capacity >= 50)
        res_cap = self.client.get('/?min_capacity=50')
        self.assertEqual(res_cap.status_code, 200)
        self.assertEqual(len(res_cap.context['rooms']), 1)
        self.assertEqual(res_cap.context['rooms'][0].name, 'CS Lecture Hall')

    def test_room_list_form_validation_errors_displayed(self):
        """Friendly validation messages appear for past dates and end time <= start time."""
        # Past date
        res_past = self.client.get(
            '/?date=2020-01-01&start_time=09:00&end_time=11:00'
        )
        self.assertEqual(res_past.status_code, 200)
        self.assertIn('Past dates cannot be searched', res_past.content.decode())

        # End time before start time
        date_str = self.tomorrow.isoformat()
        res_time = self.client.get(
            f'/?date={date_str}&start_time=14:00&end_time=10:00'
        )
        self.assertEqual(res_time.status_code, 200)
        self.assertIn('End time must be later than start time', res_time.content.decode())

    def test_room_list_privacy_guarantee(self):
        """Visitors and requesters must never see anyone's name or reservation purpose on room list."""
        date_str = self.tomorrow.isoformat()
        response = self.client.get(
            f'/?date={date_str}&start_time=10:00&end_time=12:00'
        )
        content = response.content.decode()
        self.assertNotIn('secret_requester_john', content)
        self.assertNotIn(self.secret_purpose, content)

    def test_room_list_board_view_toggle(self):
        """Switching to ?view=board displays the Availability Board timetable."""
        response = self.client.get('/?view=board')
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('timetable-wrapper', content)
        self.assertIn('Availability Board', content)


# ---------------------------------------------------------------------------
# Availability Board Timetable Tests (Phase 3C)
# ---------------------------------------------------------------------------

class AvailabilityBoardViewTests(TestCase):
    """
    Integration tests for the Availability Board timetable view (/board/),
    testing HTTP 200 response, day navigation, building filtering,
    the 'now' line today marker, and strict multi-role privacy enforcement:
      - Visitors see only 'Reserved' and the time.
      - Logged-in owners see their own reservation purpose.
      - Non-owner requesters do not see other people's purposes.
      - Staff users see all purposes and requester names.
    """

    def setUp(self):
        self.staff_user = User.objects.create_user(
            username='board_admin_user', password='pass', is_staff=True
        )
        self.owner_student = User.objects.create_user(
            username='secret_student_sam',
            first_name='Sam',
            last_name='Student',
            password='pass',
        )
        self.other_student = User.objects.create_user(
            username='other_student_jane',
            password='pass',
        )

        self.it_room = Room.objects.create(
            name='CCS Board Lab 1',
            building='IT Building',
            room_type='laboratory',
            capacity=40,
            is_active=True,
        )
        self.cs_room = Room.objects.create(
            name='CS Board Room 201',
            building='CS Building',
            room_type='lecture',
            capacity=50,
            is_active=True,
        )

        self.today = timezone.localdate()
        self.tomorrow = self.today + datetime.timedelta(days=1)
        self.yesterday = self.today - datetime.timedelta(days=1)

        self.secret_purpose = "Confidential Executive Planning Session [DEMO]"

        # Approved reservation for today 10:00 - 12:00
        Reservation.objects.create(
            room=self.it_room,
            requester=self.owner_student,
            processed_by=self.staff_user,
            reservation_date=self.today,
            start_time=datetime.time(10, 0),
            end_time=datetime.time(12, 0),
            purpose=self.secret_purpose,
            num_attendees=20,
            status='approved',
        )

    def test_board_page_returns_200_and_renders_timetable(self):
        """The /board/ route and root ?view=board both return 200 and render timetable."""
        res_board = self.client.get('/board/')
        self.assertEqual(res_board.status_code, 200)
        self.assertTemplateUsed(res_board, 'rooms/_board.html')
        self.assertIn('timetable-wrapper', res_board.content.decode())

        res_root = self.client.get('/?view=board')
        self.assertEqual(res_root.status_code, 200)
        self.assertTemplateUsed(res_root, 'rooms/_board.html')
        self.assertIn('timetable-wrapper', res_root.content.decode())

    def test_board_visitor_privacy_no_username_or_purpose(self):
        """Visitors see only 'Reserved' and the time. Never see usernames or purpose text."""
        response = self.client.get('/board/')
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()

        # Must show anonymous 'Reserved' block
        self.assertIn('Reserved', content)
        self.assertIn('10:00 AM – 12:00 PM', content)

        # Must NEVER leak username, full name, or purpose in HTML
        self.assertNotIn('secret_student_sam', content)
        self.assertNotIn('[DEMO]', content)
        self.assertNotIn('Confidential Executive Planning Session', content)

    def test_board_staff_sees_requester_and_purpose(self):
        """Staff members see reservation purpose and requester's name."""
        self.client.force_login(self.staff_user)
        response = self.client.get('/board/')
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()

        self.assertIn(self.secret_purpose, content)
        self.assertIn('secret_student_sam', content)

    def test_board_owner_sees_own_purpose_non_owner_does_not(self):
        """A logged-in requester sees their own reservation purpose, but other students do not."""
        # 1. Reservation owner
        self.client.force_login(self.owner_student)
        res_owner = self.client.get('/board/')
        content_owner = res_owner.content.decode()
        self.assertIn(self.secret_purpose, content_owner)

        # 2. Other logged-in student (non-owner)
        self.client.force_login(self.other_student)
        res_other = self.client.get('/board/')
        content_other = res_other.content.decode()
        self.assertNotIn(self.secret_purpose, content_other)
        self.assertNotIn('secret_student_sam', content_other)
        self.assertIn('Reserved', content_other)

    def test_board_now_line_only_appears_for_today(self):
        """The 'now' line marker appears only on today's timetable, never on tomorrow or yesterday."""
        # Today: has now line
        res_today = self.client.get('/board/')
        self.assertIn('timetable-now-line', res_today.content.decode())

        # Tomorrow: no now line
        tom_str = self.tomorrow.isoformat()
        res_tom = self.client.get(f'/board/?date={tom_str}')
        self.assertNotIn('timetable-now-line', res_tom.content.decode())

        # Yesterday: no now line
        yest_str = self.yesterday.isoformat()
        res_yest = self.client.get(f'/board/?date={yest_str}')
        self.assertNotIn('timetable-now-line', res_yest.content.decode())

    def test_board_building_filter(self):
        """Filtering by campus building scopes the displayed rooms and reservations."""
        # IT Building
        res_it = self.client.get('/board/?building=IT+Building')
        self.assertEqual(res_it.status_code, 200)
        content_it = res_it.content.decode()
        self.assertIn('CCS Board Lab 1', content_it)
        self.assertNotIn('CS Board Room 201', content_it)

        # CS Building
        res_cs = self.client.get('/board/?building=CS+Building')
        self.assertEqual(res_cs.status_code, 200)
        content_cs = res_cs.content.decode()
        self.assertIn('CS Board Room 201', content_cs)
        self.assertNotIn('CCS Board Lab 1', content_cs)

    def test_board_empty_state_on_unmatched_building(self):
        """Non-matching building selection renders empty state gracefully."""
        response = self.client.get('/board/?building=NonExistentBuilding')
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('No Rooms Found for this Selection', content)
        self.assertNotIn('timetable-row', content)



# ---------------------------------------------------------------------------
# Requester Reservation Flow Tests (Phase 4B)
# ---------------------------------------------------------------------------

class RequesterReservationViewTests(TestCase):
    """Integration tests for reserve, my_reservations, edit, and cancel views."""

    def setUp(self):
        from django.urls import reverse
        self.reverse = reverse

        self.staff_user = User.objects.create_user(
            username='req_staff', password='pass', is_staff=True
        )
        self.student = User.objects.create_user(
            username='student.demo', password='pass'
        )
        self.other_student = User.objects.create_user(
            username='other.student', password='pass'
        )

        self.room = Room.objects.create(
            name='Engineering Rm 101',
            building='Engineering Building',
            room_type='lecture',
            capacity=30,
            is_active=True,
        )
        self.inactive_room = Room.objects.create(
            name='Closed Rm 99',
            building='Old Building',
            room_type='lecture',
            capacity=20,
            is_active=False,
        )

        self.tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        self.yesterday = timezone.localdate() - datetime.timedelta(days=1)

        # Approved reservation on self.room tomorrow 10:00 - 12:00
        self.approved_res = Reservation.objects.create(
            room=self.room,
            requester=self.other_student,
            processed_by=self.staff_user,
            reservation_date=self.tomorrow,
            start_time=datetime.time(10, 0),
            end_time=datetime.time(12, 0),
            purpose='Approved Seminar',
            num_attendees=20,
            status='approved',
        )

    def test_login_required_redirects_with_next(self):
        """Anonymous users are redirected to login with ?next= on requester routes."""
        create_url = self.reverse('rooms:reservation_create', args=[self.room.pk])
        resp = self.client.get(create_url)
        self.assertRedirects(resp, f'/accounts/login/?next={create_url}', fetch_redirect_response=False)

        my_url = self.reverse('rooms:my_reservations')
        resp2 = self.client.get(my_url)
        self.assertRedirects(resp2, f'/accounts/login/?next={my_url}', fetch_redirect_response=False)

    def test_inactive_or_missing_room_returns_404(self):
        """Visiting the Reserve page for an inactive or missing room returns 404."""
        self.client.force_login(self.student)
        resp_inactive = self.client.get(
            self.reverse('rooms:reservation_create', args=[self.inactive_room.pk])
        )
        self.assertEqual(resp_inactive.status_code, 404)

        resp_missing = self.client.get(
            self.reverse('rooms:reservation_create', args=[999999])
        )
        self.assertEqual(resp_missing.status_code, 404)

    def test_prefill_from_query_params(self):
        """?date= and ?start= query params prefill the reservation form."""
        self.client.force_login(self.student)
        tom_str = self.tomorrow.isoformat()
        url = self.reverse('rooms:reservation_create', args=[self.room.pk]) + f'?date={tom_str}&start=14:00'
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        form = resp.context['form']
        self.assertEqual(form.initial['reservation_date'], self.tomorrow)
        self.assertEqual(form.initial['start_time'], datetime.time(14, 0))

    def test_overlap_past_bad_time_and_over_capacity_refused_with_messages(self):
        """Invalid submissions are refused with validation errors and messages."""
        self.client.force_login(self.student)
        url = self.reverse('rooms:reservation_create', args=[self.room.pk])

        # 1. Overlap with approved 10:00-12:00
        resp_overlap = self.client.post(url, {
            'reservation_date': self.tomorrow.isoformat(),
            'start_time': '11:00',
            'end_time': '13:00',
            'purpose': 'Conflict Meeting',
            'num_attendees': 10,
        })
        self.assertEqual(resp_overlap.status_code, 200)
        self.assertIn('already reserved (approved)', resp_overlap.content.decode())

        # 2. Past date
        resp_past = self.client.post(url, {
            'reservation_date': self.yesterday.isoformat(),
            'start_time': '14:00',
            'end_time': '15:00',
            'purpose': 'Past Meeting',
            'num_attendees': 10,
        })
        self.assertEqual(resp_past.status_code, 200)
        self.assertIn('cannot be in the past', resp_past.content.decode())

        # 3. End time <= start time
        resp_time = self.client.post(url, {
            'reservation_date': self.tomorrow.isoformat(),
            'start_time': '16:00',
            'end_time': '15:00',
            'purpose': 'Bad Time Order',
            'num_attendees': 10,
        })
        self.assertEqual(resp_time.status_code, 200)
        self.assertIn('End time must be later than the start time', resp_time.content.decode())

        # 4. Over capacity (room capacity is 30)
        resp_cap = self.client.post(url, {
            'reservation_date': self.tomorrow.isoformat(),
            'start_time': '14:00',
            'end_time': '15:00',
            'purpose': 'Too Many People',
            'num_attendees': 50,
        })
        self.assertEqual(resp_cap.status_code, 200)
        self.assertIn('only fits 30 people', resp_cap.content.decode())

    def test_create_success_redirects_to_my_reservations(self):
        """A valid reservation is saved as pending and redirects to My Reservations."""
        self.client.force_login(self.student)
        url = self.reverse('rooms:reservation_create', args=[self.room.pk])
        resp = self.client.post(url, {
            'reservation_date': self.tomorrow.isoformat(),
            'start_time': '14:00',
            'end_time': '16:00',
            'purpose': 'Student Org Workshop',
            'num_attendees': 25,
        })
        self.assertRedirects(resp, self.reverse('rooms:my_reservations'))
        created = Reservation.objects.get(purpose='Student Org Workshop')
        self.assertEqual(created.requester, self.student)
        self.assertEqual(created.status, 'pending')

    def test_my_reservations_shows_only_own_reservations(self):
        """Users only see their own reservations on My Reservations."""
        own_res = create_reservation(
            room=self.room,
            requester=self.student,
            reservation_date=self.tomorrow,
            start_time=datetime.time(14, 0),
            end_time=datetime.time(15, 0),
            purpose='My Own Study Group',
            num_attendees=10,
        )
        self.client.force_login(self.student)
        resp = self.client.get(self.reverse('rooms:my_reservations'))
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        self.assertIn('My Own Study Group', content)
        self.assertNotIn('Approved Seminar', content)  # belongs to other_student
        self.assertEqual(list(resp.context['reservations']), [own_res])

    def test_edit_and_cancel_other_users_reservation_returns_404(self):
        """Attempting to edit or cancel another user's reservation returns 404."""
        other_res = create_reservation(
            room=self.room,
            requester=self.other_student,
            reservation_date=self.tomorrow,
            start_time=datetime.time(14, 0),
            end_time=datetime.time(15, 0),
            purpose='Other Student Event',
            num_attendees=10,
        )
        self.client.force_login(self.student)

        resp_edit = self.client.get(self.reverse('rooms:reservation_edit', args=[other_res.pk]))
        self.assertEqual(resp_edit.status_code, 404)

        resp_cancel = self.client.post(self.reverse('rooms:reservation_cancel', args=[other_res.pk]))
        self.assertEqual(resp_cancel.status_code, 404)

    def test_only_pending_can_be_edited_or_cancelled(self):
        """Non-pending (e.g. approved) reservations cannot be edited or cancelled."""
        self.client.force_login(self.other_student)

        # approved_res belongs to other_student and is status='approved'
        resp_edit = self.client.get(
            self.reverse('rooms:reservation_edit', args=[self.approved_res.pk]),
            follow=True,
        )
        self.assertRedirects(resp_edit, self.reverse('rooms:my_reservations'))
        self.assertIn('Only pending reservations can be edited', resp_edit.content.decode())

        resp_cancel = self.client.post(
            self.reverse('rooms:reservation_cancel', args=[self.approved_res.pk]),
            follow=True,
        )
        self.assertRedirects(resp_cancel, self.reverse('rooms:my_reservations'))
        self.approved_res.refresh_from_db()
        self.assertEqual(self.approved_res.status, 'approved')

    def test_edit_revalidates_past_and_overlap(self):
        """Editing a pending reservation re-runs past-date and overlap validation."""
        pending_res = create_reservation(
            room=self.room,
            requester=self.student,
            reservation_date=self.tomorrow,
            start_time=datetime.time(14, 0),
            end_time=datetime.time(15, 0),
            purpose='Editable Session',
            num_attendees=10,
        )
        self.client.force_login(self.student)
        edit_url = self.reverse('rooms:reservation_edit', args=[pending_res.pk])

        # Move into past -> refused
        resp_past = self.client.post(edit_url, {
            'reservation_date': self.yesterday.isoformat(),
            'start_time': '14:00',
            'end_time': '15:00',
            'purpose': 'Editable Session',
            'num_attendees': 10,
        })
        self.assertEqual(resp_past.status_code, 200)
        self.assertIn('cannot be in the past', resp_past.content.decode())

        # Move into approved 10:00-12:00 -> refused
        resp_overlap = self.client.post(edit_url, {
            'reservation_date': self.tomorrow.isoformat(),
            'start_time': '10:30',
            'end_time': '11:30',
            'purpose': 'Editable Session',
            'num_attendees': 10,
        })
        self.assertEqual(resp_overlap.status_code, 200)
        self.assertIn('already reserved (approved)', resp_overlap.content.decode())

        # Valid edit -> saved
        resp_ok = self.client.post(edit_url, {
            'reservation_date': self.tomorrow.isoformat(),
            'start_time': '15:00',
            'end_time': '16:00',
            'purpose': 'Updated Session',
            'num_attendees': 12,
        })
        self.assertRedirects(resp_ok, self.reverse('rooms:my_reservations'))
        pending_res.refresh_from_db()
        self.assertEqual(pending_res.purpose, 'Updated Session')
        self.assertEqual(pending_res.start_time, datetime.time(15, 0))

    def test_cancel_requires_post(self):
        """GET on cancel endpoint returns 405 and leaves reservation pending; POST cancels it."""
        pending_res = create_reservation(
            room=self.room,
            requester=self.student,
            reservation_date=self.tomorrow,
            start_time=datetime.time(14, 0),
            end_time=datetime.time(15, 0),
            purpose='Cancel Test',
            num_attendees=10,
        )
        self.client.force_login(self.student)
        cancel_url = self.reverse('rooms:reservation_cancel', args=[pending_res.pk])

        # GET must not cancel
        resp_get = self.client.get(cancel_url)
        self.assertEqual(resp_get.status_code, 405)
        pending_res.refresh_from_db()
        self.assertEqual(pending_res.status, 'pending')

        # POST cancels
        resp_post = self.client.post(cancel_url)
        self.assertRedirects(resp_post, self.reverse('rooms:my_reservations'))
        pending_res.refresh_from_db()
        self.assertEqual(pending_res.status, 'cancelled')


# ---------------------------------------------------------------------------
# Phase 5C: check_data Management Command Tests
# ---------------------------------------------------------------------------

class CheckDataCommandTests(TestCase):
    """Tests for `python manage.py check_data` (read-only audit)."""

    def test_clean_database_reports_no_errors_or_warnings(self):
        """With valid room, user+profile, and reservation, check_data reports 0 errors and 0 warnings."""
        import io
        from django.core.management import call_command

        staff = User.objects.create_user(username='cd_staff', password='pass', is_staff=True)
        Profile.objects.create(user=staff, user_type='faculty', college_department='CCS')
        room = Room.objects.create(name='CD Room 1', building='Main', capacity=30, is_active=True)
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        Reservation.objects.create(
            room=room, requester=staff, processed_by=staff,
            reservation_date=tomorrow, start_time=datetime.time(9, 0),
            end_time=datetime.time(11, 0), purpose='Valid', num_attendees=10, status='approved',
        )

        out = io.StringIO()
        call_command('check_data', stdout=out)
        output = out.getvalue()
        self.assertIn('0 ERROR(s), 0 WARN(s).', output)

    def test_invalid_data_reported_and_database_unchanged(self):
        """check_data reports ERRORs/WARNs, exits non-zero, and never mutates the database."""
        import io
        from django.core.management import call_command

        user_no_prof = User.objects.create_user(username='no_prof_user', password='pass')
        user_bad_prof = User.objects.create_user(username='bad_prof_user', password='pass')
        Profile.objects.create(user=user_bad_prof, user_type='alien')

        bad_room = Room.objects.create(
            name='Luxe Ocean Suite', building='', capacity=0, is_active=True, image='rooms/nonexistent.png'
        )
        yesterday = timezone.localdate() - datetime.timedelta(days=1)

        # Bad time order + unknown status
        Reservation.objects.create(
            room=bad_room, requester=user_no_prof, reservation_date=yesterday,
            start_time=datetime.time(14, 0), end_time=datetime.time(12, 0),
            purpose='Bad Time', num_attendees=1, status='weird_status',
        )
        # Overlapping approved reservations without processed_by
        Reservation.objects.create(
            room=bad_room, requester=user_no_prof, reservation_date=yesterday,
            start_time=datetime.time(9, 0), end_time=datetime.time(11, 0),
            purpose='Overlap 1', num_attendees=1, status='approved',
        )
        Reservation.objects.create(
            room=bad_room, requester=user_no_prof, reservation_date=yesterday,
            start_time=datetime.time(10, 0), end_time=datetime.time(12, 0),
            purpose='Overlap 2', num_attendees=1, status='approved',
        )
        # Past pending + declined without remarks
        Reservation.objects.create(
            room=bad_room, requester=user_no_prof, reservation_date=yesterday,
            start_time=datetime.time(13, 0), end_time=datetime.time(14, 0),
            purpose='Past Pending', num_attendees=1, status='pending',
        )
        Reservation.objects.create(
            room=bad_room, requester=user_no_prof, reservation_date=yesterday,
            start_time=datetime.time(15, 0), end_time=datetime.time(16, 0),
            purpose='Declined No Remarks', num_attendees=1, status='declined', admin_remarks='',
        )

        counts_before = (Room.objects.count(), Reservation.objects.count(), User.objects.count(), Profile.objects.count())

        out = io.StringIO()
        with self.assertRaises(SystemExit) as cm:
            call_command('check_data', stdout=out)
        self.assertEqual(cm.exception.code, 1)

        output = out.getvalue()
        self.assertIn('[ERROR] Reservations with end_time <= start_time', output)
        self.assertIn('[ERROR] Overlapping approved reservations', output)
        self.assertIn('[ERROR] Reservations with unknown status', output)
        self.assertIn('[ERROR] Profiles with unknown user_type', output)
        self.assertIn('[WARN]  Users without a Profile (usernames)', output)
        self.assertIn('no_prof_user', output)
        self.assertIn('[WARN]  Leftover legacy hotel rooms', output)

        # Strictly read-only: counts unchanged
        counts_after = (Room.objects.count(), Reservation.objects.count(), User.objects.count(), Profile.objects.count())
        self.assertEqual(counts_before, counts_after)


class ReservePageRoomImageTests(TestCase):
    """Tests for the room photo and placeholder on /reserve/<room_id>/."""

    def test_reserve_page_renders_image_or_placeholder(self):
        """Reserve page renders <img> when room has an image, and placeholder when it does not."""
        import io
        import shutil
        import tempfile
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from django.urls import reverse
        from PIL import Image

        user = User.objects.create_user(username='img_tester', password='pass')
        self.client.force_login(user)

        # 1. Room without image -> placeholder
        no_img_room = Room.objects.create(
            name='Plain Room', building='Main', room_type='lecture', capacity=20
        )
        resp_no_img = self.client.get(reverse('rooms:reservation_create', args=[no_img_room.pk]))
        self.assertEqual(resp_no_img.status_code, 200)
        html_no_img = resp_no_img.content.decode()
        self.assertIn('reserve-room-placeholder', html_no_img)
        self.assertNotIn('reserve-room-thumb', html_no_img)

        # 2. Room with image -> <img> with room.image.url
        tmp_media = tempfile.mkdtemp()
        try:
            with override_settings(MEDIA_ROOT=tmp_media):
                buf = io.BytesIO()
                Image.new('RGB', (16, 10)).save(buf, format='PNG')
                img_file = SimpleUploadedFile('thumb.png', buf.getvalue(), content_type='image/png')
                with_img_room = Room.objects.create(
                    name='Photo Room', building='IT', room_type='laboratory', capacity=30, image=img_file
                )
                resp_img = self.client.get(reverse('rooms:reservation_create', args=[with_img_room.pk]))
                self.assertEqual(resp_img.status_code, 200)
                html_img = resp_img.content.decode()
                self.assertIn('reserve-room-thumb', html_img)
                self.assertIn(with_img_room.image.url, html_img)
        finally:
            shutil.rmtree(tmp_media, ignore_errors=True)


class EarlyReservationCompletionTests(TestCase):
    """Unit and integration tests for the Early Room Reservation Completion feature."""

    def setUp(self):
        self.room = Room.objects.create(
            name='Test Lab 1', building='CCS Building', room_type='laboratory', capacity=40
        )
        # Create users for all three roles: student, student_organization, faculty
        self.student = User.objects.create_user(username='student_user', password='pass')
        Profile.objects.create(user=self.student, user_type='student', college_department='CS')

        self.org_user = User.objects.create_user(username='org_user', password='pass')
        Profile.objects.create(user=self.org_user, user_type='student_organization', college_department='Student Council')

        self.faculty = User.objects.create_user(username='faculty_user', password='pass')
        Profile.objects.create(user=self.faculty, user_type='faculty', college_department='Engineering')

        self.other_user = User.objects.create_user(username='other_user', password='pass')
        Profile.objects.create(user=self.other_user, user_type='student')

        self.staff_user = User.objects.create_user(username='admin_user', password='pass', is_staff=True)

        self.today = timezone.localdate()

    def test_student_can_mark_active_approved_reservation_as_completed(self):
        """1. Student can mark an active approved reservation as completed."""
        # Active right now
        now = timezone.localtime()
        start = (now - datetime.timedelta(minutes=30)).time()
        end = (now + datetime.timedelta(hours=1)).time()

        res = Reservation.objects.create(
            room=self.room,
            requester=self.student,
            reservation_date=self.today,
            start_time=start,
            end_time=end,
            purpose='CS Study Group',
            num_attendees=10,
            status='approved',
        )

        self.client.force_login(self.student)
        url = reverse('rooms:reservation_complete', args=[res.pk])
        resp = self.client.post(url)
        self.assertRedirects(resp, reverse('rooms:my_reservations'))

        res.refresh_from_db()
        self.assertEqual(res.status, 'completed')
        self.assertTrue(res.is_early_completion)
        self.assertIsNotNone(res.completed_at)
        self.assertEqual(res.start_time, start)
        self.assertEqual(res.end_time, end)

    def test_student_organization_can_mark_active_approved_reservation_as_completed(self):
        """2. Student Organization can mark an active approved reservation as completed."""
        now = timezone.localtime()
        start = (now - datetime.timedelta(minutes=15)).time()
        end = (now + datetime.timedelta(hours=2)).time()

        res = Reservation.objects.create(
            room=self.room,
            requester=self.org_user,
            reservation_date=self.today,
            start_time=start,
            end_time=end,
            purpose='Org Officer Meeting',
            num_attendees=15,
            status='approved',
        )

        self.client.force_login(self.org_user)
        url = reverse('rooms:reservation_complete', args=[res.pk])
        resp = self.client.post(url)
        self.assertRedirects(resp, reverse('rooms:my_reservations'))

        res.refresh_from_db()
        self.assertEqual(res.status, 'completed')
        self.assertTrue(res.is_early_completion)
        self.assertIsNotNone(res.completed_at)

    def test_faculty_can_mark_active_approved_reservation_as_completed(self):
        """3. Faculty can mark an active approved reservation as completed."""
        now = timezone.localtime()
        start = (now - datetime.timedelta(minutes=20)).time()
        end = (now + datetime.timedelta(hours=1)).time()

        res = Reservation.objects.create(
            room=self.room,
            requester=self.faculty,
            reservation_date=self.today,
            start_time=start,
            end_time=end,
            purpose='Consultation Hour',
            num_attendees=5,
            status='approved',
        )

        self.client.force_login(self.faculty)
        url = reverse('rooms:reservation_complete', args=[res.pk])
        resp = self.client.post(url)
        self.assertRedirects(resp, reverse('rooms:my_reservations'))

        res.refresh_from_db()
        self.assertEqual(res.status, 'completed')
        self.assertTrue(res.is_early_completion)

    def test_completion_confirmation_modal_appears_in_my_reservations_html(self):
        """4 & 5. The completion button and confirmation modal appear for active approved reservations."""
        now = timezone.localtime()
        start = (now - datetime.timedelta(minutes=10)).time()
        end = (now + datetime.timedelta(hours=1)).time()

        res = Reservation.objects.create(
            room=self.room,
            requester=self.student,
            reservation_date=self.today,
            start_time=start,
            end_time=end,
            purpose='Workshop',
            num_attendees=10,
            status='approved',
        )

        self.client.force_login(self.student)
        resp = self.client.get(reverse('rooms:my_reservations'))
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()

        self.assertIn('Mark as Completed', content)
        self.assertIn(f'completeModal{res.pk}', content)
        self.assertIn('Complete Room Usage Early', content)
        self.assertIn('Are you sure you have finished using', content)
        self.assertIn('Confirm Completion', content)

    def test_other_users_cannot_complete_someone_elses_reservation(self):
        """11. Other users cannot complete someone else's reservation (returns 404)."""
        now = timezone.localtime()
        start = (now - datetime.timedelta(minutes=10)).time()
        end = (now + datetime.timedelta(hours=1)).time()

        res = Reservation.objects.create(
            room=self.room,
            requester=self.student,
            reservation_date=self.today,
            start_time=start,
            end_time=end,
            purpose='Student Event',
            num_attendees=10,
            status='approved',
        )

        self.client.force_login(self.other_user)
        url = reverse('rooms:reservation_complete', args=[res.pk])
        resp = self.client.post(url)
        self.assertEqual(resp.status_code, 404)

        res.refresh_from_db()
        self.assertEqual(res.status, 'approved')
        self.assertFalse(res.is_early_completion)

    def test_already_completed_and_cancelled_cannot_be_completed_again(self):
        """12. Already completed and cancelled reservations cannot be completed again."""
        now = timezone.localtime()
        start = (now - datetime.timedelta(minutes=10)).time()
        end = (now + datetime.timedelta(hours=1)).time()

        # Completed reservation
        res_comp = Reservation.objects.create(
            room=self.room,
            requester=self.student,
            reservation_date=self.today,
            start_time=start,
            end_time=end,
            purpose='Done Event',
            num_attendees=10,
            status='completed',
            completed_at=now,
            is_early_completion=True,
        )

        # Cancelled reservation
        res_canc = Reservation.objects.create(
            room=self.room,
            requester=self.student,
            reservation_date=self.today,
            start_time=start,
            end_time=end,
            purpose='Cancelled Event',
            num_attendees=10,
            status='cancelled',
        )

        self.client.force_login(self.student)

        # Attempt to complete already completed
        resp1 = self.client.post(reverse('rooms:reservation_complete', args=[res_comp.pk]))
        self.assertRedirects(resp1, reverse('rooms:my_reservations'))

        # Attempt to complete cancelled
        resp2 = self.client.post(reverse('rooms:reservation_complete', args=[res_canc.pk]))
        self.assertRedirects(resp2, reverse('rooms:my_reservations'))

    def test_cannot_complete_before_scheduled_start_time(self):
        """8. Cannot complete before scheduled start time."""
        now = timezone.localtime()
        if now.hour < 20:
            res_date = self.today
            future_start = (now + datetime.timedelta(hours=1)).time()
            future_end = (now + datetime.timedelta(hours=2)).time()
        else:
            res_date = self.today + datetime.timedelta(days=1)
            future_start = datetime.time(9, 0)
            future_end = datetime.time(11, 0)

        res = Reservation.objects.create(
            room=self.room,
            requester=self.student,
            reservation_date=res_date,
            start_time=future_start,
            end_time=future_end,
            purpose='Future Event',
            num_attendees=10,
            status='approved',
        )

        self.client.force_login(self.student)
        resp = self.client.post(reverse('rooms:reservation_complete', args=[res.pk]))
        self.assertRedirects(resp, reverse('rooms:my_reservations'))

        res.refresh_from_db()
        self.assertEqual(res.status, 'approved')
        self.assertFalse(res.is_early_completion)

    def test_room_becomes_available_after_early_completion_in_availability(self):
        """9 & 10. Room becomes available for the remaining time when marked completed."""
        now = timezone.localtime()
        start = (now - datetime.timedelta(minutes=30)).time()
        end = (now + datetime.timedelta(hours=1)).time()

        res = Reservation.objects.create(
            room=self.room,
            requester=self.student,
            reservation_date=self.today,
            start_time=start,
            end_time=end,
            purpose='CS Class',
            num_attendees=20,
            status='approved',
        )

        # Before completion: current_status is "In use until ..."
        status_before = current_status(self.room, now=now)
        self.assertIn("In use until", status_before)

        # Mark completed early
        from rooms.services import complete_reservation
        complete_reservation(res, self.student)

        # After completion: current_status is "Free now"
        status_after = current_status(self.room, now=now)
        self.assertEqual(status_after, "Free now")

    def test_admin_reservation_list_and_reports_reflect_completed_early(self):
        """13. The administrative interface correctly displays early-completed reservations."""
        now = timezone.localtime()
        start = (now - datetime.timedelta(minutes=30)).time()
        end = (now + datetime.timedelta(hours=1)).time()

        res = Reservation.objects.create(
            room=self.room,
            requester=self.faculty,
            reservation_date=self.today,
            start_time=start,
            end_time=end,
            purpose='Completed Early Lecture',
            num_attendees=10,
            status='completed',
            completed_at=now,
            is_early_completion=True,
        )

        self.client.force_login(self.staff_user)

        # 1. Manage reservations list (History tab)
        resp = self.client.get(reverse('dashboard:reservation_list') + '?tab=history')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Early', resp.content.decode())

        # 2. Reports
        resp_reports = self.client.get(reverse('dashboard:reports'))
        self.assertEqual(resp_reports.status_code, 200)
        self.assertIn('Completed:', resp_reports.content.decode())


class AutomaticReservationCompletionTests(TestCase):
    """Integration and unit tests for automatic reservation completion based on scheduled end time."""

    def setUp(self):
        self.staff_user = User.objects.create_user(
            username='staff_auto',
            email='staff_auto@msu.edu.ph',
            password='TestPassword123!',
            is_staff=True,
        )
        self.student = User.objects.create_user(
            username='student_auto',
            email='student_auto@msu.edu.ph',
            password='TestPassword123!',
        )
        Profile.objects.create(
            user=self.student,
            user_type='student',
            college_department='College of Engineering',
            contact_number='09123456789',
        )
        self.room = Room.objects.create(
            name='Auto Test Room',
            building='Engineering Complex',
            capacity=40,
            is_active=True,
        )
        self.today = timezone.localdate()

    def test_past_date_approved_reservation_is_auto_completed(self):
        """Approved reservations from past dates automatically complete with is_early_completion=False."""
        yesterday = self.today - datetime.timedelta(days=1)
        res = Reservation.objects.create(
            room=self.room,
            requester=self.student,
            reservation_date=yesterday,
            start_time=datetime.time(8, 0),
            end_time=datetime.time(10, 0),
            purpose='Yesterday Workshop',
            num_attendees=15,
            status='approved',
        )

        count = complete_expired_reservations()
        self.assertEqual(count, 1)

        res.refresh_from_db()
        self.assertEqual(res.status, 'completed')
        self.assertFalse(res.is_early_completion)
        self.assertIsNotNone(res.completed_at)
        local_completed = timezone.localtime(res.completed_at)
        self.assertEqual(local_completed.date(), yesterday)
        self.assertEqual(local_completed.time(), datetime.time(10, 0))

    def test_today_expired_approved_reservation_is_auto_completed(self):
        """Approved reservations earlier today whose end time has passed are auto-completed."""
        now = timezone.localtime()
        # Set a past slot for today (e.g. 2 hours ago to 1 hour ago)
        # If current time is early morning, pick an earlier time
        past_end_dt = now - datetime.timedelta(minutes=10)
        past_start_dt = now - datetime.timedelta(hours=1)

        res = Reservation.objects.create(
            room=self.room,
            requester=self.student,
            reservation_date=now.date(),
            start_time=past_start_dt.time(),
            end_time=past_end_dt.time(),
            purpose='Earlier Today Meeting',
            num_attendees=10,
            status='approved',
        )

        count = complete_expired_reservations()
        self.assertEqual(count, 1)

        res.refresh_from_db()
        self.assertEqual(res.status, 'completed')
        self.assertFalse(res.is_early_completion)
        local_completed = timezone.localtime(res.completed_at)
        self.assertEqual(local_completed.time().hour, past_end_dt.time().hour)
        self.assertEqual(local_completed.time().minute, past_end_dt.time().minute)

    def test_active_and_upcoming_reservations_are_not_completed(self):
        """Active reservations and future upcoming reservations remain approved."""
        now = timezone.localtime()
        active_start = (now - datetime.timedelta(minutes=15)).time()
        active_end = (now + datetime.timedelta(minutes=45)).time()

        res_active = Reservation.objects.create(
            room=self.room,
            requester=self.student,
            reservation_date=now.date(),
            start_time=active_start,
            end_time=active_end,
            purpose='Active Right Now',
            num_attendees=5,
            status='approved',
        )

        res_tomorrow = Reservation.objects.create(
            room=self.room,
            requester=self.student,
            reservation_date=now.date() + datetime.timedelta(days=1),
            start_time=datetime.time(9, 0),
            end_time=datetime.time(11, 0),
            purpose='Tomorrow Lecture',
            num_attendees=20,
            status='approved',
        )

        count = complete_expired_reservations()
        self.assertEqual(count, 0)

        res_active.refresh_from_db()
        self.assertEqual(res_active.status, 'approved')
        res_tomorrow.refresh_from_db()
        self.assertEqual(res_tomorrow.status, 'approved')

    def test_management_command_completes_expired_reservations(self):
        """The complete_expired_reservations management command runs and updates records."""
        from io import StringIO
        yesterday = self.today - datetime.timedelta(days=2)
        res = Reservation.objects.create(
            room=self.room,
            requester=self.student,
            reservation_date=yesterday,
            start_time=datetime.time(13, 0),
            end_time=datetime.time(15, 0),
            purpose='Old Session',
            num_attendees=8,
            status='approved',
        )

        out = StringIO()
        call_command('complete_expired_reservations', stdout=out)
        self.assertIn('Successfully auto-completed 1 expired reservation', out.getvalue())

        res.refresh_from_db()
        self.assertEqual(res.status, 'completed')

    def test_jit_auto_completion_on_my_reservations_view(self):
        """Loading my_reservations automatically completes expired reservations."""
        yesterday = self.today - datetime.timedelta(days=1)
        res = Reservation.objects.create(
            room=self.room,
            requester=self.student,
            reservation_date=yesterday,
            start_time=datetime.time(14, 0),
            end_time=datetime.time(16, 0),
            purpose='Past CS Meeting',
            num_attendees=12,
            status='approved',
        )

        self.client.force_login(self.student)
        resp = self.client.get(reverse('rooms:my_reservations'))
        self.assertEqual(resp.status_code, 200)

        res.refresh_from_db()
        self.assertEqual(res.status, 'completed')
        self.assertFalse(res.is_early_completion)

    def test_early_completion_and_auto_completion_distinction(self):
        """Early manual completion preserves is_early_completion=True, while auto-completion has False."""
        now = timezone.localtime()

        # Res 1: Early completed
        res_early = Reservation.objects.create(
            room=self.room,
            requester=self.student,
            reservation_date=now.date(),
            start_time=(now - datetime.timedelta(hours=2)).time(),
            end_time=(now + datetime.timedelta(hours=1)).time(),
            purpose='Early Exit Lecture',
            num_attendees=10,
            status='approved',
        )
        early_time = now - datetime.timedelta(minutes=30)
        res_early.status = 'completed'
        res_early.completed_at = early_time
        res_early.is_early_completion = True
        res_early.save()

        # Res 2: Expired normally
        res_normal = Reservation.objects.create(
            room=self.room,
            requester=self.student,
            reservation_date=now.date() - datetime.timedelta(days=1),
            start_time=datetime.time(8, 0),
            end_time=datetime.time(10, 0),
            purpose='Natural End',
            num_attendees=15,
            status='approved',
        )

        complete_expired_reservations()

        res_early.refresh_from_db()
        self.assertEqual(res_early.status, 'completed')
        self.assertTrue(res_early.is_early_completion)
        self.assertEqual(res_early.completed_at, early_time)

        res_normal.refresh_from_db()
        self.assertEqual(res_normal.status, 'completed')
        self.assertFalse(res_normal.is_early_completion)


