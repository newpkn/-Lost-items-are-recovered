import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import Http404
from django.middleware.csrf import rotate_token
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from .access import access, page
from .forms import LoginForm, RegisterForm, StaffForm, PermissionsForm, SetupForm
from .models import Account, Staff


def destination(request):
    path = request.GET.get("next", "")
    return path if path.startswith("/") and url_has_allowed_host_and_scheme(path, set()) else ""


def next_url(request, name):
    target = destination(request)
    return reverse(name) + ("?" + urlencode({"next": target}) if target else "")


def challenge(request, user):
    # In local development only the registering browser can see the simulated inbox.
    request.session["verification"] = {
        "uid": user.pk, "link": secrets.token_urlsafe(24), "otp": f"{secrets.randbelow(1000000):06d}",
        "expires": time.time() + 300, "tries": 0,
    }


@access()
def register(request):
    if request.member or request.staff:
        return redirect("profile")
    form = RegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if not settings.LOCAL_VERIFICATION:
            form.add_error(None, "ยังไม่ได้ตั้งค่าบริการยืนยันอีเมลและโทรศัพท์")
        else:
            user = form.create()
            request.session.cycle_key()
            challenge(request, user)
            return redirect(next_url(request, "verify"))
    return page(request, "auth", "สมัครสมาชิก", "register", form=form, mode="register",
                next_url=next_url(request, "login"))


@access()
def verify(request):
    state = request.session.get("verification")
    if not state or not settings.LOCAL_VERIFICATION:
        return redirect("login")
    accounts = Account.objects.all()
    if request.method == "POST":
        accounts = accounts.select_for_update()
    user = get_object_or_404(accounts, pk=state["uid"])
    expired = state["expires"] <= time.time() or state["tries"] >= 5
    if request.method == "POST":
        if "resend" in request.POST:
            challenge(request, user)
            messages.success(request, "สร้างลิงก์และรหัสทดสอบชุดใหม่แล้ว")
        elif expired:
            messages.error(request, "รหัสหมดอายุ กรุณาขอรหัสใหม่")
        elif "email" in request.POST:
            if secrets.compare_digest(state["link"].encode(), request.POST["email"].encode()):
                user.email_verified = True
                user.save(update_fields=["email_verified"])
        elif user.phone_verified:
            # NFR-1.8: an OTP succeeds only once.
            messages.info(request, "ยืนยันเบอร์โทรศัพท์แล้ว รหัส OTP ใช้ซ้ำไม่ได้")
        elif secrets.compare_digest(state["otp"].encode(), request.POST.get("otp", "").encode()):
            user.phone_verified = True
            user.save(update_fields=["phone_verified"])
        else:
            state["tries"] += 1
            request.session["verification"] = state
            messages.error(request, "รหัส OTP ไม่ถูกต้อง")
        if user.email_verified and user.phone_verified:
            request.session.pop("verification", None)
            messages.success(request, "ยืนยันบัญชีครบแล้ว กรุณาเข้าสู่ระบบ")
            return redirect(next_url(request, "login"))
        return redirect(next_url(request, "verify"))
    return page(request, "verify", "ยืนยันตัวตน", account=user, state=state, expired=expired)


@access()
def login(request, employee=False):
    if request.member or request.staff:
        return redirect("profile")
    form = LoginForm(request.POST or None)
    model = Staff if employee else Account
    if request.method == "POST" and form.is_valid():
        name = form.cleaned_data["identifier"]
        account = model.objects.filter(Q(email=name) | Q(phone_number=name)).first()
        key = f"fail:{employee}:{request.META.get('REMOTE_ADDR')}:{account.pk if account else 0}"
        if cache.get(key, 0) >= 8:
            form.add_error(None, "กรุณารอ 5 นาทีแล้วลองอีกครั้ง")
        elif not account or not account.check_password(form.cleaned_data["password"]):
            cache.set(key, cache.get(key, 0) + 1, 300)
            form.add_error(None, "อีเมล เบอร์โทรศัพท์ หรือรหัสผ่านไม่ถูกต้อง")
        elif employee and not account.is_active:
            form.add_error(None, "บัญชีเจ้าหน้าที่นี้ถูกระงับ")
        elif not employee and not (account.email_verified and account.phone_verified):
            if settings.LOCAL_VERIFICATION:
                challenge(request, account)
                return redirect(next_url(request, "verify"))
            form.add_error(None, "ยังไม่ได้ยืนยันอีเมลและโทรศัพท์")
        else:
            cache.delete(key)
            request.session.flush()
            rotate_token(request)
            request.session["staff" if employee else "user"] = account.pk
            if employee:
                target = destination(request)
                if target.startswith("/staff/") and account.permission_level <= 2:
                    return redirect(target)
                return redirect("own" if account.permission_level == 3 else "reviews")
            return redirect(destination(request) or "home")
    return page(request, "auth", "เข้าสู่ระบบเจ้าหน้าที่" if employee else "เข้าสู่ระบบ",
                form=form, mode="staff" if employee else "login",
                first=employee and not Staff.objects.exists(), next_url=next_url(request, "register"))


@access("signed", methods=("POST",))
def logout(request):
    request.session.flush()
    messages.success(request, "ออกจากระบบแล้ว")
    return redirect("home")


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
