# Test & Quality Report — MSU-SND Room Checker and Reservation System

## 1. Automated Test Summary

| Module | Test Count | What It Covers |
|---|---|---|
| `accounts/tests.py` | 20 | Registration (User+Profile atomic), duplicate username/email, role redirects, safe `?next`, POST-only logout, Profile `get_or_create`, redesigned auth templates & background asset |
| `rooms/tests.py` | 48 | `Reservation.clean()` overlap/capacity/past rules, `rooms_with_status`, `day_schedule`, `current_status`, `AvailabilityBoard`, `reservation_create/edit/cancel`, `my_reservations`, room image/placeholder, `check_data` |
| `dashboard/tests.py` | 27 | `@staff_required`, stat cards, tabs & search, single-query conflict detection, approve/decline services, room CRUD & `ProtectedError`, user toggle/delete & self-protection, reports, print & CSV injection |
| `dashboard/test_navigation.py` | 6 | Rendered sidebar/topbar link crawl for anonymous/student/staff, nested active highlights, POST-only GET rejection, styled 403/404 pages |
| `luxestay/tests_integration.py` | 11 | Full E2E flows (register → reserve → approve → occupied → board privacy), permissions matrix across all URLs, query-count upper bounds |
| `luxestay/tests_security_and_edge.py` | 9 | Privilege escalation, fake `.png` upload, XSS escaping, styled 404/403/500 (`DEBUG=False`), URL robustness sweep, validation boundaries, case-insensitive register, Manila timezone midnight, concurrency |
| **Total** | **121** | **All 121 automated tests passing (`python manage.py test`)** |

---

## 2. Responsive, Accessibility, and Contrast Checks

- **WCAG 2.1 Contrast (`tools/contrast_audit.py`)**: All **12** design-token pairs pass (`4.73:1` to `16.29:1`; minimum `4.5:1` normal text, `3.0:1` large text).
- **Accessibility**:
  - Added `<a href="#main-content" class="visually-hidden-focusable">Skip to main content</a>` in `templates/base.html`.
  - Labels on all form inputs, `aria-label` on icon-only buttons, status pills always show text alongside color, and visible maroon+champagne focus rings.
- **Responsive (`320px`–`2560px`)**:
  - Audited via CSS & templates: fluid `clamp()` type scale, `viewport-fit=cover`, `16px` mobile inputs, card-stack tables below `900px`, `.toolbar-search` wrapping, sticky Reserve room card, and desktop full-width Availability Board (`>= 1024px`).
  - *Note:* Phone/tablet viewports (`320px`–`1024px`) were **not checked visually** in a live browser in this environment; use `tools/layout_audit.js` in DevTools for live confirmation.

---

## 3. Known Limitations

- **No overnight reservations**: `end_time` must be later than `start_time` on the same calendar date.
- **No email/SMS notifications**: Status updates and admin remarks are shown in **My Reservations**.
- **`DEBUG`-only media serving**: Uploaded room photos are served by Django only when `DEBUG=True`; production requires Nginx/Apache media aliasing.
- **HTTPS settings off locally**: `DJANGO_HTTPS=1` is off by default so `runserver` works over HTTP; enable `DJANGO_DEBUG=0` and `DJANGO_HTTPS=1` in production.

---

## 4. Manual Test Checklist (For Student QA)

| Test | Steps | Expected Result | Pass/Fail | Date | Tester |
|---|---|---|---|---|---|
| Register & Login | Register a new student account, log out, log back in | Account created with Profile, logged in, redirected to `/` | | | |
| Availability Search & Board | Search a date/time on `/`, switch to Availability Board | Available/Occupied pills accurate; board shows blocks without exposing others' names | | | |
| Reserve from Board | Click a free `+` cell on the board, submit form | Date & start time prefilled; request saved as `Pending` in My Reservations | | | |
| Edit & Cancel Pending | Edit a pending request, then cancel it via modal | Changes saved; cancel sets status to `Cancelled` | | | |
| Admin Approve & Conflict | Log in as `admin`, approve a request, check conflicting row | Approved room shows `Occupied`; conflicting row shows `CONFLICT` and cannot be approved | | | |
| Admin Decline with Remarks | Decline a pending request with remarks | Requester sees `Declined` and the remarks in My Reservations | | | |
| Manage Rooms & Users | Add room with photo, deactivate it, try deleting a room with reservations | Photo uploads; deactivated room hidden from `/`; protected room deletion refused | | | |
| Reports & Print/CSV | Filter `/manage/reports/`, click Print and Export CSV | Print shows MSU-SND logo & full name; CSV downloads cleanly | | | |
