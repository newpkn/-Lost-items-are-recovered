import io
import warnings
from datetime import datetime
from uuid import uuid4

from django import forms
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db.models import Q
from django.utils import timezone
from PIL import Image, ImageOps, UnidentifiedImageError

from .choices import CATEGORIES, COLORS, OTHER, PLACES, canonical
from .models import Account, Staff, Post, PostType, FoundReport
from .templatetags.ui import thai


def required_text(label, length=120):
    return forms.CharField(label=label, max_length=length)


def listed(label, options, help_text=""):
    return forms.ChoiceField(label=label, help_text=help_text, choices=[
        ("", "เลือก"), *((name, name) for name in options), (OTHER, "อื่นๆ (พิมพ์เอง)")
    ])


def typed(label, length):
    return forms.CharField(label=label, max_length=length, required=False)


def note(label, required=False):
    return forms.CharField(label=label, required=required, max_length=3000,
                           widget=forms.Textarea(attrs={"rows": 3}))


def date_time(label):
    return forms.DateTimeField(label=label, widget=forms.DateTimeInput(
        format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}
    ))


def photo(label):
    return forms.FileField(label=label, required=False, widget=forms.FileInput(
        attrs={"accept": "image/jpeg,image/png", "class": "upload"}
    ), help_text="JPG หรือ PNG ขนาดไม่เกิน 5 MB")


def clean_photo(upload):
    if not upload:
        return None
    if upload.size > 5 * 1024 * 1024:
        raise ValidationError("รูปภาพต้องมีขนาดไม่เกิน 5 MB")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(upload, formats=["JPEG", "PNG"]) as image:
                if image.width * image.height > 24_000_000:
                    raise ValidationError("ความละเอียดของภาพสูงเกิน 24 ล้านพิกเซล")
                image.thumbnail((1800, 1800))
                pixels = ImageOps.exif_transpose(image).convert("RGB")
                result = io.BytesIO()
                pixels.save(result, "JPEG", quality=88)
                return ContentFile(result.getvalue())
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError,
            Image.DecompressionBombWarning) as exc:  # Pillow reports some damaged PNGs as SyntaxError.
        raise ValidationError("อ่านภาพไม่ได้ กรุณาใช้ไฟล์ JPG หรือ PNG ที่สมบูรณ์") from exc


def check_year(value):
    """Catch a mistyped year. Year 1 cannot even be converted to UTC for saving."""
    if value.year < 2000:
        raise ValidationError("ตรวจสอบปีอีกครั้ง")
    return value


def store_photo(file, directory):
    return default_storage.save(f"{directory}/{uuid4().hex}.jpg", file)


class LoginForm(forms.Form):
    identifier = forms.CharField(label="อีเมลหรือเบอร์โทรศัพท์", max_length=254,
                                 widget=forms.TextInput(attrs={"autocomplete": "username"}))
    password = forms.CharField(label="รหัสผ่าน", strip=False, max_length=128,
                               widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))


# Nobody can sign in to such an account, so it has no data and holds no address (BR-1.4).
UNFINISHED = Q(email_verified=False) | Q(phone_verified=False)


class RegisterForm(forms.Form):
    model = Account
    first_name = required_text("ชื่อ", 100)
    last_name = required_text("นามสกุล", 100)
    email = forms.EmailField(label="อีเมล", max_length=254)
    phone_number = forms.RegexField(label="เบอร์โทรศัพท์", regex=r"^0[0-9]{9}$",
                                   error_messages={"invalid": "กรอกเบอร์โทรศัพท์ 10 หลักขึ้นต้นด้วย 0"},
                                   widget=forms.TextInput(attrs={"type": "tel", "maxlength": "10"}))
    password = forms.CharField(label="รหัสผ่าน", strip=False, min_length=8, max_length=128,
                               help_text="อย่างน้อย 8 ตัวอักษร", widget=forms.PasswordInput)
    confirm = forms.CharField(label="ยืนยันรหัสผ่าน", strip=False, widget=forms.PasswordInput)

    def clean(self):
        data = super().clean()
        if data.get("password") != data.get("confirm"):
            self.add_error("confirm", "รหัสผ่านทั้งสองช่องไม่ตรงกัน")
        taken = self.model.objects
        if self.model is Account:
            taken = taken.exclude(UNFINISHED)
        for field in ("email", "phone_number"):
            if data.get(field) and taken.filter(**{field: data[field]}).exists():
                self.add_error(field, "ข้อมูลนี้มีบัญชีอยู่แล้ว")
        return data

    def create(self, corrects=None, **extra):
        obj = self.model(**{k: self.cleaned_data[k] for k in (
            "first_name", "last_name", "email", "phone_number"
        )}, **extra)
        obj.set_password(self.cleaned_data["password"])
        if self.model is Account:
            self.replace_unfinished(obj, corrects)
        obj.save()
        return obj

    @staticmethod
    def replace_unfinished(obj, corrects):
        """Remove the sign-up being corrected and any other unfinished one with these addresses.

        The new row gets a new number, so every link and OTP sent for an old row stops working.
        """
        old = list(Account.objects.select_for_update().filter(
            UNFINISHED, Q(pk=corrects) | Q(email=obj.email) | Q(phone_number=obj.phone_number)))
        for row in old:
            if row.pk == corrects:
                # Compared in Python: MySQL also matches look-alike letters.
                obj.email_verified = row.email_verified and row.email == obj.email
                obj.phone_verified = row.phone_verified and row.phone_number == obj.phone_number
        Account.objects.filter(pk__in=[row.pk for row in old]).delete()


class ForgotForm(forms.Form):
    email = forms.EmailField(label="อีเมลที่ใช้สมัคร", max_length=254,
                             widget=forms.EmailInput(attrs={"autocomplete": "email"}))


class ResetForm(RegisterForm):
    """The same password rules as signing up (BR-1.5)."""
    first_name = last_name = email = phone_number = None


class StaffForm(RegisterForm):
    model = Staff
    return_point = required_text("จุดรับคืน")
    permission_level = forms.TypedChoiceField(
        label="ระดับสิทธิ์", choices=Staff.Level.choices, coerce=int, initial=3
    )


class SetupForm(StaffForm):
    permission_level = None
    key = forms.CharField(label="รหัสตั้งค่าครั้งแรก", max_length=100, widget=forms.PasswordInput)


class PermissionsForm(forms.ModelForm):
    class Meta:
        model = Staff
        fields = ["return_point", "permission_level", "is_active"]
        labels = {"return_point": "จุดรับคืน", "permission_level": "ระดับสิทธิ์",
                  "is_active": "เปิดใช้งานบัญชี"}


class PostForm(forms.ModelForm):
    category_text = listed("หมวดหมู่", CATEGORIES)
    category_other = typed("ระบุหมวดหมู่", 80)
    color_text = listed("สี", COLORS)
    color_other = typed("ระบุสี", 60)
    place_text = listed("สถานที่ที่คาดว่าทำหาย", PLACES, "ระบุจุดที่ละเอียดกว่านี้ในรายละเอียดสาธารณะ")
    place_other = typed("ระบุสถานที่", 200)
    picture = photo("รูปภาพสิ่งของ")
    public_detail = note("รายละเอียดสาธารณะ", True)
    private_detail = note("จุดสังเกตที่ไม่เปิดเผย")

    class Meta:
        model = Post
        fields = ["item_name", "category_text", "color_text", "event_date", "event_time",
                  "place_text", "public_detail", "picture", "private_detail"]
        labels = dict(item_name="ชื่อสิ่งของ", event_date="วันที่หาย", event_time="เวลาโดยประมาณ")
        widgets = {
            "event_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "event_time": forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
        }

    # Model field, the box for typing another value, the list, and a prefix to drop.
    LISTS = [("category_text", "category_other", CATEGORIES, ""), ("color_text", "color_other", COLORS, "สี"),
             ("place_text", "place_other", PLACES, "")]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, other, options, _ in self.LISTS:
            value = self.initial.get(name)
            if value and value not in options:
                self.initial[name], self.initial[other] = OTHER, value
        # BR-2.5: lost items need at least an approximate time; old rows may lack one.
        self.fields["event_time"].required = True
        if self.instance.post_type == PostType.FOUND:
            self.fields["event_date"].label = "วันที่พบ"
            self.fields["event_time"].label = "เวลาที่พบ"
            self.fields["place_text"].label = "สถานที่ที่พบ"
            self.fields["picture"].required = not self.instance.image_path
        self.fields["event_date"].widget.attrs["max"] = timezone.localdate().isoformat()

    def clean_event_date(self):
        value = self.cleaned_data["event_date"]
        if value > timezone.localdate():
            raise ValidationError("วันที่ต้องไม่เกินวันนี้")
        return check_year(value)

    def clean_picture(self):
        return clean_photo(self.cleaned_data.get("picture"))

    def clean(self):
        data = super().clean()
        for name, other, options, prefix in self.LISTS:
            if data.get(name) != OTHER or other in self.errors:
                continue
            value = canonical(data[other], options, prefix)
            if value:
                data[name] = value
            else:
                # Leave OTHER in place: an empty value would add a second error on the list.
                self.add_error(other, "กรุณาระบุ หรือเลือกจากรายการ")
        date, time = data.get("event_date"), data.get("event_time")
        if date is None or time is None:
            return data
        stamp = timezone.make_aware(datetime.combine(date, time))
        received_at = self.instance.received_at
        if stamp > timezone.now():
            self.add_error("event_time", "เวลาต้องไม่อยู่ในอนาคต")
        elif received_at and stamp > received_at:
            self.add_error("event_time", f"เวลาที่พบต้องไม่หลังเวลารับฝาก ({thai(received_at)})")
        return data


class ReportForm(forms.Form):
    found_detail = note("รายละเอียดสิ่งของที่พบ", True)
    found_place = required_text("สถานที่พบ", 200)
    found_at = date_time("วันที่และเวลาที่พบ")
    return_point = required_text("จุดที่นำของไปฝาก")
    reporter_name = forms.CharField(label="ชื่อผู้แจ้ง (ถ้าทราบ)", required=False, max_length=200)

    def clean_found_at(self):
        stamp = self.cleaned_data["found_at"]
        if stamp > timezone.now():
            raise ValidationError("เวลาที่พบต้องไม่อยู่ในอนาคต")
        return check_year(stamp)


class ReceiptForm(forms.Form):
    """Taking the physical item into custody (BR-2.16, UI-18, UI-24)."""
    return_point = required_text("จุดรับคืน")
    received_date = forms.DateField(label="วันที่รับฝาก", widget=forms.DateInput(
        format="%Y-%m-%d", attrs={"type": "date"}
    ))
    received_time = forms.TimeField(label="เวลารับฝาก", widget=forms.TimeInput(
        format="%H:%M", attrs={"type": "time"}
    ))
    confirmed = forms.BooleanField()

    def __init__(self, found_at, confirm_label, return_point, data=None):
        now = timezone.localtime()
        super().__init__(data, label_suffix="", initial={
            "return_point": return_point, "received_date": now.date(), "received_time": now.time(),
        })
        self.found_at = found_at
        self.fields["confirmed"].label = confirm_label
        self.fields["received_date"].widget.attrs["max"] = now.date().isoformat()

    def clean(self):
        data = super().clean()
        date, time = data.get("received_date"), data.get("received_time")
        if date is None or time is None:
            return data
        stamp = timezone.make_aware(datetime.combine(date, time))
        if stamp > timezone.now():
            self.add_error("received_time", "เวลารับฝากต้องไม่อยู่ในอนาคต")
        elif stamp < self.found_at:
            # The inputs stop at minutes; the same minute as the find is allowed.
            if stamp.replace(second=0, microsecond=0) == self.found_at.replace(second=0, microsecond=0):
                data["received_at"] = self.found_at
            else:
                self.add_error("received_time", f"เวลารับฝากต้องไม่ก่อนเวลาที่พบ ({thai(self.found_at)})")
        else:
            data["received_at"] = stamp
        return data


class ClaimForm(forms.Form):
    private_answer = note("รายละเอียดที่ยืนยันว่าเป็นของคุณ")
    evidence = photo("รูปภาพหลักฐาน")

    def clean_evidence(self):
        return clean_photo(self.cleaned_data.get("evidence"))

    def clean(self):
        data = super().clean()
        if not self.errors and not data.get("private_answer") and not data.get("evidence"):
            raise ValidationError("กรอกรายละเอียดหรือแนบรูปภาพอย่างน้อยหนึ่งอย่าง")
        return data


class ChatForm(forms.Form):
    body = forms.CharField(label="ข้อความ", max_length=1000, widget=forms.Textarea(attrs={"rows": 2}))


class DeliveryForm(forms.Form):
    lost_post = forms.ModelChoiceField(label="ประกาศของหายที่ยืนยันว่าตรงกัน", queryset=Post.objects.none(),
                                       empty_label="ไม่มีประกาศที่เกี่ยวข้อง", required=False)
    return_point = required_text("จุดส่งมอบ")
    handed_at = date_time("วันเวลาที่ส่งมอบ")
    identity = forms.BooleanField(label="ตรวจสอบผู้รับ เลขคำขอ และสิ่งของตรงกันแล้ว")
    delivered = forms.BooleanField(label="ผู้รับได้รับสิ่งของจริงแล้ว")

    def __init__(self, claim, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.claim = claim
        if claim.report_id:
            del self.fields["lost_post"]
        else:
            field = self.fields["lost_post"]
            field.queryset = Post.objects.published().filter(
                post_type=PostType.LOST, author_user=claim.claimant
            )
            field.label_from_instance = lambda obj: f"P{obj.pk:03} · {obj.item_name} · {obj.place_text}"
            if self.initial.get("lost_post"):
                field.help_text = ("ระบบเลือกประกาศของผู้รับที่ตรงกับของชิ้นนี้ไว้ให้ และจะปิดพร้อมกันเมื่อส่งมอบ "
                                   "ถ้าเป็นของคนละชิ้น ให้เลือก \"ไม่มีประกาศที่เกี่ยวข้อง\"")
            elif field.queryset.exists():
                field.help_text = "ผู้รับยังมีประกาศของหายเปิดอยู่ ถ้าเป็นของชิ้นนี้ให้เลือก เพื่อปิดพร้อมกัน"

    def clean_handed_at(self):
        when = self.cleaned_data["handed_at"]
        if when > timezone.now():
            raise ValidationError("ห้ามบันทึกเวลาส่งมอบล่วงหน้า")
        if when < self.claim.decided_at and when.replace(second=0, microsecond=0) == (
            self.claim.decided_at.replace(second=0, microsecond=0)
        ):
            return timezone.now()
        if when < self.claim.decided_at:
            raise ValidationError("กรุณาระบุเวลาหลังการอนุมัติคำขอ")
        return when