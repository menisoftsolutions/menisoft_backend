"""Staff check in and out with their face; the office sees the day and marks it."""

import datetime
import logging
import math
import secrets
from collections import Counter

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Prefetch, Q
from django.http import FileResponse
from django.utils import timezone
from ninja import File, Form, Query, Router
from ninja.files import UploadedFile
from ninja.throttling import AnonRateThrottle

from accounts.access import Allow, Forbidden
from attendance.access import AttendanceViewer, visible_staff
from attendance.faces import ManyFaces, NoFace, NoModels, face_of, same_person
from attendance.models import Attendance
from attendance.rules import (
    NotAllowed, Outside, arrives_late, find_branch, live_otp, may_check_out, month_of, months_of, new_otp,
    shift_times, use_otp, with_day_status,
)
from attendance.schemas import (
    AttendanceResponse, DayIn, DayListOut, DayParams, FaceIn, FaceResponse, LookupIn, LookupResponse,
    MessageOut, MonthParams, MonthResponse, OtpResponse,
)
from branches.geocoding import LookupFailed, find_address
from branches.schemas import AddressResponse, PointIn
from core.lists import list_response
from core.responses import error, success
from staff.files import BadFile, make_snapshot
from staff.models import StaffMember, delete_file

router = Router(tags=["Attendance"], auth=Allow())
logger = logging.getLogger(__name__)

NO_STAFF = "Staff member not found."
NO_PHOTO = "Photo not found."
NOT_REGISTERED = "This mobile number is not registered."
EARLY = "Early check-out is not allowed. Please contact the admin."
WRONG_OTP = "That OTP is wrong or has expired. Contact the admin for a new one."


class AddressThrottle(AnonRateThrottle):
    """Counted apart from the face checks, so looking up the address does not use them up."""

    scope = "attendance_address"


class LookupThrottle(AnonRateThrottle):
    """Counted apart too: each visit asks whose number it is, then checks the face."""

    scope = "attendance_lookup"


# the page is open to anyone, so guessing has to be slow
FACE_LIMIT = [AnonRateThrottle("20/m")]
LOOKUP_LIMIT = [LookupThrottle("20/m")]
# the page asks again only when the device has moved
ADDRESS_LIMIT = [AddressThrottle("30/m")]
# a spot's address hardly changes, and the address service wants few calls
ADDRESS_SECONDS = 30 * 24 * 3600
ADDRESS_WAIT = 4
STATES = {
    "in": "Checked in.",
    "out": "Checked out.",
    "done": "You have already checked out today.",
}


def _may_change(request, staff_id):
    """Nobody vouches for themselves; without attendance.view, only for the teams they lead."""
    if not request.auth.is_superuser and StaffMember.objects.filter(
            pk=staff_id, user=request.auth).exists():
        raise Forbidden("You cannot do this for yourself.")
    if StaffMember.objects.filter(pk=staff_id).exists() and not visible_staff(request.auth).filter(pk=staff_id).exists():
        raise Forbidden("You can only change attendance for your own team.")


def _face_on_file(staff):
    """The face in their photo, worked out now if the photo came before face check-in."""
    if staff.face is None and staff.photo:
        try:
            with staff.photo.open("rb") as photo:
                staff.face = face_of(photo.read())
        except (NoFace, ManyFaces, FileNotFoundError):
            return None
        staff.save(update_fields=["face"])
    return staff.face


def _address(latitude, longitude):
    """The street address of the device, or "" when it cannot be had quickly."""
    if latitude is None:
        return ""
    key = f"address:{latitude:.4f},{longitude:.4f}"
    address = cache.get(key)
    if address is None:
        try:
            address = find_address(latitude, longitude, timeout=ADDRESS_WAIT)
        except LookupFailed:
            return ""
        cache.set(key, address, ADDRESS_SECONDS)
    return address


def _staff_with(phone):
    return StaffMember.objects.select_related("branch", "job_title").filter(
        phone=phone, is_active=True).first()


def _visit(staff, now):
    """Their record today, if there is one, and what a visit now would do."""
    record = Attendance.objects.filter(staff=staff, date=timezone.localdate(now)).first()
    if record is None or record.check_in is None:
        return record, "in"
    if record.check_out:
        return record, "done"
    return record, "out"


def _ask_for_otp(away, state):
    return f"{away} Contact the admin and get an OTP to check {state}."


def _otp_out(otp, now):
    return {"code": otp.code, "expires_in": math.ceil((otp.expires_at - now).total_seconds())}


# Staff: the attendance page, with their mobile number and face, at their branch

@router.post(
    "/lookup", auth=None, throttle=LOOKUP_LIMIT,
    response={200: LookupResponse, 400: LookupResponse},
)
def look_up(request, payload: LookupIn):
    """Whose number this is and what a visit now would do, for the page to ask them
    before it takes their picture. Nothing is recorded."""
    staff = _staff_with(payload.phone)
    if staff is None:
        return 400, error(NOT_REGISTERED)
    now = timezone.now()
    _, state = _visit(staff, now)
    if state == "out" and not may_check_out(staff, now):
        return 400, error(EARLY)
    outside = None
    if state != "done" and payload.latitude is not None:
        try:
            find_branch(staff, payload.latitude, payload.longitude, timezone.localdate(now))
        except Outside as away:
            outside = _ask_for_otp(away, state)
        except NotAllowed:
            # no OTP gets round these: the check will say so
            pass
    return 200, success("Staff member found.", {
        "state": state,
        "name": staff.full_name,
        "job_title": staff.job_title.name,
        "branch": staff.branch.name,
        "outside": outside,
    })


@router.post(
    "/face", auth=None, throttle=FACE_LIMIT,
    response={200: FaceResponse, 400: FaceResponse, 403: FaceResponse, 503: FaceResponse},
)
def check_by_face(request, payload: Form[FaceIn], photo: File[UploadedFile]):
    """Checks in, or out if they are already in, once the camera sees the face in their photo.
    Outside their branches that also takes the office's OTP: 403 without a working one."""
    staff = _staff_with(payload.phone)
    if staff is None:
        return 400, error(NOT_REGISTERED)

    try:
        snapshot = make_snapshot(photo)
    except BadFile as bad:
        return 400, error(str(bad))
    try:
        on_file = _face_on_file(staff)
        if on_file is None:
            return 400, error("There is no clear photo of you on file. Ask the office to add one.")
        seen = face_of(snapshot.read())
    except NoFace:
        return 400, error(
            "Sorry, no faces detected in the live camera feed. Please ensure that your face is "
            "well-lit and visible to the camera, and try again.")
    except ManyFaces as many:
        return 400, error(
            f"Sorry, {many.count} faces detected in the live camera feed. Please ensure that only "
            "your face is visible to the camera, and try again.")
    except NoModels as missing:
        logger.error("Face check is unavailable: %s", missing)
        return 503, error("Face check is not ready yet. Try again in a minute.")
    if not same_person(on_file, seen):
        return 400, error("Your face does not match your photo. Look straight at the camera and try again.")

    now = timezone.now()
    today = timezone.localdate(now)
    latitude, longitude = payload.latitude, payload.longitude
    record, state = _visit(staff, now)
    if state == "out" and not may_check_out(staff, now):
        return 400, error(EARLY)

    # none away from their branches: on a work-from-home day, or with an OTP
    branch = otp = None
    if state != "done":
        try:
            branch = find_branch(staff, latitude, longitude, today)
        except Outside as away:
            if payload.otp is None:
                return 403, error(_ask_for_otp(away, state))
            otp = live_otp(staff.pk, now)
            if otp is None or not secrets.compare_digest(otp.code, payload.otp):
                return 403, error(WRONG_OTP)
        except NotAllowed as no:
            return 400, error(str(no))

    address = ""
    if state in ("in", "out"):
        address = _address(latitude, longitude)
        snapshot.seek(0)
        if state == "in":
            record = record or Attendance(staff=staff, date=today)
            record.mode = Attendance.Mode.FACE
            # a part day the office marked stays; anything else it marked gives way: they came after all
            if record.status not in (Attendance.Status.PERMISSION, Attendance.Status.HALF_DAY):
                record.status = (
                    Attendance.Status.LATE if arrives_late(staff, today, now, branch)
                    else Attendance.Status.PRESENT)
            record.branch, record.check_in, record.in_photo = branch, now, snapshot
            record.in_address, record.in_latitude, record.in_longitude = address, latitude, longitude
        else:
            record.check_out, record.out_photo = now, snapshot
            record.out_address, record.out_latitude, record.out_longitude = address, latitude, longitude
        try:
            with transaction.atomic():
                # used up only by the check it lets through
                if otp and not use_otp(otp, now):
                    return 403, error(WRONG_OTP)
                record.save()
        except IntegrityError:
            # the same person, twice at once
            return 400, error("Your attendance is being saved. Try again in a moment.")

    # none away from their branches
    shown = record.branch or branch
    data = {
        "state": state,
        "name": staff.full_name,
        "employee_id": staff.employee_id,
        "job_title": staff.job_title.name,
        "branch": shown.name if shown else None,
        "address": address,
        "check_in": record.check_in,
        "check_out": record.check_out,
        **shift_times(staff, record),
    }
    return 200, success(STATES[state], data)


@router.get("/address", auth=None, throttle=ADDRESS_LIMIT, response={200: AddressResponse})
def get_address(request, point: Query[PointIn]):
    """Where the device is, for the attendance page to show; the same address a check-in keeps."""
    address = _address(point.latitude, point.longitude)
    return 200, success("Address found." if address else "No address found here.", {"address": address})


# Everyone's

@router.get("/teams", auth=AttendanceViewer(), response={200: dict})
def filter_teams(request):
    """The teams the page can be narrowed to: every active team for HR, a team lead's own otherwise."""
    from teams.leading import led_teams
    from teams.models import Team

    teams = Team.objects.filter(is_active=True) if request.auth.can("attendance.view") else led_teams(request.auth)
    return 200, success("Teams fetched.", [{"id": t.id, "name": t.name} for t in teams.order_by("name")])


@router.get("", auth=AttendanceViewer(), response={200: DayListOut})
def list_day(request, params: Query[DayParams]):
    # the monthly view has no day or status of its own, so its cards count today
    monthly = bool(params.year and params.month)
    day = timezone.localdate() if monthly else params.date or timezone.localdate()
    marked = Attendance.objects.filter(date=day)

    # everyone for HR and admins; a team lead their own teams; either may narrow it to one team
    scope = visible_staff(request.auth)
    if params.team is not None:
        scope = scope.filter(teams=params.team)

    def those(records):
        # those who have since left still show where they were marked
        return with_day_status(
            StaffMember.objects.filter(pk__in=scope.values("pk")).filter(
                Q(is_active=True) | Q(pk__in=records.values("staff"))), day)

    everyone = those(marked)
    staff = everyone if not monthly else those(
        Attendance.objects.filter(date__year=params.year, date__month=params.month))
    staff = staff.select_related("branch").prefetch_related(
        Prefetch("attendance", queryset=marked.select_related("branch"), to_attr="day"))
    # working from home is beside the status, not one of them
    if params.state and not monthly:
        if params.state == "work_from_home":
            staff = staff.filter(work_from_home=True)
        else:
            staff = staff.filter(day_status=None if params.state == "not_marked" else params.state)
    filters = {} if params.branch is None else {"branch": params.branch}
    response = list_response(
        "Attendance fetched.", staff, params,
        ["full_name", "employee_id", "phone", "branch__name"], **filters)
    if monthly:
        months = months_of(response["data"], params.year, params.month)
        for member in response["data"]:
            member.month = months[member.pk]

    # leave and part days are only in the total: they have no cards of their own
    counts = Counter(everyone.values_list("day_status", flat=True))
    response["meta"].update(
        staff_count=counts.total(),
        present_count=counts["present"],
        late_count=counts["late"],
        absent_count=counts["absent"],
        not_marked_count=counts[None],
    )
    return 200, response


@router.get(
    "/month/{int:staff_id}", auth=AttendanceViewer(), response={200: MonthResponse, 404: MonthResponse})
def get_month(request, staff_id: int, params: Query[MonthParams]):
    """One staff member's attendance calendar for a month, with its counts."""
    staff = visible_staff(request.auth).select_related("branch").filter(pk=staff_id).first()
    if staff is None:
        return 404, error(NO_STAFF)
    return 200, success("Attendance fetched.", month_of(staff, params.year, params.month))


def _photo(staff_id, day, field, name):
    record = Attendance.objects.filter(staff=staff_id, date=day).first()
    photo = getattr(record, field) if record else None
    # only the picture asked for: the day may have been cleared and marked again since it was listed
    if not photo or photo.name.rsplit("/", 1)[-1] != name:
        return 404, error(NO_PHOTO)
    try:
        response = FileResponse(photo.open(), content_type="image/webp")
    except FileNotFoundError:
        return 404, error(NO_PHOTO)
    # never kept: each look is a fresh download of what the camera saw
    response["Cache-Control"] = "private, no-store"
    return response


@router.get("/{int:staff_id}/{day}/in-photo", auth=AttendanceViewer(), response={404: MessageOut})
def get_in_photo(request, staff_id: int, day: datetime.date, photo: str):
    """The check-in picture named `photo`, as the day's list gives it."""
    if not visible_staff(request.auth).filter(pk=staff_id).exists():
        return 404, error(NO_PHOTO)
    return _photo(staff_id, day, "in_photo", photo)


@router.get("/{int:staff_id}/{day}/out-photo", auth=AttendanceViewer(), response={404: MessageOut})
def get_out_photo(request, staff_id: int, day: datetime.date, photo: str):
    """The check-out picture named `photo`, as the day's list gives it."""
    if not visible_staff(request.auth).filter(pk=staff_id).exists():
        return 404, error(NO_PHOTO)
    return _photo(staff_id, day, "out_photo", photo)


@router.put(
    "/{int:staff_id}/{day}", auth=Allow("attendance.edit"),
    response={200: AttendanceResponse, 400: AttendanceResponse, 404: AttendanceResponse},
)
def set_day(request, staff_id: int, day: datetime.date, payload: DayIn):
    """Mark a day, or correct its times."""
    if not StaffMember.objects.filter(pk=staff_id).exists():
        return 404, error(NO_STAFF)
    _may_change(request, staff_id)
    if day > timezone.localdate():
        return 400, error("This day has not come yet.")

    def at(time):
        return timezone.make_aware(datetime.datetime.combine(day, time)) if time else None

    record = Attendance.objects.filter(staff=staff_id, date=day).first()
    if record is None:
        record = Attendance(staff_id=staff_id, date=day, mode=Attendance.Mode.MANUAL)
    record.status = payload.status
    record.check_in, record.check_out = at(payload.check_in), at(payload.check_out)
    record.edited_by = request.auth

    # a check taken away takes its picture and place with it
    pictures = []
    if record.check_in is None:
        pictures.append(record.in_photo)
        record.in_photo, record.branch = "", None
        record.in_address, record.in_latitude, record.in_longitude = "", None, None
    if record.check_out is None:
        pictures.append(record.out_photo)
        record.out_photo = ""
        record.out_address, record.out_latitude, record.out_longitude = "", None, None
    record.save()
    for picture in pictures:
        delete_file(picture)
    return 200, success("Attendance saved.", record)


@router.delete("/{int:staff_id}/{day}", auth=Allow("attendance.edit"), response={200: MessageOut})
def clear_day(request, staff_id: int, day: datetime.date):
    """Take the record away, as if the day had never been marked."""
    _may_change(request, staff_id)
    for record in Attendance.objects.filter(staff=staff_id, date=day):
        record.delete()
    return 200, success("Day cleared.")


# The OTP that lets someone check in or out from outside their branches

@router.get("/otp/{int:staff_id}", auth=Allow("attendance.otp"), response={200: OtpResponse})
def get_otp(request, staff_id: int):
    """Their OTP that still works, if there is one, so it can be shown again."""
    _may_change(request, staff_id)
    now = timezone.now()
    otp = live_otp(staff_id, now)
    if otp is None:
        return 200, success("No OTP is waiting.")
    return 200, success("OTP fetched.", _otp_out(otp, now))


@router.post("/otp/{int:staff_id}", auth=Allow("attendance.otp"), response={201: OtpResponse, 404: OtpResponse})
def create_otp(request, staff_id: int):
    """A new OTP for them, good for one check in or out within five minutes. It ends the one before."""
    staff = StaffMember.objects.filter(pk=staff_id, is_active=True).first()
    if staff is None:
        return 404, error(NO_STAFF)
    _may_change(request, staff_id)
    now = timezone.now()
    return 201, success("OTP generated.", _otp_out(new_otp(staff, request.auth, now), now))
