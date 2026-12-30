from datetime import datetime, timedelta
from functools import wraps
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.sessions.middleware import SessionMiddleware
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.cache import patch_cache_control
from django.views.decorators.http import require_http_methods
from .models import Account, ChatMessage, Staff, Claim, FoundReport, Post, PostStatus, PostType, ReportStatus


class TwoSignIns(SessionMiddleware):
    """Lets one browser be signed in as a member and as staff at the same time.

    Staff pages live under /admin and /staff/ and keep their own session and CSRF cookies there,
    so signing in, signing out or running out of time on one side leaves the other alone.
    """
    names = (settings.SESSION_COOKIE_NAME, settings.CSRF_COOKIE_NAME)

    def process_request(self, request):
        request.staff_side = request.path_info == "/admin" or request.path_info.startswith(("/admin/", "/staff/"))
        if request.staff_side:
            request.urlconf = "lost_found.staff_urls"
            for name in self.names:
                request.COOKIES.pop(name, None)
                if "staff_" + name in request.COOKIES:
                    request.COOKIES[name] = request.COOKIES["staff_" + name]
        return super().process_request(request)

    def process_response(self, request, response):
        response = super().process_response(request, response)
        for name in self.names if request.staff_side else ():
            if name in response.cookies:
                cookie = response.cookies.pop(name)
                response.cookies["staff_" + name] = cookie.value
                response.cookies["staff_" + name].update(cookie)
        return response


def identity(request):
    if not hasattr(request, "member"):
        uid = None if request.staff_side else request.session.get("user")
        sid = request.session.get("staff") if request.staff_side else None
        request.member = Account.objects.filter(
            pk=uid, email_verified=True, phone_verified=True
        ).first() if uid else None
        request.staff = Staff.objects.filter(pk=sid, is_active=True).first() if sid else None
        person = request.member or request.staff
        # Sign-in stores the mark, so a new password signs every other device out.
        changed = person and request.session.get("auth", "") not in ("", person.password_mark("session"))
        if (uid and not request.member) or (sid and not request.staff) or changed:
            request.member = request.staff = None
            request.session.flush()
    return request.member, request.staff


def lock_submitter(request):
    """Make one person's submissions wait for each other (NFR-4.2).

    Call inside the POST transaction, before looking for an identical earlier row.
    """
    person = request.staff or request.member
    type(person).objects.select_for_update().get(pk=person.pk)


def has_updates(request, member):
    # The database tables already store the events themselves. Keep only per-session
    # "last seen" markers, and use EXISTS instead of loading private content.
    if not member:
        return False
    last_seen = request.session.get("alerts_seen")
    reports = FoundReport.objects.filter(
        lost_post__in=Post.objects.published().filter(author_user=member),
        report_status=ReportStatus.RECEIVED,
    ).exclude(pk__in=request.session.get("seen_reports", []))
    decisions = Claim.objects.filter(claimant=member, decided_at__isnull=False)
    lost = Post.objects.published().filter(author_user=member, post_type=PostType.LOST)
    found = Post.objects.published().filter(post_type=PostType.FOUND).filter(
        Q(category_text=OuterRef("category_text")) | Q(color_text=OuterRef("color_text"))
        | Q(place_text=OuterRef("place_text")) | Q(event_date=OuterRef("event_date"))
        | Q(event_date=OuterRef("event_date") + timedelta(days=1))
    )
    # Review results of the member's own posts (FR-2.15).
    results = Post.objects.filter(
        author_user=member, reviewed_at__isnull=False,
        post_status__in=[PostStatus.PUBLISHED, PostStatus.REVISE],
    )
    if last_seen:
        cutoff = datetime.fromisoformat(last_seen)
        decisions = decisions.filter(decided_at__gt=cutoff)
        results = results.filter(reviewed_at__gt=cutoff)
        lost = lost.filter(Q(reviewed_at__gt=cutoff) | Exists(found.filter(reviewed_at__gt=cutoff)))
    # Unread chat replies stay on the bell until the conversation is opened.
    replies = ChatMessage.objects.filter(user=member, staff__isnull=False, read_at__isnull=True)
    return replies.exists() or reports.exists() or decisions.exists() or results.exists() or lost.filter(Exists(found)).exists()


def chat_waiting(staff):
    return bool(staff) and staff.permission_level <= 2 and ChatMessage.objects.filter(
        staff__isnull=True, read_at__isnull=True
    ).exists()


def navigation(request):
    member, staff = identity(request)
    return {"member": member, "staff": staff, "person": member or staff,
            "has_updates": lambda: has_updates(request, member),
            "chat_waiting": lambda: chat_waiting(staff),
            "level": staff.permission_level if staff else 0}


def page(request, template, title, section="", **context):
    return render(request, template + ".html", dict(title=title, section=section, **context))


def access(role="any", level=3, methods=("GET", "POST")):
    def decorate(view):
        @wraps(view)
        @require_http_methods(methods)
        def wrapped(request, *args, **kwargs):
            member, staff = identity(request)
            if role != "any" and not (staff or member):
                target = "staff_login" if request.staff_side else "login"
                return redirect(reverse(target) + "?" + urlencode({"next": request.get_full_path()}))
            if role == "user" and not member:
                raise PermissionDenied
            if role == "staff" and (not staff or staff.permission_level > level):
                raise PermissionDenied
            try:
                if request.method == "POST":
                    with transaction.atomic():
                        response = view(request, *args, **kwargs)
                else:
                    response = view(request, *args, **kwargs)
            except (ValidationError, DatabaseError) as error:
                if request.method != "POST":
                    raise
                if isinstance(error, ValidationError):
                    message = " ".join(error.messages)
                elif isinstance(error, IntegrityError):
                    message = "มีข้อมูลซ้ำหรือรายการนี้ดำเนินการไปแล้ว โปรดตรวจสอบอีกครั้ง"
                elif error.args[0] in (3819, 1205, 1213):
                    message = "ไม่สามารถบันทึกได้ โปรดตรวจสอบข้อมูลและสถานะอีกครั้ง"
                else:
                    raise
                messages.error(request, message)
                response = redirect(request.path)
            patch_cache_control(response, private=True, no_store=True)
            return response
        return wrapped
    return decorate
