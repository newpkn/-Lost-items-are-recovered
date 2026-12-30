"""The SA document's test cases TC-001 to TC-126, one test per case, on its own sample data.

The number in a test's name is the case's number. A case passes when every test with its number passes.
TC-125 also needs a real browser for the "without reloading" part; here only the server side is checked.
"""
from datetime import date, datetime, time, timedelta
from importlib import import_module
from io import BytesIO
from re import search
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Thread
from time import time as clock
from unittest import mock
from urllib.parse import urlencode

from PIL import Image
from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, connection, connections, transaction
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .choices import OTHER
from .models import (
    Account, ChatMessage, Claim, ClaimStatus, FoundReport, Handover, Post, PostStatus, PostType, ReportStatus, Staff,
)

PASSWORD = "Sample-pass-1"
DAY = date(2026, 12, 8)  # 8/12/2569
DESK = "ห้องประชาสัมพันธ์"
LOST, FOUND = PostType.LOST, PostType.FOUND
UNREAD = "bell unread"


def picture_bytes():
    output = BytesIO()
    Image.new("RGB", (8, 8), "green").save(output, "PNG")
    return output.getvalue()


def picture():
    return SimpleUploadedFile("item.png", picture_bytes(), "image/png")


def enter(client, person):
    """Sign in without the form, leaving whoever is signed in on the other side."""
    side = "staff" if isinstance(person, Staff) else "user"
    name = "staff_sessionid" if side == "staff" else "sessionid"
    store = import_module(settings.SESSION_ENGINE).SessionStore(name in client.cookies and client.cookies[name].value or None)
    store[side] = person.pk
    store.save()
    client.cookies[name] = store.session_key


def signed_in_as(client):
    """The people signed in on this browser: {"user": 1, "staff": 2} when both sides are."""
    found = {}
    for side, name in (("user", "sessionid"), ("staff", "staff_sessionid")):
        key = name in client.cookies and client.cookies[name].value
        person = key and import_module(settings.SESSION_ENGINE).SessionStore(key).get(side)
        if person:
            found[side] = person
    return found


def address(person, name, *args):
    """The page's address on the person's side; the pages both sides use have two."""
    return reverse(name, args=args, urlconf="lost_found.staff_urls" if isinstance(person, Staff) else None)


class Sample:
    """The document's accounts U001-U004 and S001-S003, and builders for posts, reports and claims."""

    @classmethod
    def add_people(cls):
        def add(model, number, first, last, email, **extra):
            person = model(first_name=first, last_name=last, email=email, phone_number=f"08{number:08}", **extra)
            person.set_password(PASSWORD)
            person.save()
            return person

        verified = dict(email_verified=True, phone_verified=True)
        cls.u1 = add(Account, 1, "มีนา", "ใจดี", "meena@example.org", **verified)
        cls.u2 = add(Account, 2, "ออม", "พูนผล", "aom@example.org", **verified)
        cls.u3 = add(Account, 3, "พลอย", "สายทอง", "ploy@example.org", **verified)
        cls.u4 = add(Account, 4, "ธนา", "รักษ์ดี", "thana@example.org", email_verified=True)
        cls.s1 = add(Staff, 11, "อรยา", "ใจดี", "oraya@example.org", permission_level=1, return_point=DESK)
        cls.s2 = add(Staff, 12, "กานต์", "สุขใจ", "kan@example.org", permission_level=2, return_point=DESK)
        cls.s3 = add(Staff, 13, "นนท์", "มีสุข", "non@example.org", permission_level=3, return_point=DESK)

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        media = self.settings(MEDIA_ROOT=folder.name)
        media.enable()
        self.addCleanup(media.disable)
        cache.clear()

    person = None

    # Browsing.
    def be(self, person):
        self.client, self.person = Client(), person
        if person:
            enter(self.client, person)

    def see(self, name, *args, query=""):
        result = self.client.get(address(self.person, name, *args) + query)
        self.assertEqual(result.status_code, 200, name)
        return result

    def do(self, name, *args, query="", **data):
        """Post a form and follow it to the page the person ends up on."""
        return self.client.post(address(self.person, name, *args) + query, data, follow=True)

    def refused(self, name, *args, code=403, methods=("get", "post"), **data):
        for method in methods:
            result = getattr(self.client, method)(address(self.person, name, *args), data)
            self.assertEqual(result.status_code, code, (name, method))

    def turned_away(self, name, *args, to="staff_login", methods=("get", "post")):
        """The other side's pages do not know this person, so they ask for a sign-in there."""
        for method in methods:
            result = getattr(self.client, method)(reverse(name, args=args))
            self.assertRedirects(result, f"{reverse(to)}?{urlencode({'next': reverse(name, args=args)})}",
                                 fetch_redirect_response=False)

    def sign_in(self, identifier, password=PASSWORD, staff=False):
        self.client, self.person = Client(), None
        return self.do("staff_login" if staff else "login", identifier=identifier, password=password)

    def signed_in(self):
        return bool(signed_in_as(self.client))

    # Rows in the state a case starts from.
    def add_post(self, kind, author, item="กระติกน้ำ", category="ภาชนะใส่น้ำ", color="เขียว", place="โรงอาหาร",
                 day=DAY, status=PostStatus.PUBLISHED, received=True, note=None):
        post = Post(post_type=kind, item_name=item, category_text=category, color_text=color, place_text=place,
                    event_date=day, event_time=time(8), public_detail="มีหูหิ้ว", private_detail="ใต้ขวดมีตัวอักษร M")
        setattr(post, "author_staff" if isinstance(author, Staff) else "author_user", author)
        if kind == FOUND:
            post.image_path = default_storage.save("posts/item.jpg", ContentFile(picture_bytes()))
        post.save()
        if kind == FOUND and received:
            post.received_at, post.received_by_staff, post.return_point = timezone.now(), self.s2, DESK
        if status in (PostStatus.PUBLISHED, PostStatus.REVISE, PostStatus.RETURNED):
            post.post_status = PostStatus.REVISE if status == PostStatus.REVISE else PostStatus.PUBLISHED
            post.review_note, post.reviewed_at, post.reviewed_by_staff = note, timezone.now(), self.s1
        post.save()
        if status == PostStatus.RETURNED:
            Post.objects.filter(pk=post.pk).update(post_status=status)
            post.refresh_from_db()
        return post

    def p001(self, **extra):
        return self.add_post(LOST, self.u1, "ขวดน้ำ", **extra)

    def p014(self, **extra):
        return self.add_post(FOUND, self.u2, **extra)

    def p004(self, **extra):
        return self.add_post(LOST, self.u3, "ร่มพับ", "ร่ม", "น้ำเงิน", "ห้องสมุด", **extra)

    def r002(self, post, received=True, **extra):
        report = FoundReport.objects.create(**(dict(
            lost_post=post, reporter_user=self.u2, found_detail="ร่มพับ ด้ามโค้ง", found_place="ห้องสมุด",
            found_at=timezone.make_aware(datetime.combine(DAY, time(10))), return_point=DESK) | extra))
        if received:
            report.report_status, report.received_at = ReportStatus.RECEIVED, timezone.now()
            report.received_by_staff = self.s2
            report.save()
        return report

    def add_claim(self, person, target, answer="ใต้ขวดมีตัวอักษร M สีขาว", status=ClaimStatus.PENDING, reason="หลักฐานตรงกัน"):
        source = {"report" if isinstance(target, FoundReport) else "found_post": target}
        claim = Claim.objects.create(claimant=person, private_answer=answer, **source)
        if status != ClaimStatus.PENDING:
            claim.inspection_note, claim.inspected_at, claim.inspected_by_staff = "ตรวจแล้ว", timezone.now(), self.s2
            claim.claim_status, claim.decision_note = status, reason
            claim.decided_at, claim.decided_by_staff = timezone.now(), self.s1
            claim.save()
        return claim

    # Form contents.
    def registration(self, **extra):
        return dict(first_name="ใหม่", last_name="ทดสอบ", email="new@example.org", phone_number="0899999999",
                    password=PASSWORD, confirm=PASSWORD) | extra

    def staff_data(self, **extra):
        return self.registration(return_point=DESK, permission_level=2) | extra

    def post_data(self, **extra):
        return dict(item_name="ขวดน้ำ", category_text="ภาชนะใส่น้ำ", color_text="เขียว", place_text="โรงอาหาร",
                    event_date="2026-12-08", event_time="08:00", public_detail="มีหูหิ้ว",
                    private_detail="ใต้ขวดมีตัวอักษร M") | extra

    def receipt_data(self, **extra):
        now = timezone.localtime()
        return dict(return_point=DESK, received_date=now.date().isoformat(), received_time=now.strftime("%H:%M"),
                    confirmed="on") | extra

    def report_data(self, **extra):
        return dict(found_detail="ร่มพับ ด้ามโค้ง", found_place="ห้องสมุด", found_at="2026-12-08T10:00",
                    return_point=DESK) | extra

    def delivery_data(self, **extra):
        return dict(return_point=DESK, handed_at=timezone.localtime().strftime("%Y-%m-%dT%H:%M"), identity="on",
                    delivered="on") | extra

    def status(self, row):
        row.refresh_from_db()
        return getattr(row, {Post: "post_status", FoundReport: "report_status", Claim: "claim_status"}[type(row)])

    def error_on(self, result, *fields):
        self.assertEqual(result.status_code, 200)
        self.assertEqual(set(result.context["form"].errors), set(fields))


@override_settings(LOCAL_VERIFICATION=True, EMAIL_LIVE=False, SMS_LIVE=False,
                   SESSION_ENGINE="django.contrib.sessions.backends.cache",
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class DocumentCases(Sample, TestCase):
    maxDiff = None

    @classmethod
    def setUpTestData(cls):
        cls.add_people()

    # ---- P1 ----
    def test_tc001_register(self):
        result = self.do("register", **self.registration())
        self.assertEqual(result.redirect_chain[-1][0], reverse("verify"))
        account = Account.objects.get(email="new@example.org")
        self.assertFalse(account.email_verified or account.phone_verified)

    def test_tc002_register_incomplete(self):
        for field in self.registration():
            with self.subTest(field=field):
                errors = self.do("register", **self.registration(**{field: ""})).context["form"].errors
                self.assertIn(field, errors)
                self.assertLessEqual(set(errors), {field, "confirm"} if field == "password" else {field})
        self.error_on(self.do("register", **self.registration(confirm="Another-pass-1")), "confirm")
        self.assertEqual(Account.objects.count(), 4)

    def test_tc003_register_duplicates(self):
        self.error_on(self.do("register", **self.registration(email=self.u1.email)), "email")
        self.error_on(self.do("register", **self.registration(phone_number=self.u1.phone_number)), "phone_number")
        self.assertEqual(Account.objects.count(), 4)

    def start_verification(self, **extra):
        self.client = Client()
        self.do("register", **self.registration(**extra))
        return self.client.session["verification"]

    def test_tc004_verify_both(self):
        state = self.start_verification()
        self.do("verify", email=state["link"])
        self.do("verify", otp=state["otp"])
        account = Account.objects.get(email="new@example.org")
        self.assertTrue(account.email_verified and account.phone_verified)
        self.sign_in(account.email)
        self.assertTrue(self.signed_in())

    def test_tc005_verify_one_channel(self):
        for number, (channel, key) in enumerate((("email", "link"), ("otp", "otp"))):
            with self.subTest(channel=channel):
                email = f"one{number}@example.org"
                state = self.start_verification(email=email, phone_number=f"089000000{number}")
                self.do("verify", **{channel: state[key]})
                account = Account.objects.get(email=email)
                self.assertEqual((account.email_verified, account.phone_verified),
                                 (channel == "email", channel == "otp"))
                self.sign_in(email)
                self.assertFalse(self.signed_in())

    def test_tc006_bad_otp(self):
        state = self.start_verification()
        wrong = "000000" if state["otp"] != "000000" else "111111"
        self.assertContains(self.do("verify", otp=wrong), "รหัส OTP ไม่ถูกต้อง")
        with mock.patch("time.time", return_value=clock() + 301):
            self.assertContains(self.do("verify", otp=state["otp"]), "หมดอายุ")
        account = Account.objects.get(email="new@example.org")
        self.assertFalse(account.phone_verified)
        self.do("verify", resend="")
        fresh = self.client.session["verification"]
        self.assertNotEqual(fresh["id"], state["id"])
        self.do("verify", otp=fresh["otp"])
        account.refresh_from_db()
        self.assertTrue(account.phone_verified)
        self.assertContains(self.do("verify", otp=fresh["otp"]), "ใช้ซ้ำไม่ได้")
        self.assertContains(self.see("verify"), "ขอรหัสใหม่")

    def test_tc007_login(self):
        for identifier in (self.u1.email, self.u1.phone_number):
            with self.subTest(identifier=identifier):
                self.sign_in(identifier)
                self.assertEqual(self.client.session["user"], self.u1.pk)

    def test_tc008_login_wrong(self):
        for identifier, password in (("nobody@example.org", PASSWORD), (self.u1.email, "wrong-pass")):
            with self.subTest(identifier=identifier):
                self.assertContains(self.sign_in(identifier, password), "รหัสผ่านไม่ถูกต้อง")
                self.assertFalse(self.signed_in())

    def test_tc009_login_unverified(self):
        result = self.sign_in(self.u4.email)
        self.assertFalse(self.signed_in())
        self.assertContains(result, "ยืนยันทั้งสองช่องทางก่อนเข้าสู่ระบบ")

    def test_tc010_logout(self):
        self.sign_in(self.u1.email)
        result = self.do("logout")
        self.assertEqual(result.redirect_chain[-1][0], reverse("home"))
        self.assertFalse(self.signed_in())

    def test_tc011_private_page_after_logout(self):
        claim = self.add_claim(self.u1, self.p014())
        self.sign_in(self.u1.email)
        self.assertContains(self.see("my_claims"), f"C{claim.pk:03}")
        self.do("logout")
        result = self.client.get(reverse("my_claims"), follow=True)
        self.assertTrue(result.redirect_chain[0][0].startswith(reverse("login")))
        self.assertNotContains(result, f"C{claim.pk:03}")

    def test_tc012_staff_login_by_level(self):
        rights = {"reviews": 2, "reports": 2, "queue": 2, "handovers": 2, "chats": 2, "own": 3, "team": 1}
        for staff in (self.s1, self.s2, self.s3):
            menu = self.sign_in(staff.email, staff=True)
            self.assertEqual(signed_in_as(self.client), {"staff": staff.pk})
            for name, lowest in rights.items():
                with self.subTest(level=staff.permission_level, page=name):
                    may = staff.permission_level <= lowest
                    self.assertEqual(f'data-page="{name}"' in menu.content.decode(), may)
                    self.assertEqual(self.client.get(address(staff, name)).status_code, 200 if may else 403)

    def test_tc013_suspended_staff(self):
        Staff.objects.filter(pk=self.s3.pk).update(is_active=False)
        self.assertContains(self.sign_in(self.s3.email, staff=True), "ถูกระงับ")
        self.assertFalse(self.signed_in())

    def test_tc014_staff_logout(self):
        self.sign_in(self.s1.email, staff=True)
        self.person = self.s1
        self.see("team")
        self.assertEqual(self.do("logout").redirect_chain[-1][0], reverse("staff_login"))
        self.assertFalse(self.signed_in())
        result = self.client.get(reverse("team"))
        self.assertEqual(result.status_code, 302)
        self.assertTrue(result.url.startswith(reverse("staff_login")))

    def test_tc015_add_staff(self):
        self.be(self.s1)
        self.assertEqual(self.do("staff_new", **self.staff_data()).redirect_chain[-1][0], reverse("team"))
        added = Staff.objects.get(email="new@example.org")
        self.assertEqual((added.first_name, added.permission_level, added.is_active), ("ใหม่", 2, True))
        self.assertTrue(added.check_password(PASSWORD))

    def test_tc016_add_staff_invalid(self):
        self.be(self.s1)
        for field in self.staff_data():
            with self.subTest(field=field):
                self.assertIn(field, self.do("staff_new", **self.staff_data(**{field: ""})).context["form"].errors)
        self.error_on(self.do("staff_new", **self.staff_data(email=self.s2.email)), "email")
        self.assertEqual(Staff.objects.count(), 3)

    def test_tc017_add_staff_without_rights(self):
        for staff in (self.s2, self.s3):
            with self.subTest(level=staff.permission_level):
                self.be(staff)
                self.assertNotContains(self.see("own"), reverse("team"))
                self.refused("staff_new", **self.staff_data())
        self.assertEqual(Staff.objects.count(), 3)

    def test_tc018_initial_level(self):
        self.be(self.s1)
        for level in (1, 2, 3):
            with self.subTest(level=level):
                self.do("staff_new", **self.staff_data(
                    permission_level=level, email=f"level{level}@example.org", phone_number=f"087000000{level}"))
                self.assertEqual(Staff.objects.get(email=f"level{level}@example.org").permission_level, level)

    def test_tc019_invalid_level(self):
        self.be(self.s1)
        for level in ("", 0, 4):
            with self.subTest(level=level):
                self.error_on(self.do("staff_new", **self.staff_data(permission_level=level)), "permission_level")
        self.assertEqual(Staff.objects.count(), 3)

    def test_tc020_change_level(self):
        post = self.p014(status=PostStatus.PENDING, received=False)
        self.be(self.s3)
        self.refused("review", post.pk)
        self.be(self.s1)
        self.do("staff_edit", self.s3.pk, permission_level=2, return_point=DESK, is_active="on")
        self.s3.refresh_from_db()
        self.assertEqual(self.s3.permission_level, 2)
        self.be(self.s3)
        self.see("review", post.pk)
        self.do("review", post.pk, action="receive", **self.receipt_data())
        post.refresh_from_db()
        self.assertEqual(post.received_by_staff, self.s3)

    def test_tc021_suspend_and_restore(self):
        for active in (False, True):
            with self.subTest(active=active):
                self.be(self.s1)
                self.do("staff_edit", self.s2.pk, permission_level=2, return_point=DESK,
                        **({"is_active": "on"} if active else {}))
                self.sign_in(self.s2.email, staff=True)
                self.assertEqual(self.signed_in(), active)

    def test_tc022_change_own_level(self):
        for staff in (self.s2, self.s3):
            with self.subTest(level=staff.permission_level):
                self.be(staff)
                self.refused("staff_edit", staff.pk, permission_level=1, return_point=DESK, is_active="on")
                level = staff.permission_level
                staff.refresh_from_db()
                self.assertEqual(staff.permission_level, level)

    NEW_PASSWORD = "Another-pass-2"

    def reset_link(self, person):
        cache.clear()  # a new link may be asked for once a minute
        self.be(None)
        link = self.do("forgot_password", email=person.email).context["link"]
        self.assertTrue(link)
        return link

    def set_new_password(self, link, password=NEW_PASSWORD):
        return self.client.post(link, dict(password=password, confirm=password), follow=True)

    def test_tc023_forgotten_password_is_replaced(self):
        result = self.set_new_password(self.reset_link(self.u1))
        self.assertEqual(result.redirect_chain[-1][0], reverse("login"))
        for password, works in ((PASSWORD, False), (self.NEW_PASSWORD, True)):
            with self.subTest(works=works):
                self.sign_in(self.u1.email, password)
                self.assertEqual(self.signed_in(), works)

    def test_tc024_used_or_expired_reset_link(self):
        used = self.reset_link(self.u1)
        self.set_new_password(used)
        expired = self.reset_link(self.u2)
        for link, seconds, person, kept in ((used, 0, self.u1, self.NEW_PASSWORD), (expired, 301, self.u2, PASSWORD)):
            with self.subTest(seconds=seconds), mock.patch("time.time", return_value=clock() + seconds):
                self.assertContains(self.set_new_password(link, "Third-pass-3"), "ลิงก์ไม่ถูกต้อง หมดอายุ หรือถูกใช้ไปแล้ว")
                person.refresh_from_db()
                self.assertTrue(person.check_password(kept))

    def test_tc025_reset_answer_is_the_same_without_an_account(self):
        with self.settings(EMAIL_LIVE=True):  # the simulated link on the page is only for local testing
            pages = [self.do("forgot_password", email=email) for email in (self.u1.email, "nobody@example.org")]
        self.assertContains(pages[0], "ถ้าอีเมลนี้มีบัญชีอยู่ ระบบได้ส่งลิงก์ให้แล้ว")
        self.assertEqual(pages[0].content, pages[1].content)
        self.assertEqual([message.to for message in mail.outbox], [[self.u1.email]])

    def test_tc026_new_password_signs_other_devices_out(self):
        self.sign_in(self.u1.email)
        phone = self.client
        self.assertEqual(phone.get(reverse("profile")).status_code, 200)
        self.set_new_password(self.reset_link(self.u1))
        self.assertRedirects(phone.get(reverse("profile")), reverse("login") + "?next=" + "%2Fprofile%2F")
        self.assertNotIn("user", phone.session)

    # ---- P2 ----
    CUSTOM = dict(category_text=OTHER, category_other="ของสะสม", color_text=OTHER, color_other="ม่วงอมชมพู",
                  place_text=OTHER, place_other="สวนหลังตึก 3")

    def check_new_post(self, person, kind, query="", files=dict):
        self.be(person)
        for extra, expected in (({}, ("ภาชนะใส่น้ำ", "เขียว", "โรงอาหาร")),
                                (self.CUSTOM, ("ของสะสม", "ม่วงอมชมพู", "สวนหลังตึก 3"))):
            with self.subTest(custom=bool(extra)):
                self.do("new", query=query, **self.post_data(**extra), **files())
                post = Post.objects.latest("pk")
                self.assertEqual((post.category_text, post.color_text, post.place_text), expected)
                self.assertEqual((post.post_type, post.post_status, post.author_user), (kind, PostStatus.PENDING, person))
                self.assertNotContains(Client().get("/"), reverse("detail", args=[post.pk]))
        self.assertEqual(Post.objects.count(), 2)

    def test_tc027_new_lost_post(self):
        self.check_new_post(self.u1, LOST)

    def test_tc028_new_lost_post_incomplete(self):
        self.be(self.u1)
        for field in ("item_name", "category_text", "color_text", "event_date", "event_time", "place_text"):
            with self.subTest(field=field):
                self.error_on(self.do("new", **self.post_data(**{field: ""})), field)
        for name in ("category", "color", "place"):
            with self.subTest(other=name):
                self.error_on(self.do("new", **self.post_data(**{name + "_text": OTHER})), name + "_other")
        self.assertFalse(Post.objects.exists())

    def test_tc029_new_found_post(self):
        self.check_new_post(self.u2, FOUND, "?type=found", lambda: {"picture": picture()})
        self.assertTrue(all(post.image_path and post.private_detail for post in Post.objects.all()))

    def test_tc030_found_post_needs_picture(self):
        self.be(self.u2)
        gif = BytesIO()
        Image.new("P", (8, 8)).save(gif, "GIF")
        for name, files in (("none", {}), ("text", {"picture": SimpleUploadedFile("a.jpg", b"not a picture")}),
                            ("gif", {"picture": SimpleUploadedFile("a.gif", gif.getvalue(), "image/gif")})):
            with self.subTest(file=name):
                self.error_on(self.do("new", query="?type=found", **self.post_data(), **files), "picture")
        self.assertFalse(Post.objects.exists())

    def test_tc031_edit_own_post(self):
        post = self.p001(status=PostStatus.REVISE, note="ระบุจุดให้ชัด")
        self.be(self.u1)
        self.assertContains(self.see("edit", post.pk), "ระบุจุดให้ชัด")
        self.do("edit", post.pk, **self.post_data(public_detail="หายที่โต๊ะริมหน้าต่าง"))
        self.assertEqual(self.status(post), PostStatus.PENDING)
        self.assertEqual(post.public_detail, "หายที่โต๊ะริมหน้าต่าง")

    def cannot_edit(self, person, *posts):
        self.be(person)
        for post in posts:
            with self.subTest(post=post.post_status):
                before = Post.objects.filter(pk=post.pk).values().get()
                self.refused("edit", post.pk, code=404, **self.post_data(item_name="เปลี่ยนแล้ว"))
                self.assertEqual(Post.objects.filter(pk=post.pk).values().get(), before)

    def test_tc032_edit_other_persons_post(self):
        self.cannot_edit(self.u2, self.p001(status=PostStatus.PENDING), self.p001(status=PostStatus.REVISE, note="แก้"),
                         self.p001())

    def test_tc033_edit_returned_post(self):
        self.cannot_edit(self.u1, self.p001(status=PostStatus.RETURNED))

    def test_tc034_own_posts(self):
        mine = [self.p001(status=PostStatus.PENDING), self.p001(status=PostStatus.REVISE, note="ระบุจุดให้ชัด"), self.p001()]
        self.p014()
        self.be(self.u1)
        result = self.see("own")
        self.assertEqual({post.pk for post in result.context["posts"]}, {post.pk for post in mine})
        for text in ("รอตรวจสอบ", "ขอให้แก้ไข", "เผยแพร่แล้ว", "ระบุจุดให้ชัด"):
            self.assertContains(result, text)

    def test_tc035_no_own_posts(self):
        self.p001()
        self.be(self.u3)
        self.assertContains(self.see("own"), "ยังไม่มีประกาศของคุณ")

    def test_tc036_post_on_behalf(self):
        for staff in (self.s1, self.s2, self.s3):
            with self.subTest(level=staff.permission_level):
                self.be(staff)
                self.do("new", **self.post_data(), picture=picture())
                post = Post.objects.latest("pk")
                self.assertEqual((post.author_staff, post.author_user, post.post_type, post.post_status),
                                 (staff, None, FOUND, PostStatus.PENDING))
        self.assertEqual(Post.objects.count(), 3)

    def test_tc037_level_three_edits_own_post(self):
        post = self.add_post(FOUND, self.s3, status=PostStatus.REVISE, received=False, note="เปลี่ยนรูป")
        self.be(self.s3)
        self.assertContains(self.see("own"), "เปลี่ยนรูป")
        self.do("edit", post.pk, **self.post_data(item_name="กระติกสีเขียว"))
        self.assertEqual(self.status(post), PostStatus.PENDING)
        self.assertEqual(post.item_name, "กระติกสีเขียว")

    def test_tc038_level_three_edits_other_posts(self):
        self.cannot_edit(self.s3, self.add_post(FOUND, self.s1, status=PostStatus.REVISE, note="แก้"),
                         self.p001(status=PostStatus.REVISE, note="แก้"))

    def test_tc039_receive_item(self):
        for staff in (self.s1, self.s2):
            with self.subTest(level=staff.permission_level):
                post = self.p014(status=PostStatus.PENDING, received=False)
                self.be(staff)
                self.do("review", post.pk, action="receive", **self.receipt_data(
                    return_point="สำนักงาน", received_date="2026-12-09", received_time="09:30"))
                post.refresh_from_db()
                self.assertEqual((post.received_by_staff, post.return_point), (staff, "สำนักงาน"))
                self.assertEqual(timezone.localtime(post.received_at).strftime("%Y-%m-%d %H:%M"), "2026-12-09 09:30")

    def test_tc040_receive_without_the_item(self):
        post = self.p014(status=PostStatus.PENDING, received=False)
        self.be(self.s1)
        data = self.receipt_data()
        del data["confirmed"]
        result = self.do("review", post.pk, action="receive", **data)
        self.assertIn("confirmed", result.context["receipt_form"].errors)
        self.do("review", post.pk, action="approve")
        self.assertEqual(self.status(post), PostStatus.PENDING)
        self.assertIsNone(post.received_at)

    def test_tc041_receive_without_rights(self):
        post = self.add_post(FOUND, self.s3, status=PostStatus.PENDING, received=False)
        self.be(self.s3)
        self.assertNotContains(self.see("own"), "รับฝากของจริง")
        self.assertNotContains(self.see("edit", post.pk), "รับฝากของจริง")
        self.refused("review", post.pk, action="receive", **self.receipt_data())
        post.refresh_from_db()
        self.assertIsNone(post.received_at)

    def test_tc042_review_queue(self):
        lost = self.p001(status=PostStatus.PENDING)
        found = self.p014(status=PostStatus.PENDING)
        for staff in (self.s1, self.s2):
            self.be(staff)
            queue = self.see("reviews")
            for post in (lost, found):
                with self.subTest(level=staff.permission_level, kind=post.post_type):
                    self.assertContains(queue, reverse("review", args=[post.pk]))
                    result = self.see("review", post.pk)
                    for text in (post.item_name, post.color_text, post.public_detail, post.private_detail):
                        self.assertContains(result, text)
            self.assertContains(result, "รับฝากที่ " + DESK)
            self.assertContains(result, reverse("picture", args=[found.pk]))
            self.assertEqual(self.see("picture", found.pk)["Content-Type"], "image/jpeg")

    def test_tc043_secret_in_public_part(self):
        post = self.p014(status=PostStatus.PENDING)
        self.be(self.s2)
        self.see("review", post.pk)
        self.do("review", post.pk, action="revise", review_note="รูปเห็นตัวอักษรใต้ขวด")
        self.assertEqual(self.status(post), PostStatus.REVISE)
        self.be(None)
        self.assertNotContains(self.see("home"), reverse("detail", args=[post.pk]))
        self.refused("detail", post.pk, code=404, methods=["get"])

    def test_tc044_ask_for_changes(self):
        post = self.p014(status=PostStatus.PENDING)
        self.be(self.s2)
        self.do("review", post.pk, action="revise", review_note="กรุณาเปลี่ยนรูปภาพ")
        self.assertEqual((self.status(post), post.review_note), (PostStatus.REVISE, "กรุณาเปลี่ยนรูปภาพ"))
        self.be(self.u2)
        self.assertContains(self.see("home"), UNREAD)
        self.assertContains(self.see("notifications"), "กรุณาเปลี่ยนรูปภาพ")
        self.assertContains(self.see("own"), "กรุณาเปลี่ยนรูปภาพ")

    def test_tc045_ask_for_changes_without_note(self):
        post = self.p014(status=PostStatus.PENDING)
        self.be(self.s2)
        for note in ("", "   "):
            self.assertContains(self.do("review", post.pk, action="revise", review_note=note),
                                "ระบุรายละเอียดที่ต้องการให้แก้ไข")
        self.assertEqual(self.status(post), PostStatus.PENDING)

    def test_tc046_approve_lost_post(self):
        found, post = self.p014(), self.p001(status=PostStatus.PENDING)
        self.be(self.s1)
        self.do("review", post.pk, action="approve")
        self.assertEqual(self.status(post), PostStatus.PUBLISHED)
        self.assertContains(Client().get("/?q=ขวดน้ำ"), reverse("detail", args=[post.pk]))
        self.be(self.u1)
        self.assertEqual([pair.pk for pair in self.see("matches").context["pairs"]], [found.pk])

    def test_tc047_approve_found_post(self):
        post = self.p014(status=PostStatus.PENDING, received=False)
        self.be(self.s1)
        self.assertNotContains(self.see("review", post.pk), 'value="approve"')
        self.assertContains(self.do("review", post.pk, action="approve"), "ยืนยันการรับฝากของจริงก่อนอนุมัติ")
        self.assertEqual(self.status(post), PostStatus.PENDING)
        self.do("review", post.pk, action="receive", **self.receipt_data())
        self.do("review", post.pk, action="approve")
        self.assertEqual(self.status(post), PostStatus.PUBLISHED)
        self.assertContains(Client().get("/"), reverse("detail", args=[post.pk]))

    def test_tc048_approve_without_rights(self):
        post = self.p014(status=PostStatus.PENDING)
        self.be(self.s2)
        self.assertNotContains(self.see("review", post.pk), 'value="approve"')
        self.refused("review", post.pk, methods=["post"], action="approve")
        self.be(self.s3)
        self.refused("review", post.pk, action="approve")
        self.assertEqual(self.status(post), PostStatus.PENDING)

    def test_tc049_owner_found_it_alone(self):
        self.p014()
        for page in ("own", "detail"):
            with self.subTest(page=page):
                post = self.p001()
                self.be(self.u1)
                button = f'action="{reverse("self_found", args=[post.pk])}"'
                self.assertContains(self.see(page, *([post.pk] if page == "detail" else [])), button)
                self.assertTrue(self.see("matches").context["pairs"])
                self.assertContains(self.do("self_found", post.pk), "ดีใจด้วยที่เจอของ")
                self.assertEqual(self.status(post), PostStatus.SELF_FOUND)
                self.assertContains(self.see("own"), PostStatus.SELF_FOUND)
                self.assertFalse(self.see("matches").context["pairs"])
                self.assertNotIn(post.pk, self.listed())
                self.assertNotIn(post.pk, self.listed("?q=ขวดน้ำ"))

    def test_tc050_self_found_without_rights(self):
        lost, found = self.p001(), self.add_post(FOUND, self.u1)
        for person, post in ((self.u2, lost), (self.s1, lost), (self.u1, found)):
            with self.subTest(person=person.first_name, post=post.post_type):
                self.be(person)
                url = reverse("self_found", args=[post.pk])
                self.assertNotContains(self.see("detail", post.pk), url)
                if person == self.s1:
                    self.turned_away("self_found", post.pk, to="login")
                else:
                    self.refused("self_found", post.pk, code=404, methods=["post"])
                self.assertEqual(self.status(post), PostStatus.PUBLISHED)
        self.assertNotContains(self.see("own"), url)

    def test_tc051_self_found_with_item_at_desk(self):
        post = self.p001()
        report = self.r002(post, received=False)
        self.be(self.s2)
        self.do("receive", report.pk, **self.receipt_data())
        self.assertEqual(self.status(report), ReportStatus.RECEIVED)
        self.be(self.u1)
        self.assertContains(self.do("self_found", post.pk), "กรุณาติดต่อแอดมินก่อนปิดประกาศ")
        self.assertEqual(self.status(post), PostStatus.PUBLISHED)

    def test_tc052_using_a_self_found_post(self):
        post = self.p001()
        self.be(self.u1)
        self.do("self_found", post.pk)
        self.assertContains(self.do("self_found", post.pk), "ปิดประกาศนี้แล้ว")
        self.refused("edit", post.pk, code=404, **self.post_data(item_name="แก้แล้ว"))
        self.be(self.u2)
        self.assertContains(self.do("report_new", post.pk, **self.report_data()), "เจ้าของเจอของเอง")
        self.assertFalse(FoundReport.objects.filter(lost_post=post).exists())
        self.assertEqual(self.status(post), PostStatus.SELF_FOUND)
        self.assertEqual(post.item_name, "ขวดน้ำ")

    # ---- P3 ----
    def listed(self, query=""):
        self.be(None)
        result = self.see("home", query=query)
        return {row["post_id"] for row in result.context["results"]}

    def matching_sample(self):
        """P001 and the four found posts of the document's scoring example."""
        return dict(p001=self.p001(), p014=self.p014(), p006=self.p014(place="สนามกีฬา"),
                    p005=self.add_post(FOUND, self.u2, "ขวดน้ำ", color="ฟ้า"),
                    p015=self.p014(place="ห้องสมุด", day=date(2026, 12, 10)))

    def test_tc053_visitor_searches(self):
        post = self.p014()
        self.assertEqual(self.listed(), {post.pk})
        self.assertEqual(self.listed("?q=กระติก"), {post.pk})
        self.see("detail", post.pk)

    def test_tc054_search_by_name(self):
        rows = self.matching_sample()
        self.assertEqual(self.listed("?q=กระติกน้ำ"), {rows[name].pk for name in ("p014", "p006", "p015")})

    def test_tc055_only_published(self):
        published = self.p014()
        for status in (PostStatus.PENDING, PostStatus.REVISE, PostStatus.RETURNED):
            self.p014(status=status, note="แก้")
        self.assertEqual(self.listed(), {published.pk})
        self.assertEqual(self.listed("?q=กระติกน้ำ"), {published.pk})

    def test_tc056_nothing_found(self):
        self.p014()
        self.assertEqual(self.listed("?q=จักรยาน"), set())
        result = self.see("home", query="?q=จักรยาน")
        self.assertContains(result, "ไม่พบประกาศที่ตรงกัน")
        self.assertContains(result, '<a class="button plain" href="/">ดูประกาศทั้งหมด</a>', html=True)

    def test_tc057_several_filters(self):
        rows = self.matching_sample()
        self.assertEqual(self.listed("?kind=เก็บของได้&category=ภาชนะใส่น้ำ&color=เขียว&place=โรงอาหาร"), {rows["p014"].pk})

    def test_tc058_one_filter(self):
        rows = self.matching_sample() | {"p004": self.p004()}
        for query, names in (("kind=ของหาย", "p001 p004"), ("kind=เก็บของได้", "p014 p006 p005 p015"),
                             ("category=ร่ม", "p004"), ("color=ฟ้า", "p005"), ("place=ห้องสมุด", "p015 p004")):
            with self.subTest(query=query):
                self.assertEqual(self.listed("?" + query), {rows[name].pk for name in names.split()})

    def test_tc059_clear_filters(self):
        rows = self.matching_sample()
        self.assertEqual(self.listed("?color=ฟ้า&place=โรงอาหาร"), {rows["p005"].pk})
        page = self.see("home", query="?color=ฟ้า&place=โรงอาหาร").content.decode()
        link = search(r'<a class="button text" href="([^"]*)">(?:(?!</a>).)*ล้างตัวกรอง', page).group(1)
        self.assertEqual(link, "/")
        self.assertEqual(self.listed(), {post.pk for post in rows.values()})

    def test_tc060_public_detail(self):
        claimed = self.p014(note="บันทึกภายใน")
        self.add_claim(self.u1, claimed, "หลักฐานลับของผู้ยื่น")
        for post in (self.p001(note="บันทึกภายใน"), claimed):
            with self.subTest(kind=post.post_type):
                self.be(None)
                result = self.see("detail", post.pk)
                for text in (post.item_name, post.color_text, post.category_text, post.place_text, "8 ธ.ค. 2569",
                             "08.00", post.public_detail):
                    self.assertContains(result, text)
                author = post.author_user
                for text in (post.private_detail, "บันทึกภายใน", "หลักฐานลับ", author.first_name, author.email,
                             author.phone_number):
                    self.assertNotContains(result, text)

    def test_tc061_returned_post(self):
        lost, found = self.p004(status=PostStatus.RETURNED), self.p014(status=PostStatus.RETURNED)
        for person in (None, self.u1):
            self.be(person)
            for post in (lost, found):
                self.refused("detail", post.pk, code=404, methods=["get"])
        self.refused("submit", found.pk, code=404, private_answer="ของฉัน")
        self.refused("report_new", lost.pk, code=302, **self.report_data())
        self.assertFalse(Claim.objects.exists() or FoundReport.objects.exists())

    def test_tc062_visitor_is_sent_to_login_and_back(self):
        for post, name in ((self.p014(), "submit"), (self.p004(), "report_new")):
            with self.subTest(form=name):
                self.be(None)
                url = reverse(name, args=[post.pk])
                self.assertContains(self.see("detail", post.pk), f'href="{url}"')
                login = self.client.get(url)
                self.assertTrue(login.url.startswith(reverse("login") + "?next="))
                back = self.client.post(login.url, dict(identifier=self.u1.email, password=PASSWORD), follow=True)
                self.assertEqual(back.redirect_chain[-1][0], url)
                self.assertEqual(back.context["post"].pk, post.pk)

    # ---- P4 ----
    def pairs(self, lost):
        self.be(lost.author_user)
        return self.see("matches", query=f"?post={lost.pk}")

    def scores(self, lost):
        return [(pair.pk, pair.score) for pair in self.pairs(lost).context["pairs"]]

    def score_alone(self, lost, **found):
        """The score one found post gets when it is the only candidate."""
        post = self.p014(**found)
        (pk, score), = self.scores(lost)
        self.assertEqual(pk, post.pk)
        Post.objects.filter(pk=post.pk).update(post_status=PostStatus.RETURNED)
        return score

    def test_tc063_scores_and_order(self):
        lost = self.p001()
        p015 = self.p014(place="ห้องสมุด", day=date(2026, 12, 10))
        self.assertEqual(self.scores(lost), [(p015.pk, 65)])
        p005 = self.add_post(FOUND, self.u2, "ขวดน้ำ", color="ฟ้า")
        p014, p006 = self.p014(), self.p014(place="สนามกีฬา")
        self.assertEqual(self.scores(lost), [(p014.pk, 100), (p006.pk, 80), (p005.pk, 75)])

    def test_tc064_date_limits(self):
        lost = self.p001()
        for day, score in ((7, 85), (8, 100), (9, 100), (10, 85)):
            with self.subTest(day=day):
                self.assertEqual(self.score_alone(lost, day=date(2026, 12, day)), score)

    def test_tc065_weights(self):
        lost = self.p001()
        self.assertEqual(self.score_alone(lost), 100)
        for change, weight in ((dict(category="ร่ม"), 40), (dict(color="ฟ้า"), 25), (dict(place="ห้องสมุด"), 20),
                               (dict(day=date(2026, 12, 10)), 15)):
            with self.subTest(change=change):
                self.assertEqual(self.score_alone(lost, **change), 100 - weight)

    def test_tc066_ineligible_posts(self):
        lost = self.p001()
        self.add_post(LOST, self.u3)
        self.p014(status=PostStatus.PENDING)
        self.p014(status=PostStatus.RETURNED)
        self.assertEqual(self.scores(lost), [])

    def test_tc067_either_order(self):
        results = []
        for order in ("lost found", "found lost"):
            Post.objects.filter(post_status=PostStatus.PUBLISHED).update(post_status=PostStatus.RETURNED)
            posts = dict(lost=self.p001(status=PostStatus.PENDING), found=self.p014(status=PostStatus.PENDING))
            self.be(self.s1)
            for name in order.split():
                self.do("review", posts[name].pk, action="approve")
            (pk, score), = self.scores(posts["lost"])
            self.assertEqual(pk, posts["found"].pk)
            results.append(score)
        self.assertEqual(results, [100, 100])

    def test_tc068_match_notification(self):
        self.p001()
        found = self.p014(status=PostStatus.PENDING)
        self.be(self.u1)
        self.assertContains(self.see("notifications"), "ยังไม่มีคู่แนะนำ")
        self.assertNotContains(self.see("home"), UNREAD)
        owner = self.client
        self.be(self.s1)
        self.do("review", found.pk, action="approve")
        self.client = owner
        self.assertContains(self.see("home"), UNREAD)
        self.assertContains(self.see("notifications"), "พบของที่อาจตรงกับ ขวดน้ำ")

    def test_tc069_no_match_notification(self):
        lost = self.p001(status=PostStatus.PENDING)
        self.be(self.s1)
        self.do("review", lost.pk, action="approve")
        self.be(self.u1)
        result = self.see("notifications")
        self.assertContains(result, "ยังไม่มีคู่แนะนำ")
        self.assertNotContains(result, "พบของที่อาจตรงกับ")

    def test_tc070_match_reasons(self):
        rows = self.matching_sample()
        result = self.pairs(rows["p001"])
        category, color, place, day = ("หมวดหมู่ตรงกัน +40", "สีตรงกัน +25", "สถานที่ตรงกัน +20", "พบวันเดียวกันหรือวันถัดไป +15")
        self.assertEqual([(pair.pk, pair.reasons) for pair in result.context["pairs"]], [
            (rows["p014"].pk, [category, color, place, day]), (rows["p006"].pk, [category, color, day]),
            (rows["p005"].pk, [category, place, day])])
        for text in ("100/100", "80/100", "75/100", category, color, place, day):
            self.assertContains(result, text)

    def test_tc071_fewer_than_three(self):
        lost, first = self.p001(), self.p014()
        self.assertEqual(self.scores(lost), [(first.pk, 100)])
        second = self.p014(place="สนามกีฬา")
        self.assertEqual(self.scores(lost), [(first.pk, 100), (second.pk, 80)])

    def test_tc072_report_found_item(self):
        post = self.p004()
        self.be(self.u2)
        self.assertContains(self.see("detail", post.pk), reverse("report_new", args=[post.pk]))
        self.do("report_new", post.pk, **self.report_data())
        report = FoundReport.objects.get()
        self.assertEqual((report.lost_post, report.report_status, report.reporter_user),
                         (post, ReportStatus.PENDING, self.u2))
        self.assertEqual(Post.objects.count(), 1)

    def test_tc073_report_incomplete(self):
        post = self.p004()
        self.be(self.u2)
        for field in ("found_place", "return_point"):
            with self.subTest(field=field):
                self.error_on(self.do("report_new", post.pk, **self.report_data(**{field: ""})), field)
        self.assertFalse(FoundReport.objects.exists())

    def test_tc073_report_on_returned_post_says_why(self):
        post = self.p004(status=PostStatus.RETURNED)
        for person in (self.u2, self.s2):
            self.be(person)
            for result in (self.do("report_new", post.pk, **self.report_data()),
                           self.client.get(address(person, "report_new", post.pk), follow=True)):
                self.assertContains(result, "ประกาศนี้คืนของแล้ว จึงแจ้งพบเพิ่มไม่ได้")
        self.assertFalse(FoundReport.objects.exists())

    def test_tc073_unpublished_post_stays_hidden(self):
        self.be(self.u2)
        for post in (self.p004(status=PostStatus.PENDING), self.p004(status=PostStatus.REVISE, note="แก้"),
                     self.p014(status=PostStatus.RETURNED)):
            self.refused("report_new", post.pk, code=404, **self.report_data())
        self.refused("report_new", 999999, code=404)
        self.assertFalse(FoundReport.objects.exists())

    def test_tc074_staff_sees_report(self):
        report = self.r002(self.p004(), received=False)
        for staff in (self.s1, self.s2):
            with self.subTest(level=staff.permission_level):
                self.be(staff)
                self.assertContains(self.see("reports"), reverse("receive", args=[report.pk]))
                result = self.see("receive", report.pk)
                for text in ("ออม พูนผล", "ร่มพับ ด้ามโค้ง", "ห้องสมุด", f"P{report.lost_post_id:03}", "รอยืนยันการรับฝาก"):
                    self.assertContains(result, text)

    def test_tc075_level_three_cannot_see_reports(self):
        report = self.r002(self.p004(), received=False)
        self.be(self.s3)
        self.refused("reports", methods=["get"])
        self.refused("receive", report.pk, **self.receipt_data())
        self.assertEqual(self.status(report), ReportStatus.PENDING)

    def test_tc076_receive_from_report(self):
        report = self.r002(self.p004(), received=False, return_point="ป้อมยาม")
        self.be(self.s2)
        self.do("receive", report.pk, **self.receipt_data(received_date="2026-12-09", received_time="09:30"))
        self.assertEqual((self.status(report), report.received_by_staff, report.return_point),
                         (ReportStatus.RECEIVED, self.s2, DESK))
        self.assertEqual(timezone.localtime(report.received_at).strftime("%Y-%m-%d %H:%M"), "2026-12-09 09:30")

    def owner_after_reading(self):
        """The browser of the owner of P004, with every notification so far already read."""
        self.be(self.u3)
        self.see("notifications")
        self.assertNotContains(self.see("home"), UNREAD)
        return self.client

    def test_tc077_receive_without_checking(self):
        report = self.r002(self.p004(), received=False)
        owner = self.owner_after_reading()
        self.be(self.s2)
        data = self.receipt_data()
        del data["confirmed"]
        self.assertIn("confirmed", self.do("receive", report.pk, **data).context["receipt_form"].errors)
        self.assertEqual((self.status(report), report.received_at), (ReportStatus.PENDING, None))
        self.client = owner
        self.assertNotContains(self.see("home"), UNREAD)

    def test_tc078_receive_twice(self):
        report = self.r002(self.p004(), received=False)
        self.be(self.s2)
        self.do("receive", report.pk, **self.receipt_data())
        before = FoundReport.objects.values().get()
        owner = self.owner_after_reading()
        self.be(self.s1)
        self.do("receive", report.pk, **self.receipt_data(return_point="ที่อื่น"))
        self.assertEqual(FoundReport.objects.values().get(), before)
        self.client = owner
        self.assertNotContains(self.see("home"), UNREAD)
        self.assertEqual(len(self.see("notifications").context["reports"]), 1)

    def test_tc079_owner_is_told_the_return_point(self):
        report = self.r002(self.p004(), received=False)
        owner = self.owner_after_reading()
        self.be(self.s2)
        self.do("receive", report.pk, **self.receipt_data())
        self.client = owner
        self.assertContains(self.see("home"), UNREAD)
        result = self.see("notifications")
        self.assertContains(result, "เจ้าหน้าที่รับฝากที่ " + DESK)
        self.assertContains(result, reverse("report_claim", args=[report.pk]))
        self.see("report_claim", report.pk)

    def test_tc080_owner_is_not_told_before_receipt(self):
        report = self.r002(self.p004(), received=False)
        self.owner_after_reading()
        result = self.see("notifications")
        self.assertContains(result, "ยังไม่มีการแจ้งพบที่ยืนยันรับฝากแล้ว")
        self.assertNotContains(result, reverse("report_claim", args=[report.pk]))

    def test_tc081_report_for_someone_without_account(self):
        post = self.p004()
        self.be(self.s2)
        self.assertContains(self.see("report_select"), reverse("report_new", args=[post.pk]))
        self.do("report_new", post.pk, **self.report_data(reporter_name="ต้น"))
        report = FoundReport.objects.get()
        self.assertEqual((report.lost_post, report.reporter_user, report.reporter_name, report.recorded_by_staff),
                         (post, None, "ต้น", self.s2))

    def test_tc082_report_needs_lost_post(self):
        self.p004()
        self.be(self.s2)
        result = self.do("report_select", **self.report_data(reporter_name="ต้น"))
        self.assertFalse(FoundReport.objects.exists())
        self.assertContains(result, f'href="{address(self.s2, "new")}"')
        self.do("new", **self.post_data(), picture=picture())
        self.assertEqual(Post.objects.latest("pk").author_staff, self.s2)

    # ---- P5 ----
    def test_tc083_claim_without_own_post(self):
        found = self.p014()
        self.be(self.u3)
        self.assertContains(self.see("detail", found.pk), reverse("submit", args=[found.pk]))
        result = self.do("submit", found.pk, private_answer="ใต้ขวดมีตัวอักษร M สีขาว")
        claim = Claim.objects.get()
        self.assertEqual((claim.claimant, claim.found_post, claim.claim_status), (self.u3, found, ClaimStatus.PENDING))
        self.assertContains(result, f"C{claim.pk:03}")
        self.assertContains(result, "รอตรวจสอบ")

    def test_tc084_claim_from_match(self):
        lost, found = self.p001(), self.p014()
        self.assertContains(self.pairs(lost), reverse("detail", args=[found.pk]))
        self.assertContains(self.see("detail", found.pk), reverse("submit", args=[found.pk]))
        self.do("submit", found.pk, private_answer="ใต้ขวดมีตัวอักษร M สีขาว")
        claim = Claim.objects.get()
        self.assertEqual((claim.claimant, claim.found_post, claim.report), (self.u1, found, None))

    def test_tc085_claim_from_report(self):
        report = self.r002(self.p004())
        self.be(self.u3)
        self.assertContains(self.see("notifications"), reverse("report_claim", args=[report.pk]))
        self.do("report_claim", report.pk, private_answer="ด้ามมีสติกเกอร์")
        claim = Claim.objects.get()
        self.assertEqual((claim.claimant, claim.report, claim.found_post), (self.u3, report, None))
        self.assertFalse(Post.objects.filter(post_type=FOUND).exists())

    def test_tc086_exactly_one_source(self):
        found, report = self.p014(), self.r002(self.p004())
        for source in (dict(found_post=found, report=report), {}):
            with self.subTest(sources=len(source)):
                with self.assertRaises(DatabaseError), transaction.atomic():
                    Claim.objects.create(claimant=self.u3, private_answer="ด้ามมีสติกเกอร์", **source)
        self.assertFalse(Claim.objects.exists())

    def test_tc087_claim_not_ready(self):
        waiting = self.r002(self.p004(), received=False)
        returned = self.p014(status=PostStatus.RETURNED)
        self.be(self.u3)
        self.refused("report_claim", waiting.pk, code=404, private_answer="ของฉัน")
        self.refused("submit", returned.pk, code=404, private_answer="ของฉัน")
        self.assertFalse(Claim.objects.exists())

    def test_tc088_either_evidence(self):
        found = self.p014()
        for person, evidence in ((self.u1, dict(private_answer="ใต้ขวดมีตัวอักษร M สีขาว")), (self.u3, dict(evidence=picture()))):
            with self.subTest(evidence=list(evidence)):
                self.be(person)
                self.do("submit", found.pk, **evidence)
                claim = Claim.objects.get(claimant=person)
                self.assertEqual(claim.private_answer, evidence.get("private_answer"))
                self.assertEqual(bool(claim.evidence_image_path), "evidence" in evidence)

    def test_tc089_no_evidence(self):
        found = self.p014()
        self.be(self.u1)
        for answer in ("", "   "):
            self.assertContains(self.do("submit", found.pk, private_answer=answer),
                                "กรอกรายละเอียดหรือแนบรูปภาพอย่างน้อยหนึ่งอย่าง")
        self.assertFalse(Claim.objects.exists())

    def test_tc090_phone_password_is_not_asked(self):
        found = self.add_post(FOUND, self.u2, "โทรศัพท์", "โทรศัพท์และอุปกรณ์", "ดำ")
        self.be(self.u1)
        result = self.see("submit", found.pk)
        self.assertEqual(set(result.context["form"].fields), {"private_answer", "evidence"})
        self.assertNotContains(result, 'type="password"')
        self.assertContains(result, "ปลดล็อกต่อหน้าเจ้าหน้าที่")

    def test_tc091_own_claims(self):
        mine = [self.add_claim(self.u1, self.p014(), status=status) for status in ClaimStatus]
        other = self.add_claim(self.u3, self.p014())
        self.be(self.u1)
        result = self.see("my_claims")
        self.assertEqual({claim.pk for claim in result.context["claims"]}, {claim.pk for claim in mine})
        for claim in mine:
            self.assertContains(result, f"C{claim.pk:03}")
            self.assertContains(result, claim.claim_status)
        self.assertNotContains(result, f"C{other.pk:03}")

    def test_tc092_other_persons_claim(self):
        found = self.p014()
        for status in (ClaimStatus.PENDING, ClaimStatus.APPROVED):
            with self.subTest(status=status):
                claim = self.add_claim(self.u1, found, status=status)
                self.be(self.u2)
                result = self.client.get(reverse("ticket", args=[claim.pk]))
                self.assertEqual(result.status_code, 404)
                self.assertNotIn("ตัวอักษร M", result.content.decode())
                self.turned_away("inspect", claim.pk, methods=["get"])
                self.refused("evidence", claim.pk, methods=["get"])

    def test_tc093_inspect(self):
        claim = self.add_claim(self.u1, self.p014())
        self.be(self.s2)
        self.assertContains(self.see("queue"), reverse("inspect", args=[claim.pk]))
        self.assertContains(self.see("inspect", claim.pk), "ใต้ขวดมีตัวอักษร M สีขาว")
        self.do("inspect", claim.pk, action="hold", inspection_note="ตัวอักษรตรงกับของจริง")
        self.assertEqual((self.status(claim), claim.inspection_note, claim.inspected_by_staff),
                         (ClaimStatus.PENDING, "ตัวอักษรตรงกับของจริง", self.s2))
        self.assertLess(timezone.now() - claim.inspected_at, timedelta(minutes=1))

    def test_tc094_several_claimants(self):
        found = self.p014()
        c001 = self.add_claim(self.u1, found, "ใต้ขวดมีตัวอักษร M สีขาว")
        c004 = self.add_claim(self.u3, found, "ใต้ขวดมีสติกเกอร์แมว")  # not u2, who found it
        self.be(self.s2)
        (_, _, rows), = self.see("queue").context["groups"]
        self.assertEqual({row.pk for row in rows}, {c001.pk, c004.pk})
        for claim, other in ((c001, c004), (c004, c001)):
            result = self.see("inspect", claim.pk)
            self.assertContains(result, claim.private_answer)
            self.assertContains(result, f"คำขออื่น C{other.pk:03}")

    def test_tc095_evidence_rights(self):
        found = self.p014()
        self.be(self.u1)
        self.do("submit", found.pk, evidence=picture())
        claim = Claim.objects.get()
        for person in (self.u1, self.u3, self.u2, self.s3):  # u2 found the item
            with self.subTest(person=person.first_name):
                self.be(person)
                (self.refused if person == self.s3 else self.turned_away)("inspect", claim.pk)
                self.refused("evidence", claim.pk, methods=["get"])
                for prefix in ("/media/", "/static/", "/"):
                    self.assertEqual(self.client.get(prefix + claim.evidence_image_path).status_code, 404)
        self.be(None)
        self.refused("evidence", claim.pk, methods=["get"])
        self.be(self.s2)
        self.see("evidence", claim.pk)

    def decide(self, claim, action, reason="หลักฐานตรงกับของจริง"):
        self.be(self.s1)
        return self.do("inspect", claim.pk, action=action, inspection_note="ตรวจเทียบแล้ว", decision_note=reason)

    def test_tc096_approve_claim(self):
        claim = self.add_claim(self.u1, self.p014())
        self.decide(claim, "approve")
        self.assertEqual((self.status(claim), claim.decided_by_staff, claim.decision_note),
                         (ClaimStatus.APPROVED, self.s1, "หลักฐานตรงกับของจริง"))
        self.assertLess(timezone.now() - claim.decided_at, timedelta(minutes=1))

    def test_tc097_reject_claim(self):
        claim = self.add_claim(self.u3, self.p014(), "ใต้ขวดมีสติกเกอร์แมว")
        self.decide(claim, "reject", "จุดสังเกตไม่ตรงกับของจริง")
        self.assertEqual((self.status(claim), claim.decision_note), (ClaimStatus.REJECTED, "จุดสังเกตไม่ตรงกับของจริง"))

    def test_tc098_not_enough_evidence(self):
        claim = self.add_claim(self.u1, self.p014())
        self.be(self.s2)
        self.do("inspect", claim.pk, action="hold", inspection_note="ยังมีข้อสงสัย")
        self.assertEqual(self.status(claim), ClaimStatus.PENDING)
        self.assertNotContains(self.see("handovers"), f"C{claim.pk:03}")
        self.refused("deliver", claim.pk, code=404, **self.delivery_data())
        self.assertFalse(Handover.objects.exists())

    def test_tc099_decide_without_rights(self):
        claim = self.add_claim(self.u1, self.p014())
        for staff in (self.s2, self.s3):
            for action in ("approve", "reject"):
                with self.subTest(level=staff.permission_level, action=action):
                    self.be(staff)
                    self.refused("inspect", claim.pk, methods=["post"], action=action, inspection_note="ตรง",
                                 decision_note="ตรง")
                    self.assertEqual((self.status(claim), claim.inspected_at), (ClaimStatus.PENDING, None))

    def test_tc100_second_approval(self):
        found = self.p014()
        c001, c004 = self.add_claim(self.u1, found), self.add_claim(self.u3, found)
        self.decide(c001, "approve")
        self.assertContains(self.decide(c004, "approve"), "อนุมัติคำขออื่นสำหรับชิ้นนี้แล้ว")
        self.assertEqual((self.status(c001), self.status(c004)), (ClaimStatus.APPROVED, ClaimStatus.PENDING))

    def test_tc101_approval_notice(self):
        claim = self.add_claim(self.u1, self.p014())
        self.be(self.u1)
        self.see("notifications")
        owner = self.client
        self.decide(claim, "approve")
        self.client = owner
        self.assertContains(self.see("home"), UNREAD)
        result = self.see("notifications")
        for text in (f"C{claim.pk:03}", "อนุมัติ", reverse("ticket", args=[claim.pk])):
            self.assertContains(result, text)
        self.assertContains(self.see("ticket", claim.pk), DESK)

    def test_tc102_rejection_notice(self):
        found = self.p014()
        self.add_claim(self.u1, found, "หลักฐานของมีนา")
        claim = self.add_claim(self.u3, found, "ใต้ขวดมีสติกเกอร์แมว")
        self.decide(claim, "reject", "จุดสังเกตไม่ตรงกับของจริง")
        self.be(self.u3)
        self.assertContains(self.see("home"), UNREAD)
        for name in ("notifications", "my_claims"):
            result = self.see(name)
            for text in (f"C{claim.pk:03}", "ไม่ผ่าน", "จุดสังเกตไม่ตรงกับของจริง"):
                self.assertContains(result, text)
            for text in ("หลักฐานของมีนา", "มีนา", "ตรวจเทียบแล้ว"):
                self.assertNotContains(result, text)

    # ---- P6 ----
    def approved(self, person=None, target=None):
        return self.add_claim(person or self.u1, target or self.p014(), status=ClaimStatus.APPROVED)

    def deliver(self, claim, person=None, **extra):
        self.be(person or self.s2)
        return self.do("deliver", claim.pk, **self.delivery_data(**extra))

    def test_tc103_ticket(self):
        claim = self.approved()
        self.be(self.u1)
        result = self.see("ticket", claim.pk)
        for text in (f"C{claim.pk:03}", "มีนา ใจดี", "กระติกน้ำ", DESK):
            self.assertContains(result, text)

    def test_tc104_ticket_not_usable(self):
        approved, pending = self.approved(), self.add_claim(self.u1, self.p014())
        rejected = self.add_claim(self.u1, self.p014(), status=ClaimStatus.REJECTED)
        self.be(self.u2)
        self.refused("ticket", approved.pk, code=404, methods=["get"])
        self.be(self.u1)
        for claim in (pending, rejected):
            self.refused("ticket", claim.pk, code=404, methods=["get"])
        self.deliver(approved)
        self.be(self.u1)
        result = self.see("ticket", approved.pk)
        self.assertContains(result, "คืนแล้ว")
        self.assertNotContains(result, "แสดงเลขอ้างอิงนี้")
        self.be(self.s2)
        for claim in (approved, pending, rejected):
            self.refused("deliver", claim.pk, code=404, **self.delivery_data())
        self.assertEqual(Handover.objects.count(), 1)

    def test_tc105_check_recipient(self):
        claim = self.approved()
        self.be(self.s2)
        self.assertContains(self.see("handovers", query=f"?q=C{claim.pk:03}"), reverse("deliver", args=[claim.pk]))
        result = self.see("deliver", claim.pk)
        for text in (f"C{claim.pk:03}", "มีนา ใจดี", "กระติกน้ำ", "ตรวจสอบผู้รับ เลขคำขอ และสิ่งของตรงกันแล้ว"):
            self.assertContains(result, text)

    def test_tc106_recipient_does_not_match(self):
        claim = self.approved()
        self.error_on(self.deliver(claim, identity=""), "identity")
        self.assertFalse(Handover.objects.exists())
        self.assertEqual(self.status(claim.found_post), PostStatus.PUBLISHED)

    def test_tc107_reference_not_ready(self):
        pending = self.add_claim(self.u1, self.p014())
        rejected = self.add_claim(self.u1, self.p014(), status=ClaimStatus.REJECTED)
        self.approved()
        self.be(self.s2)
        for number in (999999, pending.pk, rejected.pk):
            with self.subTest(number=number):
                result = self.see("handovers", query=f"?q=C{number:03}")
                self.assertContains(result, "ไม่มีรายการส่งมอบ")
                self.assertEqual(len(result.context["rows"]), 0)
                self.refused("deliver", number, code=404, **self.delivery_data())

    def test_tc108_deliver(self):
        first, second = self.approved(), self.approved()
        result = self.deliver(first, return_point="สำนักงาน")
        row = Handover.objects.get()
        self.assertEqual(result.redirect_chain[-1][0], reverse("receipt", args=[row.pk]))
        self.assertContains(result, f"H{row.pk:03}")
        self.assertEqual((row.claim, row.handover_staff, row.return_point), (first, self.s2, "สำนักงาน"))
        self.assertLess(timezone.now() - row.handed_at, timedelta(minutes=2))
        self.deliver(second)
        self.assertNotEqual(Handover.objects.get(claim=second).pk, row.pk)

    def test_tc109_deliver_unconfirmed(self):
        claim = self.approved()
        for field in ("identity", "delivered"):
            with self.subTest(field=field):
                self.error_on(self.deliver(claim, **{field: ""}), field)
        self.assertFalse(Handover.objects.exists())
        self.assertEqual(self.status(claim.found_post), PostStatus.PUBLISHED)

    def test_tc110_level_three_delivers(self):
        claim = self.approved()
        self.be(self.s3)
        self.refused("handovers", methods=["get"])
        self.refused("deliver", claim.pk, **self.delivery_data())
        self.assertFalse(Handover.objects.exists())

    def test_tc111_deliver_again(self):
        claim = self.approved()
        self.deliver(claim)
        self.refused("deliver", claim.pk, code=404, **self.delivery_data())
        self.assertEqual(Handover.objects.filter(claim=claim).count(), 1)

    def test_tc112_close_found_post_only(self):
        lost, found = self.p001(), self.p014()
        self.deliver(self.approved(target=found))
        self.assertEqual((self.status(found), self.status(lost)), (PostStatus.RETURNED, PostStatus.PUBLISHED))
        self.assertEqual(self.listed(), {lost.pk})
        self.assertEqual(self.scores(lost), [])

    def test_tc113_close_both_posts(self):
        lost, found, other = self.p001(), self.p014(), self.p001()
        self.deliver(self.approved(target=found), lost_post=lost.pk)
        self.assertEqual((self.status(found), self.status(lost)), (PostStatus.RETURNED, PostStatus.RETURNED))
        self.assertEqual(self.listed(), {other.pk})
        self.assertEqual(self.scores(other), [])
        self.assertEqual([post.pk for post in self.see("matches").context["lost"]], [other.pk])

    def offered(self, claim):
        """What the desk gets when nobody touches the lost post list."""
        self.be(self.s2)
        return self.see("deliver", claim.pk).context["form"]["lost_post"].value()

    def test_tc113_matching_post_is_already_chosen(self):
        found = self.p014()
        claim = self.approved(target=found)
        self.assertIsNone(self.offered(claim))
        other = self.add_post(LOST, self.u1, "ไม้แบดมินตัน", "อุปกรณ์กีฬา", "ม่วง", "โรงยิม")
        self.add_post(LOST, self.u3, "กระติกน้ำ")
        self.assertIsNone(self.offered(claim))
        self.assertContains(self.see("deliver", claim.pk), "ผู้รับยังมีประกาศของหายเปิดอยู่")
        lost = self.p001()
        self.assertEqual(self.offered(claim), lost.pk)
        page = self.see("deliver", claim.pk)
        self.assertContains(page, f'<option value="{lost.pk}" selected>')
        self.assertContains(page, "จะปิดพร้อมกันเมื่อส่งมอบ")
        self.deliver(claim, lost_post=lost.pk)
        self.assertEqual([self.status(post) for post in (found, lost, other)],
                         [PostStatus.RETURNED, PostStatus.RETURNED, PostStatus.PUBLISHED])

    def test_tc113_two_equal_posts_are_left_to_the_desk(self):
        claim = self.approved()
        self.p001(), self.p001()
        self.assertIsNone(self.offered(claim))
        named = self.add_post(LOST, self.u1, claim.found_post.item_name)
        self.assertEqual(self.offered(claim), named.pk)

    def test_tc114_close_report_and_lost_post(self):
        post = self.p004()
        report, other, waiting = self.r002(post), self.r002(post), self.r002(post, received=False)
        self.deliver(self.approved(self.u3, report))
        self.assertEqual([self.status(row) for row in (report, post, other, waiting)],
                         [ReportStatus.RETURNED, PostStatus.RETURNED, ReportStatus.RECEIVED, ReportStatus.PENDING])

    def test_tc116_history(self):
        claim = self.approved()
        self.deliver(claim)
        row = Handover.objects.get()
        for staff in (self.s1, self.s2):
            for term in (f"H{row.pk:03}", f"C{claim.pk:03}"):
                with self.subTest(level=staff.permission_level, term=term):
                    self.be(staff)
                    result = self.see("history", query="?q=" + term)
                    self.assertEqual([found.pk for found in result.context["rows"]], [row.pk])
                    self.assertContains(result, reverse("receipt", args=[row.pk]))
        result = self.see("receipt", row.pk)
        handed = timezone.localtime(row.handed_at)
        for text in ("มีนา ใจดี", "กานต์ สุขใจ", "กระติกน้ำ", DESK, handed.strftime("%H.%M")):
            self.assertContains(result, text)

    def test_tc117_history_not_found(self):
        self.deliver(self.approved())
        for term in ("H999999", "C999999"):
            with self.subTest(term=term):
                result = self.see("history", query="?q=" + term)
                self.assertEqual(len(result.context["rows"]), 0)
                self.assertContains(result, "ไม่มีรายการส่งมอบ")

    def test_tc118_history_rights(self):
        self.deliver(self.approved())
        row = Handover.objects.get()
        for name, args in (("history", []), ("receipt", [row.pk])):
            with self.subTest(page=name):
                self.be(None)
                result = self.client.get(reverse(name, args=args))
                self.assertEqual(result.status_code, 302)
                self.assertTrue(result.url.startswith(reverse("staff_login")))
                self.be(self.u1)
                self.turned_away(name, *args, methods=["get"])
                self.be(self.s3)
                self.refused(name, *args, methods=["get"])

    # ---- P7 ----
    def test_tc119_send_message(self):
        self.sign_in(self.u1.email)
        self.assertContains(self.see("home"), reverse("chat"))
        self.see("chat")
        result = self.do("chat", body="ต้องนำบัตรอะไรไปรับของ")
        message = ChatMessage.objects.get()
        self.assertEqual((message.user, message.staff, message.body), (self.u1, None, "ต้องนำบัตรอะไรไปรับของ"))
        self.assertLess(timezone.now() - message.sent_at, timedelta(minutes=1))
        self.assertContains(result, message.body)
        self.assertContains(result, timezone.localtime(message.sent_at).strftime("%H.%M"))

    def test_tc120_empty_message(self):
        self.be(self.u1)
        for body in ("", "   "):
            with self.subTest(body=body):
                self.error_on(self.do("chat", body=body), "body")
        self.assertFalse(ChatMessage.objects.exists())

    def test_tc121_chat_needs_login(self):
        ChatMessage.objects.create(user=self.u1, body="ข้อความของมีนา")
        result = self.client.get(reverse("chat"), follow=True)
        self.assertTrue(result.redirect_chain[0][0].startswith(reverse("login")))
        self.assertNotContains(result, "ข้อความของมีนา")

    def test_tc122_own_chat_only(self):
        for person, body in ((self.u1, "ข้อความของมีนา"), (self.u2, "ข้อความของออม")):
            self.be(person)
            self.do("chat", body=body)
        result = self.see("chat")
        self.assertContains(result, "ข้อความของออม")
        self.assertNotContains(result, "ข้อความของมีนา")

    def test_tc123_shared_inbox(self):
        ChatMessage.objects.create(user=self.u1, body="ข้อความของมีนา")
        for staff in (self.s1, self.s2):
            with self.subTest(level=staff.permission_level):
                self.be(staff)
                self.assertContains(self.see("chats"), reverse("chat_reply", args=[self.u1.pk]))
                self.assertContains(self.see("chat_reply", self.u1.pk), "ข้อความของมีนา")

    def test_tc124_level_three_chat(self):
        ChatMessage.objects.create(user=self.u1, body="ข้อความของมีนา")
        self.be(self.s3)
        self.refused("chats", methods=["get"])
        self.refused("chat_reply", self.u1.pk, body="ตอบ")
        self.assertEqual(ChatMessage.objects.count(), 1)

    def test_tc125_reply(self):
        self.be(self.u1)
        self.do("chat", body="ต้องนำบัตรอะไรไปรับของ")
        member = self.client
        self.be(self.s2)
        self.do("chat_reply", self.u1.pk, body="นำบัตรนักศึกษามาได้เลย")
        self.assertEqual(ChatMessage.objects.latest("pk").staff, self.s2)
        self.client = member
        result = self.see("chat")
        self.assertContains(result, "นำบัตรนักศึกษามาได้เลย")
        self.assertContains(result, "<strong>แอดมิน</strong>", html=True)
        self.assertNotContains(result, self.s2.first_name)

    def test_tc126_read_time(self):
        self.be(self.u1)
        self.do("chat", body="ต้องนำบัตรอะไรไปรับของ")
        self.assertIsNone(ChatMessage.objects.get().read_at)
        self.be(self.s2)
        self.see("chats")
        self.assertIsNone(ChatMessage.objects.get().read_at)
        self.see("chat_reply", self.u1.pk)
        self.assertLess(timezone.now() - ChatMessage.objects.get().read_at, timedelta(minutes=1))


@override_settings(SESSION_ENGINE="django.contrib.sessions.backends.cache",
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class DocumentCasesTogether(Sample, TransactionTestCase):
    """Cases that need two real connections: simultaneous requests and a database failure."""

    def setUp(self):
        super().setUp()
        self.add_people()

    def together(self, *requests):
        """Send the requests at the same moment, each on its own connection."""
        barrier, statuses, errors = Barrier(len(requests)), [], []

        def run(person, url, data):
            try:
                self_client = Client()
                enter(self_client, person)
                barrier.wait(timeout=10)
                statuses.append(self_client.post(url, data).status_code)
            except BaseException as error:
                errors.append(error)
            finally:
                connections.close_all()

        threads = [Thread(target=run, args=request) for request in requests]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        self.assertEqual((errors, len(statuses)), ([], len(requests)))
        self.assertTrue(all(status < 500 for status in statuses), statuses)

    def test_tc100_simultaneous_approvals(self):
        second = Staff(first_name="สอง", last_name="ทดสอบ", email="second@example.org", phone_number="0800000019",
                       permission_level=1, return_point=DESK)
        second.set_password(PASSWORD)
        second.save()
        for attempt in range(5):
            with self.subTest(attempt=attempt):
                found = self.p014()
                claims = [self.add_claim(person, found) for person in (self.u1, self.u3)]
                data = dict(action="approve", inspection_note="ตรง", decision_note="ตรง")
                self.together(*((staff, reverse("inspect", args=[claim.pk]), data)
                                for staff, claim in zip((self.s1, second), claims)))
                self.assertEqual(Claim.objects.filter(found_post=found, claim_status=ClaimStatus.APPROVED).count(), 1)

    def test_tc111_simultaneous_deliveries(self):
        for attempt in range(5):
            with self.subTest(attempt=attempt):
                claim = self.add_claim(self.u1, self.p014(), status=ClaimStatus.APPROVED)
                url = reverse("deliver", args=[claim.pk])
                self.together((self.s1, url, self.delivery_data()), (self.s2, url, self.delivery_data()))
                self.assertEqual(Handover.objects.filter(claim=claim).count(), 1)
                self.assertEqual(self.status(claim.found_post), PostStatus.RETURNED)

    def nothing_changed(self, *posts):
        self.assertFalse(Handover.objects.exists())
        self.assertEqual({self.status(post) for post in posts}, {PostStatus.PUBLISHED})

    def test_tc115_failure_rolls_everything_back(self):
        """The found post is closed first; closing the lost post then fails inside MySQL."""
        lost, found = self.p001(), self.p014()
        claim = self.add_claim(self.u1, found, status=ClaimStatus.APPROVED)
        locked, finished = Event(), Event()

        def hold():
            try:
                with transaction.atomic():
                    Post.objects.select_for_update().get(pk=lost.pk)
                    locked.set()
                    finished.wait(timeout=30)
            finally:
                connections.close_all()

        other = Thread(target=hold)
        other.start()
        try:
            self.assertTrue(locked.wait(timeout=10))
            with connection.cursor() as cursor:
                cursor.execute("SET SESSION innodb_lock_wait_timeout = 1")
            self.be(self.s2)
            result = self.do("deliver", claim.pk, **self.delivery_data(lost_post=lost.pk))
        finally:
            finished.set()
            other.join(timeout=30)
            with connection.cursor() as cursor:
                cursor.execute("SET SESSION innodb_lock_wait_timeout = 50")
        self.assertContains(result, "ไม่สามารถบันทึกได้")
        self.nothing_changed(lost, found)

    def test_tc115_unexpected_failure_rolls_everything_back(self):
        lost, found = self.p001(), self.p014()
        claim = self.add_claim(self.u1, found, status=ClaimStatus.APPROVED)
        with connection.cursor() as cursor:
            cursor.execute(f"CREATE TRIGGER tc115 BEFORE UPDATE ON POST FOR EACH ROW BEGIN IF OLD.post_id = {lost.pk} "
                           "THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'simulated'; END IF; END")
        try:
            self.be(self.s2)
            self.client.raise_request_exception = False
            result = self.client.post(reverse("deliver", args=[claim.pk]), self.delivery_data(lost_post=lost.pk))
        finally:
            with connection.cursor() as cursor:
                cursor.execute("DROP TRIGGER tc115")
        self.assertEqual(result.status_code, 500)
        self.nothing_changed(lost, found)
