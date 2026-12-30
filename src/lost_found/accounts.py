import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.core import signing
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import Http404
from django.middleware.csrf import rotate_token
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.http import url_has_allowed_host_and_scheme

from config.public import client_ip

from .access import access, page
from .delivery import send_link, send_otp, send_reset_link
from .forms import (ForgotForm, LoginForm, RegisterForm, ResetForm, StaffForm, PermissionsForm, SetupForm,
                    UNFINISHED)
from .models import Account, Staff


def destination(request):
    path = request.GET.get("next", "")
    return path if path.startswith("/") and len(path) <= 2000 and url_has_allowed_host_and_scheme(path, set()) else ""


def next_url(request, name):
    target = destination(request)
    return reverse(name) + ("?" + urlencode({"next": target}) if target else "")


VALID = 300  # NFR-1.8: the link and the OTP last 5 minutes.
LINK_SALT = "verify-email"
RESET_SALT = "reset-password"


def can_verify():
    """Each channel is either really sent or, in local development, shown on the page."""
    return settings.LOCAL_VERIFICATION or (settings.EMAIL_LIVE and settings.SMS_LIVE)


def otp_hash(otp):
    return salted_hmac("verify-otp", otp, algorithm="sha256").hexdigest()


def allowed(key, limit, seconds):
    cache.add(key, 0, seconds)
    try:
        return cache.incr(key) <= limit
    except ValueError:  # Expired between the two calls.
        return True


def limit_key(name, address):
    """Count by where a message goes: signing up again makes a new account number."""
    return f"{name}:{salted_hmac('limit', address.lower(), algorithm='sha256').hexdigest()}"


def challenge(request, user, wait=True):
    """Start a new link and OTP, and send what is not verified yet. False if any sending failed."""
    by_email = settings.EMAIL_LIVE and not user.email_verified
    by_sms = settings.SMS_LIVE and not user.phone_verified
    # Messages cost money and reach other people, so limit them per recipient and per visitor.
    problem = ""
    recipients = [user.email] * by_email + [user.phone_number] * by_sms
    if recipients:
        rested = all([allowed(limit_key("send-wait", to), 1, 60) for to in recipients])
        if wait and not rested:
            problem = "กรุณารออย่างน้อย 1 นาทีก่อนขอรหัสใหม่"
        elif not (all([allowed(limit_key("send-to", to), 5, 3600) for to in recipients])
                  and allowed(f"send-ip:{client_ip(request)}", 30, 3600)):
            problem = "ขอรหัสครบจำนวนแล้ว กรุณาลองใหม่ในอีก 1 ชั่วโมง"
    if problem:
        messages.error(request, problem)
        if request.session.get("verification", {}).get("uid") != user.pk:
            request.session["verification"] = {"uid": user.pk, "expires": 0}
        return False
    token = signing.dumps([user.pk, user.email, secrets.token_urlsafe(8)], salt=LINK_SALT)
    otp = f"{secrets.randbelow(1000000):06d}"
    # Keep the plain link and OTP only for a channel that is simulated on the page.
    request.session["verification"] = {
        "uid": user.pk, "id": secrets.token_urlsafe(16), "expires": time.time() + VALID,
        "otp_hash": otp_hash(otp), "otp": "" if settings.SMS_LIVE else otp,
        "link": "" if settings.EMAIL_LIVE else token,
    }
    sent = True
    if by_sms and not send_otp(user.phone_number, otp):
        messages.error(request, "ส่ง SMS ไม่สำเร็จ กรุณารอ 1 นาทีแล้วขอรหัสใหม่")
        sent = False
    if by_email:  # Last, so the account is saved by the time the link can be opened.
        path = reverse("verify_email", args=[token])
        target = destination(request)
        if not send_link(user.email, request.build_absolute_uri(
                path + ("?" + urlencode({"next": target}) if target else ""))):
            messages.error(request, "ส่งอีเมลไม่สำเร็จ กรุณารอ 1 นาทีแล้วขอรหัสใหม่")
            sent = False
    return sent


def finish(request):
    request.session.pop("verification", None)
    messages.success(request, "ยืนยันบัญชีครบแล้ว กรุณาเข้าสู่ระบบ")
    return redirect(next_url(request, "login"))


@access()
def register(request, edit=False):
    """Sign up, or go back from the verification page to correct a sign-up that is not verified yet."""
    if request.member or request.staff:
        return redirect("profile")
    old = None
    if edit:
        uid = request.session.get("verification", {}).get("uid")
        old = Account.objects.filter(UNFINISHED, pk=uid).first()
        if not old:
            return redirect(next_url(request, "register"))
    # The password is typed again: whoever owns the mistyped email could have reset the old one.
    form = RegisterForm(request.POST or None, initial=old and {
        name: getattr(old, name) for name in ("first_name", "last_name", "email", "phone_number")})
    if request.method == "POST" and form.is_valid():
        if not can_verify():
            form.add_error(None, "ยังไม่ได้ตั้งค่าบริการยืนยันอีเมลและโทรศัพท์")
        else:
            user = form.create(corrects=old.pk if old else None)
            request.session.cycle_key()
            challenge(request, user, wait=not old)
            return redirect(next_url(request, "verify"))
    return page(request, "auth", "แก้ข้อมูลการสมัคร" if edit else "สมัครสมาชิก", "register", form=form,
                mode="edit" if edit else "register", next_url=next_url(request, "verify" if edit else "login"))


@access()
def verify(request):
    state = request.session.get("verification")
    if not state or not can_verify():
        return redirect("login")
    accounts = Account.objects.all()
    if request.method == "POST":
        accounts = accounts.select_for_update()
    user = accounts.filter(pk=state["uid"]).first()
    if not user:  # Corrected or signed up again in another browser.
        del request.session["verification"]
        messages.error(request, "ข้อมูลการสมัครนี้ถูกแก้ไขหรือสมัครใหม่แล้ว กรุณาเข้าสู่ระบบ")
        return redirect("login")
    # Counted outside the session: a session read before the row lock can be out of date.
    tries = "otp-tries:" + state.get("id", "")
    expired = "otp_hash" not in state or state["expires"] <= time.time() or cache.get(tries, 0) >= 5
    if request.method == "POST":
        if "resend" in request.POST:
            if challenge(request, user):
                messages.success(request, "สร้างลิงก์และรหัสชุดใหม่แล้ว")
        elif expired:
            messages.error(request, "รหัสหมดอายุ กรุณาขอรหัสใหม่")
        elif "email" in request.POST:
            # Only the simulated link is posted here; an emailed one opens verify_email.
            if state["link"] and state["link"] == request.POST["email"]:
                user.email_verified = True
                user.save(update_fields=["email_verified"])
        elif user.phone_verified:
            # NFR-1.8: an OTP succeeds only once.
            messages.info(request, "ยืนยันเบอร์โทรศัพท์แล้ว รหัส OTP ใช้ซ้ำไม่ได้")
        elif re.fullmatch("[0-9]{6}", request.POST.get("otp", "")) and constant_time_compare(
                otp_hash(request.POST["otp"]), state["otp_hash"]):
            user.phone_verified = True
            user.save(update_fields=["phone_verified"])
        else:
            allowed(tries, 5, VALID)
            messages.error(request, "รหัส OTP ไม่ถูกต้อง")
    if user.email_verified and user.phone_verified:
        return finish(request)
    if request.method == "POST":
        return redirect(next_url(request, "verify"))
    return page(request, "verify", "ยืนยันตัวตน", account=user, expired=expired,
                email_live=settings.EMAIL_LIVE, sms_live=settings.SMS_LIVE,
                link=state.get("link", ""), otp=state.get("otp", ""), edit_url=next_url(request, "register_edit"))


@access()
def verify_email(request, token):
    """The emailed link. It may open in another browser, so it does not need the session."""
    try:
        uid, email, _ = signing.loads(token, salt=LINK_SALT, max_age=VALID)
    except signing.BadSignature:
        return page(request, "verify_email", "ยืนยันอีเมล", bad=True)
    accounts = Account.objects.filter(pk=uid, email=email)
    if request.method == "POST":
        accounts = accounts.select_for_update()
    user = accounts.first()
    if not user:  # The sign-up was corrected after this link was sent.
        return page(request, "verify_email", "ยืนยันอีเมล", bad=True)
    if request.method == "GET":
        # Mail scanners open links by themselves, so only the button verifies.
        return page(request, "verify_email", "ยืนยันอีเมล", account=user)
    user.email_verified = True
    user.save(update_fields=["email_verified"])
    here = request.session.get("verification", {}).get("uid") == user.pk
    if user.phone_verified:
        return finish(request)
    if here:
        messages.success(request, "ยืนยันอีเมลแล้ว")
        return redirect(next_url(request, "verify"))
    return page(request, "verify_email", "ยืนยันอีเมล", done=True)


def fail_key(request, employee, account):
    return f"fail:{employee}:{client_ip(request)}:{account.pk if account else 0}"


@access()
def login(request, employee=False):
    if request.member or request.staff:
        return redirect("profile")
    form = LoginForm(request.POST or None)
    model = Staff if employee else Account
    if request.method == "POST" and form.is_valid():
        name = form.cleaned_data["identifier"]
        account = model.objects.filter(Q(email=name) | Q(phone_number=name)).first()
        key = fail_key(request, employee, account)
        if cache.get(key, 0) >= 8:
            form.add_error(None, "กรุณารอ 5 นาทีแล้วลองอีกครั้ง")
        elif not account or not account.check_password(form.cleaned_data["password"]):
            cache.set(key, cache.get(key, 0) + 1, 300)
            form.add_error(None, "อีเมล เบอร์โทรศัพท์ หรือรหัสผ่านไม่ถูกต้อง")
        elif employee and not account.is_active:
            form.add_error(None, "บัญชีเจ้าหน้าที่นี้ถูกระงับ")
        elif not employee and not (account.email_verified and account.phone_verified):
            if can_verify():
                challenge(request, account)
                return redirect(next_url(request, "verify"))
            form.add_error(None, "ยังไม่ได้ยืนยันอีเมลและโทรศัพท์")
        else:
            cache.delete(key)
            request.session.flush()
            rotate_token(request)
            request.session["staff" if employee else "user"] = account.pk
            request.session["auth"] = account.password_mark("session")
            if employee:
                target = destination(request)
                if target.startswith("/staff/") and account.permission_level <= 2:
                    return redirect(target)
                return redirect("own" if account.permission_level == 3 else "reviews")
            return redirect(destination(request) or "home")
    return page(request, "auth", "เข้าสู่ระบบเจ้าหน้าที่" if employee else "เข้าสู่ระบบ",
                form=form, mode="staff" if employee else "login",
                first=employee and not Staff.objects.exists(), next_url=next_url(request, "register"))


@access()
def forgot_password(request):
    """Email a link for setting a new password. The answer never tells whether the account exists."""
    if request.member or request.staff:
        return redirect("profile")
    form = ForgotForm(request.POST or None)
    link = ""
    if request.method == "POST" and form.is_valid():
        if not (settings.EMAIL_LIVE or settings.LOCAL_VERIFICATION):
            form.add_error(None, "ยังไม่ได้ตั้งค่าบริการส่งอีเมล")
        elif not allowed(f"reset-ip:{client_ip(request)}", 30, 3600):
            form.add_error(None, "ขอลิงก์ครบจำนวนแล้ว กรุณาลองใหม่ในอีก 1 ชั่วโมง")
        else:
            user = Account.objects.filter(email=form.cleaned_data["email"]).first()
            # Being over an account's limit stays silent: saying so would reveal the account.
            if user and allowed(limit_key("reset-wait", user.email), 1, 60) and allowed(
                    limit_key("reset-to", user.email), 5, 3600):
                token = signing.dumps([user.pk, user.password_mark(RESET_SALT)], salt=RESET_SALT)
                path = reverse("reset_password", args=[token])
                if settings.EMAIL_LIVE:
                    # To the stored address, never the typed one: MySQL also matches look-alike letters.
                    send_reset_link(user.email, request.build_absolute_uri(path))
                else:
                    link = path
            return page(request, "forgot", "ลืมรหัสผ่าน", sent=True, link=link, email_live=settings.EMAIL_LIVE)
    return page(request, "forgot", "ลืมรหัสผ่าน", form=form)


@access()
def reset_password(request, token):
    accounts = Account.objects.all()
    if request.method == "POST":
        accounts = accounts.select_for_update()
    try:
        uid, mark = signing.loads(token, salt=RESET_SALT, max_age=VALID)
        user = accounts.filter(pk=uid).first()
    except signing.BadSignature:
        user = None
    # The mark no longer matches once the password has changed, so a link works only once.
    if not user or not constant_time_compare(mark, user.password_mark(RESET_SALT)):
        return page(request, "reset", "ตั้งรหัสผ่านใหม่", bad=True)
    form = ResetForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user.set_password(form.cleaned_data["password"])
        user.save(update_fields=["password_hash"])
        cache.delete(fail_key(request, False, user))
        if request.member == user:
            request.session.flush()
        messages.success(request, "ตั้งรหัสผ่านใหม่แล้ว กรุณาเข้าสู่ระบบ")
        return redirect("login")
    return page(request, "reset", "ตั้งรหัสผ่านใหม่", form=form)


# Not only for the signed in: a session may have ended while the page was open.
@access(methods=("POST",))
def logout(request, employee=False):
    request.session.flush()
    messages.success(request, "ออกจากระบบแล้ว")
    return redirect("staff_login" if employee else "home")  # UC1.6


@access("signed", methods=("GET",))
def profile(request):
    return page(request, "profile", "บัญชีเจ้าหน้าที่" if request.staff else "บัญชีของฉัน", "profile")


@access("staff", 1, methods=("GET",))
def staff_list(request):
    return page(request, "staff", "จัดการบัญชีเจ้าหน้าที่", "team",
                employees=Staff.objects.order_by("pk"))


@access()
def staff_new(request, setup=False):
    if setup:
        if Staff.objects.exists() or not settings.LOCAL_VERIFICATION:
            raise Http404
    elif not request.staff or request.staff.permission_level != 1:
        raise PermissionDenied
    form = (SetupForm if setup else StaffForm)(request.POST or None)
    if request.method == "POST" and form.is_valid():
        key_file = Path(settings.MEDIA_ROOT) / ".first-staff-key"
        if setup and (not key_file.is_file() or not secrets.compare_digest(
            form.cleaned_data["key"].encode(), key_file.read_bytes().strip()
        )):
            form.add_error("key", "รหัสตั้งค่าไม่ถูกต้อง")
        else:
            if setup and Staff.objects.select_for_update().exists():
                raise Http404
            form.create(return_point=form.cleaned_data["return_point"],
                        permission_level=1 if setup else form.cleaned_data["permission_level"])
            messages.success(request, "สร้างบัญชีเจ้าหน้าที่แล้ว")
            return redirect("staff_login" if setup else "team")
    return page(request, "staff", "สร้างเจ้าหน้าที่ระดับ 1 คนแรก" if setup else "เพิ่มบัญชีเจ้าหน้าที่",
                "team", form=form, setup=setup)


@access("staff", 1)
def staff_edit(request, pk):
    employees = Staff.objects.order_by("pk")
    if request.method == "POST":
        list(employees.select_for_update().values_list("pk", flat=True))
        # Another admin may have changed this one's rights while the rows were locked (BR-1.13).
        if not employees.filter(pk=request.staff.pk, permission_level=1, is_active=True).exists():
            raise PermissionDenied
    target = get_object_or_404(employees, pk=pk)
    form = PermissionsForm(request.POST or None, instance=target)
    if request.method == "POST" and form.is_valid():
        if target.pk == request.staff.pk and (
            target.permission_level != 1 or not target.is_active
        ):
            form.add_error(None, "ไม่สามารถระงับหรือลดสิทธิ์บัญชีที่กำลังใช้งานได้")
        else:
            form.save()
            messages.success(request, "บันทึกสิทธิ์และสถานะบัญชีแล้ว")
            return redirect("team")
    return page(request, "staff", "เปลี่ยนสิทธิ์และสถานะบัญชี", "team",
                form=form, target=target)
