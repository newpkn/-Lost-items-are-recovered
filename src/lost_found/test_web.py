"""Exercise the HTTP flows only inside Django's disposable test database."""
from datetime import datetime, timedelta
from http.client import BadStatusLine, IncompleteRead
from io import BytesIO
from os import utime
from pathlib import Path
from re import search
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
from time import sleep, time
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import parse_qs

from PIL import Image
from django.contrib.sessions.backends.file import SessionStore
from django.core import mail, signing
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connections
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import access, accounts, delivery
from .choices import OTHER
from .test_cases import address, enter, signed_in_as
from .test_units import damaged_png
from .models import Account, ChatMessage, Staff, Post, PostStatus, PostType, Claim, FoundReport, Handover, ReportStatus


def photo():
    output = BytesIO()
    Image.new("RGB", (4, 4)).save(output, "PNG")
    return SimpleUploadedFile("test.png", output.getvalue(), "image/png")


@override_settings(LOCAL_VERIFICATION=True, EMAIL_LIVE=False, SMS_LIVE=False,
                   SESSION_ENGINE="django.contrib.sessions.backends.cache")
class WebTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.storage = Path(tmp.name)
        media = self.settings(MEDIA_ROOT=tmp.name)
        media.enable()
        self.addCleanup(media.disable)
        self.details = dict(first_name="ทดสอบ", last_name="ระบบ", email="test@example.org",
                            phone_number="0800000001", password="temporary-pass", confirm="temporary-pass")

    person = None  # whose addresses visit() uses

    def visit(self, name, *args):
        result = self.client.get(address(self.person, name, *args))
        self.assertEqual(result.status_code, 200, (name, result.status_code))
        return result

    def as_user(self, obj):
        self.client.cookies.clear()
        self.person = obj
        enter(self.client, obj)

    def people(self):
        for n in range(2):
            account = Account(first_name="ทดสอบ", last_name="บัญชี", email=f"user{n}@example.org",
                              phone_number=f"081000000{n}", email_verified=True, phone_verified=True)
            account.set_password(None)
            account.save()
        self.owner, self.finder = Account.objects.order_by("pk")
        for n in range(1, 4):
            staff = Staff(first_name="เจ้าหน้าที่", last_name="ทดสอบ", permission_level=n,
                          return_point="ห้องสมุด", email=f"staff{n}@example.org", phone_number=f"082000000{n}")
            staff.set_password(None)
            staff.save()
        self.admin, self.officer, self.poster = Staff.objects.order_by("permission_level")

    def someone_else(self):
        """A member who posted nothing."""
        account = Account(first_name="คนที่สาม", last_name="บัญชี", email="user2@example.org",
                          phone_number="0810000002", email_verified=True, phone_verified=True)
        account.set_password(None)
        account.save()
        return account

    def as_user_keeping_alerts(self, obj):
        """Switch identity without forgetting what this browser has already read."""
        self.person = obj
        enter(self.client, obj)

    def send(self, url, **data):
        result = self.client.post(url, data)
        self.assertEqual(result.status_code, 302, (url, result.context["form"].errors if result.status_code == 200 else result.status_code))
        return result

    @override_settings(SESSION_ENGINE="django.contrib.sessions.backends.file")
    def test_registration_both_channels_and_next(self):
        self.assertContains(self.visit("home"), "ยังไม่มีประกาศ")
        self.assertIn("next=", self.client.get("/posts/new/?type=found").url)
        self.visit("register")
        self.send("/register/", **self.details)
        self.visit("verify")
        state = self.client.session["verification"]
        self.send("/verify/", email=state["link"])
        self.send("/verify/", otp="invalid")
        self.assertFalse(Account.objects.get().phone_verified)
        self.send("/verify/", otp=state["otp"])
        target = self.send("/login/?next=%2Fposts%2Fnew%2F%3Ftype%3Dfound",
                           identifier=self.details["phone_number"], password=self.details["password"])
        self.assertEqual(target.url, "/posts/new/?type=found")
        self.visit("profile")
        self.send("/logout/", logout="yes")
        self.assertNotIn("user", self.client.session)

    def test_first_staff_and_team(self):
        self.visit("setup")
        (self.storage / ".first-staff-key").write_text("test-key")
        self.send("/staff/setup/", key="test-key", return_point="ห้องสมุด", **self.details)
        self.assertEqual(Staff.objects.get().permission_level, 1)
        self.assertEqual(self.client.get("/staff/setup/").status_code, 404)
        self.send("/admin/", identifier=self.details["email"], password=self.details["password"])
        self.person = Staff.objects.get()
        self.visit("team")
        self.visit("staff_new")
        self.details.update(email="other@example.org", phone_number="0800000002")
        self.send("/staff/accounts/new/", permission_level=2, return_point="ห้องสมุด", **self.details)
        other = Staff.objects.get(permission_level=2)
        self.visit("staff_edit", other.pk)
        self.send(reverse("staff_edit", args=[other.pk]), permission_level=3, return_point="สำนักงาน")
        self.assertFalse(Staff.objects.get(pk=other.pk).is_active)
        self.visit("profile")

    def post_data(self, found=False):
        data = dict(item_name="ขวดน้ำ", category_text="ภาชนะใส่น้ำ", color_text="เขียว", place_text="ห้องสมุด",
                    event_date=(timezone.localdate() - timedelta(days=1)).isoformat(), event_time="08:00",
                    public_detail="ฝาเกลียว", private_detail="ลักษณะที่ไม่เผยแพร่")
        if found:
            data["picture"] = photo()
        return data

    def receipt_data(self, when=None, **extra):
        when = timezone.localtime(when)
        return dict(return_point="ห้องสมุด", received_date=when.date().isoformat(),
                    received_time=when.strftime("%H:%M"), confirmed="on") | extra

    def make_post(self, found=False):
        self.as_user(self.finder if found else self.owner)
        self.send("/posts/new/" + ("?type=found" if found else ""), **self.post_data(found))
        post = Post.objects.latest("pk")
        self.visit("own")
        self.assertEqual(self.client.get(reverse("detail", args=[post.pk])).status_code, 404)
        self.as_user(self.officer)
        self.visit("reviews")
        self.visit("review", post.pk)
        url = reverse("review", args=[post.pk])
        if found:
            self.send(url, action="receive", **self.receipt_data())
        self.assertEqual(self.client.post(url, {"action": "approve"}).status_code, 403)
        self.as_user(self.admin)
        self.send(url, action="approve")
        post.refresh_from_db()
        self.assertEqual(post.post_status, PostStatus.PUBLISHED)
        return post

    def test_staff_rights_edit_and_revise(self):
        self.people()
        self.as_user(self.poster)
        for name in ["team", "reviews", "reports", "queue", "handovers", "history"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 403)
        self.visit("new")
        self.send("/admin/posts/new/", **self.post_data(True))
        p = Post.objects.get()
        self.assertEqual(p.author_staff, self.poster)
        self.visit("own")
        self.as_user(self.officer)
        self.send(reverse("review", args=[p.pk]), action="revise", review_note="แก้ไขจุดพบ")
        self.as_user(self.poster)
        self.assertContains(self.visit("edit", p.pk), "แก้ไขจุดพบ")
        self.send(address(self.poster, "edit", p.pk), **self.post_data())
        p.refresh_from_db()
        self.assertEqual(p.post_status, PostStatus.PENDING)

    def approve_and_return(self, claim, lost=None):
        self.as_user(self.officer)
        self.visit("queue")
        url = reverse("inspect", args=[claim.pk])
        self.assertNotContains(self.visit("inspect", claim.pk), 'value="approve"')
        self.assertEqual(self.client.post(url, dict(action="approve", inspection_note="ตรง")).status_code, 403)
        self.send(url, action="hold", inspection_note="ตรง")
        self.as_user(self.admin)
        self.visit("inspect", claim.pk)
        self.send(url, action="approve", inspection_note="ตรง", decision_note="ยืนยัน")
        self.as_user(self.owner)
        self.visit("notifications")
        self.visit("my_claims")
        self.visit("ticket", claim.pk)
        self.as_user(self.finder)
        self.assertEqual(self.client.get(reverse("ticket", args=[claim.pk])).status_code, 404)
        self.as_user(self.officer)
        self.visit("handovers")
        self.visit("deliver", claim.pk)
        self.send(reverse("deliver", args=[claim.pk]), identity="on", delivered="on",
                  handed_at=timezone.localtime().strftime("%Y-%m-%dT%H:%M"), return_point="ห้องสมุด",
                  lost_post=lost.pk if lost else "")
        receipt = Handover.objects.get()
        self.visit("receipt", receipt.pk)
        self.visit("history")
        self.assertFalse(Post.objects.published().exists())

    def test_matching_claim_uploads_and_delivery(self):
        self.people()
        lost = self.make_post()
        found = self.make_post(True)
        self.send("/logout/", logout="yes")
        self.assertNotContains(self.visit("home"), "ลักษณะที่ไม่เผยแพร่")
        self.assertNotContains(self.visit("detail", found.pk), "ลักษณะที่ไม่เผยแพร่")
        self.assertContains(self.client.get("/?q=ขวด&color=เขียว"), "2 รายการ")
        self.visit("picture", found.pk)
        self.as_user(self.owner)
        matches = self.visit("matches")
        self.assertContains(matches, "100/100")
        self.assertContains(matches, "bell unread")
        self.visit("notifications")
        self.assertNotContains(self.visit("matches"), "bell unread")
        self.visit("submit", found.pk)
        self.send(reverse("submit", args=[found.pk]), evidence=photo())
        claim = Claim.objects.get()
        url = reverse("evidence", args=[claim.pk])
        self.assertEqual(self.client.get(url).status_code, 403)
        self.as_user(self.poster)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.as_user(self.officer)
        self.visit("evidence", claim.pk)
        self.approve_and_return(claim, lost)

    def test_direct_reporting_without_found_post(self):
        self.people()
        lost = self.make_post()
        self.visit("report_select")
        self.visit("report_new", lost.pk)
        self.as_user(self.finder)
        self.visit("report_new", lost.pk)
        self.send(reverse("report_new", args=[lost.pk]), found_detail="ไม่ให้เห็นบนเว็บ",
                  found_place="ห้องสมุด", return_point="ห้องสมุด",
                  found_at=(timezone.localtime()-timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"))
        report = FoundReport.objects.get()
        self.as_user(self.owner)
        url = reverse("report_claim", args=[report.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.as_user(self.officer)
        self.visit("reports")
        self.visit("receive", report.pk)
        self.send(reverse("receive", args=[report.pk]), **self.receipt_data())
        self.as_user(self.owner)
        self.assertContains(self.visit("home"), "bell unread")
        self.assertContains(self.visit("notifications"), url)
        self.assertNotContains(self.visit("home"), "bell unread")
        self.visit("report_claim", report.pk)
        self.send(url, private_answer="จุดสังเกตที่ทราบ")
        self.approve_and_return(Claim.objects.get())
        self.assertEqual(FoundReport.objects.get().report_status, ReportStatus.RETURNED)

    def test_otp_expires_after_five_minutes(self):
        self.send("/register/", **self.details)
        state = self.client.session["verification"]
        issued = time()
        with mock.patch("time.time", return_value=issued + 301):
            self.send("/verify/", otp=state["otp"])
            self.send("/verify/", email=state["link"])
        account = Account.objects.get()
        self.assertFalse(account.phone_verified)
        self.assertFalse(account.email_verified)
        self.assertContains(self.visit("verify"), "ขอรหัสใหม่")
        self.send("/verify/", resend="")
        state = self.client.session["verification"]
        with mock.patch("time.time", return_value=time() + 290):
            self.send("/verify/", otp=state["otp"])
        self.assertTrue(Account.objects.get().phone_verified)

    def live(self):
        """Turn on real sending; mail goes to Django's test outbox and SMS to a stand-in."""
        cache.clear()
        self.addCleanup(cache.clear)
        live = self.settings(LOCAL_VERIFICATION=False, EMAIL_LIVE=True, SMS_LIVE=True, DEFAULT_FROM_EMAIL="web@example.org",
                             SMS_API_KEY="key", SMS_API_SECRET="secret", SMS_SENDER="SMS.")
        live.enable()
        self.addCleanup(live.disable)
        patch = mock.patch.object(delivery, "urlopen", side_effect=lambda *a, **k: BytesIO(
            b'{"phone_number_list": [{"number": "66800000001"}]}'))
        self.addCleanup(patch.stop)
        return patch.start()

    def texted_otp(self, sms):
        return search("[0-9]{6}", parse_qs(sms.call_args.args[0].data.decode())["message"][0]).group()

    def emailed_link(self):
        return next(line for line in mail.outbox[-1].body.splitlines() if line.startswith("http"))

    def test_live_channels_send_and_never_show_the_codes(self):
        sms = self.live()
        self.send("/register/?next=%2Fposts%2Fnew%2F", **self.details)
        otp, token = self.texted_otp(sms), self.emailed_link().split("/")[4]
        self.assertEqual(mail.outbox[0].to, [self.details["email"]])
        request = sms.call_args.args[0]
        self.assertEqual((request.full_url, request.get_method()), (delivery.SMS_URL, "POST"))
        self.assertEqual(request.get_header("Authorization"), "Basic a2V5OnNlY3JldA==")
        sent = parse_qs(request.data.decode())
        self.assertEqual((sent["msisdn"], sent["sender"]), ([self.details["phone_number"]], ["SMS."]))
        for secret in (otp, token):  # the session file must not hold them either
            self.assertNotIn(secret, str(dict(self.client.session)))
        self.assertLessEqual(len(sent["message"][0]), 70)
        shown = self.visit("verify")
        self.assertNotContains(shown, otp)
        self.assertNotContains(shown, token)
        self.assertNotContains(shown, "โหมดทดสอบ")
        self.send("/verify/", email="")
        self.assertFalse(Account.objects.get().email_verified)

        link = self.emailed_link()
        self.assertContains(self.client.get(link), self.details["email"])
        self.assertFalse(Account.objects.get().email_verified)  # opening alone is not enough
        self.assertIn("/verify/?next=", self.send(link).url)
        self.assertTrue(Account.objects.get().email_verified)
        self.assertEqual(self.send("/verify/?next=%2Fposts%2Fnew%2F", otp=otp).url,
                         "/login/?next=%2Fposts%2Fnew%2F")

    def test_emailed_link_works_in_another_browser_and_expires(self):
        sms = self.live()
        self.send("/register/", **self.details)
        link, other = self.emailed_link(), Client()
        for bad in (link[:-3] + "x/", "/verify/nonsense/"):
            self.assertContains(other.post(bad), "ลิงก์ไม่ถูกต้องหรือหมดอายุแล้ว")
        with mock.patch("time.time", return_value=time() + 302):
            self.assertContains(other.post(link), "ลิงก์ไม่ถูกต้องหรือหมดอายุแล้ว")
        self.assertFalse(Account.objects.get().email_verified)
        self.send("/verify/", otp=self.texted_otp(sms))
        self.assertEqual(Client(enforce_csrf_checks=True).post(link).status_code, 403)
        self.assertEqual(other.post(link + "?next=https://example.com/").url, "/login/")
        # The first browser moves on by itself once both are verified.
        self.assertRedirects(self.client.get("/verify/"), "/login/")

    def test_sending_is_limited_and_only_for_what_is_missing(self):
        sms = self.live()
        self.send("/register/", **self.details)
        first = self.client.session["verification"]
        self.send("/verify/", resend="")
        self.assertEqual((len(mail.outbox), sms.call_count), (1, 1))
        self.assertEqual(self.client.session["verification"], first)  # the sent code still works
        # Signing in elsewhere cannot get around the wait, nor receive a code to guess.
        other = Client()
        login = dict(identifier=self.details["email"], password=self.details["password"])
        self.assertEqual(other.post("/login/", login).url, "/verify/")
        self.assertEqual(sms.call_count, 1)
        other.post("/verify/", {"otp": ""})
        self.assertFalse(Account.objects.get().phone_verified)
        self.send(self.emailed_link())
        for n in range(6):
            cache.delete(accounts.limit_key("send-wait", self.details["phone_number"]))
            self.send("/verify/", resend="")
        self.assertEqual((len(mail.outbox), sms.call_count), (1, 5))
        self.assertContains(self.visit("verify"), "ขอรหัสครบจำนวนแล้ว")

    def test_public_site_sends_https_links_and_limits_each_visitor(self):
        self.live()
        host = "site.example.ts.net"
        public = self.settings(PUBLIC_HOST=host, ALLOWED_HOSTS=[host], SESSION_COOKIE_SECURE=True,
                               CSRF_COOKIE_SECURE=True, SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"))
        public.enable()
        self.addCleanup(public.disable)

        def visitor(address):
            return Client(enforce_csrf_checks=True, headers={
                "host": host, "x-forwarded-proto": "https", "x-forwarded-for": address})

        def send(client, path, **data):
            token = search('name="csrfmiddlewaretoken" value="([^"]+)', client.get(path).content.decode()).group(1)
            return client.post(path, data | {"csrfmiddlewaretoken": token}, headers={"origin": f"https://{host}"})

        first, second = visitor("203.0.113.1"), visitor("203.0.113.2")
        self.assertEqual(send(first, "/register/", **self.details).url, "/verify/")
        self.assertTrue(self.emailed_link().startswith(f"https://{host}/verify/"))
        admin = Staff(first_name="เจ้าหน้าที่", last_name="ทดสอบ", permission_level=1, return_point="ห้องสมุด",
                      email="staff@example.org", phone_number="0820000001")
        admin.set_password("temporary-pass")
        admin.save()
        self.assertEqual(send(first, "/admin/", identifier=admin.email, password="temporary-pass").status_code, 302)
        for name in ("sessionid", "csrftoken", "staff_sessionid", "staff_csrftoken"):
            cookie = first.cookies[name]
            self.assertTrue(cookie["secure"] and cookie["samesite"] == "Lax", name)
        self.assertTrue(first.cookies["sessionid"]["httponly"] and first.cookies["staff_sessionid"]["httponly"])

        wrong = {"identifier": self.details["email"], "password": "wrong"}
        for n in range(8):
            send(first, "/login/", **wrong)
        self.assertContains(send(first, "/login/", **wrong), "กรุณารอ 5 นาที")
        self.assertNotContains(send(second, "/login/", **wrong), "กรุณารอ 5 นาที")

    def test_failed_sending_is_reported_without_losing_the_account(self):
        sms = self.live()
        sms.side_effect = OSError
        with mock.patch.object(delivery, "send_mail", side_effect=OSError), self.assertLogs("django.server") as logs:
            self.send("/register/", **self.details)
        shown = self.visit("verify")
        self.assertContains(shown, "ส่งอีเมลไม่สำเร็จ")
        self.assertContains(shown, "ส่ง SMS ไม่สำเร็จ")
        self.assertTrue(Account.objects.exists())
        for secret in (self.details["phone_number"], self.texted_otp(sms)):
            self.assertNotIn(secret, "".join(logs.output))
        sms.side_effect = lambda *a, **k: BytesIO(b'{"phone_number_list": [], "bad_phone_number_list": [{}]}')
        with self.assertLogs("django.server"):
            self.assertFalse(delivery.send_otp("0800000001", "123456"))
        for broken in (IncompleteRead(b""), BadStatusLine("x")):
            sms.side_effect = broken
            with self.assertLogs("django.server"):
                self.assertFalse(delivery.send_otp("0800000001", "123456"))
        sms.side_effect = HTTPError(delivery.SMS_URL, 403, "", {}, BytesIO(b'{"error": {"name": "ERROR_USER_TRIAL"}}'))
        with self.assertLogs("django.server") as logs:
            self.assertFalse(delivery.send_otp("0800000001", "123456"))
        self.assertIn("ERROR_USER_TRIAL", logs.output[0])

    def test_error_pages_do_not_reveal_sent_codes(self):
        sms = self.live()
        self.send("/register/", **self.details)
        secrets = [self.texted_otp(sms), self.emailed_link().split("/")[4], "a2V5OnNlY3JldA=="]
        self.client.raise_request_exception = False
        # Input that used to crash the comparison is now just a wrong code.
        form = '--b\r\nContent-Disposition: form-data; name="otp"\r\n\r\n\\ud800\r\n--b--\r\n'
        odd = self.client.generic("POST", "/verify/", form, "multipart/form-data; boundary=b; charset=unicode_escape")
        self.assertEqual(odd.status_code, 302)
        self.assertEqual(self.client.post("/verify/?next=/" + "x" * 20000, {"otp": "1"}).status_code, 302)
        for field in ("email", "phone_number"):
            cache.delete(accounts.limit_key("send-wait", self.details[field]))
        with self.settings(DEBUG=True), self.assertLogs("django.request"):
            with mock.patch("lost_found.accounts.page", side_effect=RuntimeError("page")):
                crash = self.client.get("/verify/")
            sms.side_effect = RuntimeError("sms")  # fails where the key and the code are local variables
            crash_sending = self.client.post("/verify/", {"resend": ""})
        secrets.append(self.texted_otp(sms))
        for result in (crash, crash_sending):
            self.assertEqual(result.status_code, 500)
            self.assertIn(b"RuntimeError", result.content)
            for secret in secrets:
                self.assertNotIn(secret.encode(), result.content)

    def ask_reset(self, email="user0@example.org", client=None):
        result = (client or Client()).post("/password/forgot/", {"email": email})
        self.assertContains(result, "ถ้าอีเมลนี้มีบัญชีอยู่")
        return result

    def test_forgotten_password_is_replaced_and_other_devices_are_signed_out(self):
        self.people()
        self.owner.set_password("old-password")
        self.owner.save()
        self.live()
        old = {"identifier": self.owner.email, "password": "old-password"}
        self.assertContains(self.visit("login"), "ลืมรหัสผ่าน?")
        self.assertNotContains(self.visit("staff_login"), "ลืมรหัสผ่าน?")
        phone, thief = Client(), Client()
        self.assertEqual(phone.post("/login/", old).status_code, 302)
        for n in range(8):
            thief.post("/login/", old | {"password": "wrong"})

        self.ask_reset()
        self.assertEqual(mail.outbox[0].to, [self.owner.email])
        link = self.emailed_link()
        new = {"password": "new-password", "confirm": "new-password"}
        self.assertEqual(Client(enforce_csrf_checks=True).post(link, new).status_code, 403)
        for bad in (new | {"confirm": "other"}, {"password": "short", "confirm": "short"}, {}):
            self.assertEqual(self.client.post(link, bad).status_code, 200)
        self.assertEqual(phone.get("/profile/").status_code, 200)  # nothing changed yet
        self.assertRedirects(self.client.post(link, new), "/login/")
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.check_password("new-password"))

        self.assertRedirects(phone.get("/profile/"), "/login/?next=%2Fprofile%2F")
        for method in (self.client.get, self.client.post):  # a link works once
            self.assertContains(method(link, new | {"password": "again-again", "confirm": "again-again"}), "ถูกใช้ไปแล้ว")
        self.assertEqual(Client().post("/login/", old).status_code, 200)
        # The new password also ends the wait after too many wrong ones.
        self.assertEqual(self.client.post("/login/", old | {"password": "new-password"}).status_code, 302)

    def test_reset_link_expires_and_cannot_be_forged(self):
        self.people()
        self.live()
        self.ask_reset()
        link = self.emailed_link()
        new = {"password": "new-password", "confirm": "new-password"}
        self.ask_reset("user1@example.org")
        other = self.emailed_link()
        verify = signing.dumps([self.owner.pk, self.owner.email, "x"], salt="verify-email")
        for bad in (link[:-3] + "x/", "/password/reset/nonsense/", f"/password/reset/{verify}/"):
            self.assertContains(self.client.post(bad, new), "ลิงก์ไม่ถูกต้อง")
        with mock.patch("time.time", return_value=time() + 302):
            self.assertContains(self.client.post(link, new), "ลิงก์ไม่ถูกต้อง")
        self.send(other, **new)  # each link only changes its own account
        self.owner.refresh_from_db()
        self.finder.refresh_from_db()
        self.assertFalse(self.owner.check_password("new-password"))
        self.assertTrue(self.finder.check_password("new-password"))

    def test_asking_for_a_reset_reveals_nothing_and_is_limited(self):
        self.people()
        self.live()
        page = [self.ask_reset(email).content for email in (self.owner.email, "nobody@example.org", self.admin.email)]
        self.assertEqual(page[0], page[1])
        self.assertEqual(page[0], page[2])  # staff accounts have no reset by email
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self.ask_reset().content, page[0])  # within a minute: nothing more is sent
        self.assertEqual(len(mail.outbox), 1)
        for n in range(6):
            cache.delete(accounts.limit_key("reset-wait", self.owner.email))
            self.ask_reset()
        self.assertEqual(len(mail.outbox), 5)
        with mock.patch.object(delivery, "send_mail", side_effect=OSError), self.assertLogs("django.server") as logs:
            self.ask_reset(self.finder.email)
        self.assertNotIn(self.finder.email, "".join(logs.output))
        for n in range(30):
            last = Client().post("/password/forgot/", {"email": "nobody@example.org"})
        self.assertContains(last, "ขอลิงก์ครบจำนวนแล้ว")

    def test_reset_link_is_shown_only_in_local_test_mode(self):
        self.people()
        shown = self.ask_reset()
        self.assertContains(shown, "โหมดทดสอบในเครื่อง")
        self.assertContains(self.client.get(shown.context["link"]), "บันทึกรหัสผ่านใหม่")
        with self.settings(LOCAL_VERIFICATION=False):
            refused = self.client.post("/password/forgot/", {"email": self.owner.email})
        self.assertContains(refused, "ยังไม่ได้ตั้งค่าบริการส่งอีเมล")
        self.as_user(self.owner)
        self.assertRedirects(self.client.get("/password/forgot/"), "/profile/")

    def test_wrong_codes_count_even_with_an_old_session(self):
        self.send("/register/", **self.details)
        state = self.client.session["verification"]
        for n in range(5):
            self.send("/verify/", otp="wrong")
            session = self.client.session  # a parallel request would write back what it read
            session["verification"] = state
            session.save()
        self.send("/verify/", otp=state["otp"])
        self.assertFalse(Account.objects.get().phone_verified)

    def test_registration_needs_a_way_to_verify(self):
        with self.settings(LOCAL_VERIFICATION=False, EMAIL_LIVE=True, SMS_LIVE=False):
            self.assertEqual(self.client.post("/register/", self.details).status_code, 200)
        self.assertFalse(Account.objects.exists())
        with self.settings(EMAIL_LIVE=True):  # email is sent, the OTP is still simulated
            self.send("/register/", **self.details)
            state, shown = self.client.session["verification"], self.visit("verify")
        self.assertContains(shown, state["otp"])
        self.assertEqual(state["link"], "")
        self.assertNotContains(shown, "name=\"email\"")

    def test_lists_keep_both_sides_matching_and_allow_typing(self):
        self.people()
        self.as_user(self.owner)
        self.assertContains(self.visit("new"), "โรงอาหาร")
        bad = self.client.post("/posts/new/", self.post_data() | {"category_text": "คำที่ไม่มีในรายการ"})
        self.assertIn("category_text", bad.context["form"].errors)
        for blank in ("", "   "):
            empty = self.client.post("/posts/new/", self.post_data() | {"color_text": OTHER, "color_other": blank})
            self.assertIn("color_other", empty.context["form"].errors)
        self.assertFalse(Post.objects.exists())
        self.send("/posts/new/", **(self.post_data() | {
            "color_text": OTHER, "color_other": " สีน้ำเงิน ", "place_text": OTHER, "place_other": "ตึก  9",
        }))
        post = Post.objects.get()
        # A typed listed value takes the listed spelling; anything else is kept, tidied.
        self.assertEqual((post.color_text, post.place_text), ("น้ำเงิน", "ตึก 9"))
        form = self.visit("edit", post.pk).context["form"]
        self.assertEqual((form["place_text"].value(), form["place_other"].value()), (OTHER, "ตึก 9"))
        self.assertEqual(form["color_text"].value(), "น้ำเงิน")
        self.send("/posts/new/", **(self.post_data() | {
            "color_text": "น้ำเงิน", "place_text": OTHER, "place_other": "ตึก 9"}))
        self.assertEqual(Post.objects.count(), 1)  # the same post again

    def assert_only_other_error(self, url, name, other, value):
        result = self.client.post(url, self.post_data() | {name: OTHER, other: value})
        self.assertEqual(result.status_code, 200)
        form = result.context["form"]
        self.assertEqual(list(form.errors), [other])
        self.assertEqual(len(form.errors[other]), 1)
        self.assertEqual(form[name].value(), OTHER)
        self.assertContains(result, f'value="{OTHER}" selected')
        return form.errors[other][0]

    def test_typing_another_value_reports_one_error_on_its_box(self):
        self.people()
        self.as_user(self.owner)
        boxes = [("category_text", "category_other", 80), ("color_text", "color_other", 60),
                 ("place_text", "place_other", 200)]
        for name, other, limit in boxes:
            for blank in ("", "   "):
                with self.subTest(box=other, value=blank):
                    error = self.assert_only_other_error("/posts/new/", name, other, blank)
                    self.assertEqual(error, "กรุณาระบุ หรือเลือกจากรายการ")
            with self.subTest(box=other, value="too long"):
                self.assert_only_other_error("/posts/new/", name, other, "ก" * (limit + 1))
        self.assertFalse(Post.objects.exists())
        # A rejected edit leaves the stored row alone.
        self.send("/posts/new/", **self.post_data())
        post = Post.objects.get()
        stored = Post.objects.values().get()
        for name, other, limit in boxes:
            for value in ("", "ก" * (limit + 1)):
                self.assert_only_other_error(reverse("edit", args=[post.pk]), name, other, value)
        self.assertEqual(Post.objects.values().get(), stored)

    def test_chat_between_member_and_shared_inbox(self):
        self.people()
        self.assertEqual(self.client.get("/chat/").status_code, 302)
        self.as_user(self.officer)
        self.assertEqual(self.client.get(reverse("chat_reply", args=[self.owner.pk])).status_code, 404)
        self.assertRedirects(self.client.get("/chat/"), "/login/?next=%2Fchat%2F")
        self.as_user(self.owner)
        self.visit("chat")
        for body in ("", "   ", "ก" * 1001):
            self.assertEqual(self.client.post("/chat/", {"body": body}).status_code, 200)
        self.assertFalse(ChatMessage.objects.exists())
        self.send("/chat/", body="<b>ขอถาม</b>", user=self.finder.pk, staff=self.admin.pk)
        self.send("/chat/", body="<b>ขอถาม</b>")  # repeated click
        message = ChatMessage.objects.get()
        self.assertEqual((message.user, message.staff, message.read_at), (self.owner, None, None))

        url = reverse("chat_reply", args=[self.owner.pk])
        for outsider, code in ((self.finder, 302), (self.poster, 403)):  # a member is asked for a staff sign-in
            self.as_user(outsider)
            self.assertEqual(self.client.get("/staff/chats/").status_code, code)
            self.assertEqual(self.client.get(url).status_code, code)
            self.assertEqual(self.client.post(url, {"body": "x"}).status_code, code)
        self.as_user(self.finder)
        self.assertNotContains(self.visit("chat"), "ขอถาม")

        self.as_user(self.officer)
        inbox = self.visit("chats")
        self.assertContains(inbox, "ยังไม่ได้อ่าน 1")
        self.assertNotContains(inbox, "แอดมิน: ")
        self.assertContains(self.visit("reviews"), 'data-page="chats" class="unread"')
        self.assertContains(self.visit("chat_reply", self.owner.pk), "&lt;b&gt;ขอถาม&lt;/b&gt;")
        inbox = self.visit("chats")
        self.assertNotContains(inbox, "ยังไม่ได้อ่าน")
        self.assertContains(inbox, "อ่านแล้ว")
        self.send(url, body="สอบถามได้เลย")
        self.assertContains(self.visit("chats"), "แอดมิน: สอบถามได้เลย")
        self.assertContains(self.visit("chat_reply", self.owner.pk), "<strong>แอดมิน</strong>")  # UI-38: no staff name
        self.assertEqual(ChatMessage.objects.latest("pk").staff, self.officer)

        self.as_user(self.finder)
        self.assertNotContains(self.visit("home"), "bell unread")
        self.as_user(self.owner)
        self.assertContains(self.visit("notifications"), "แอดมินตอบแชตของคุณ 1 ข้อความ")
        self.assertContains(self.visit("home"), "bell unread")  # until the chat is opened
        reply = self.visit("chat")
        self.assertContains(reply, "สอบถามได้เลย")
        self.assertNotContains(reply, self.officer.first_name)
        self.assertNotContains(self.visit("home"), "bell unread")
        self.send("/chat/", body="ครับ")
        ChatMessage.objects.filter(body="ครับ").update(sent_at=timezone.now() - timedelta(minutes=1))
        self.send("/chat/", body="ครับ")  # the same words later are a new message
        self.assertEqual(ChatMessage.objects.filter(body="ครับ").count(), 2)

    def test_chat_rejects_unverified_members_and_suspended_staff(self):
        self.people()
        ChatMessage.objects.create(user=self.owner, body="ขอถาม")
        reply = reverse("chat_reply", args=[self.owner.pk])

        def refused(person, login, urls):
            for url in urls:
                # The inbox only accepts GET.
                for method in (self.client.get,) if url == "/staff/chats/" else (self.client.get, self.client.post):
                    with self.subTest(person=person.email, url=url, method=method.__name__):
                        self.as_user(person)  # the refusal also drops the session
                        result = method(url, {"body": "ห้ามบันทึก"} if method == self.client.post else {})
                        self.assertEqual(result.status_code, 302)
                        self.assertTrue(result.url.startswith(reverse(login) + "?next="), result.url)
                        self.assertEqual(signed_in_as(self.client), {})

        for flag in ("email_verified", "phone_verified"):
            Account.objects.filter(pk=self.owner.pk).update(email_verified=True, phone_verified=True)
            Account.objects.filter(pk=self.owner.pk).update(**{flag: False})
            refused(self.owner, "login", ["/chat/"])
        for staff in (self.admin, self.officer):
            Staff.objects.filter(pk=staff.pk).update(is_active=False)
            refused(staff, "staff_login", ["/staff/chats/", reply])
        message = ChatMessage.objects.get()
        self.assertEqual((message.body, message.read_at), ("ขอถาม", None))

    def test_long_chat_shows_only_the_latest_messages(self):
        self.people()
        for n in range(201):
            ChatMessage.objects.create(user=self.owner, body=f"ลำดับ-{n:03}")
        for person, url in ((self.owner, "/chat/"), (self.officer, reverse("chat_reply", args=[self.owner.pk]))):
            with self.subTest(person=person.email):
                self.as_user(person)
                result = self.client.get(url)
                self.assertContains(result, "แสดง 200 ข้อความล่าสุด")
                self.assertEqual([row.body for row in result.context["rows"]],
                                 [f"ลำดับ-{n:03}" for n in range(1, 201)])
                self.assertContains(result, "ลำดับ-001")
                self.assertContains(result, "ลำดับ-200")
                self.assertNotContains(result, "ลำดับ-000")

    def test_otp_succeeds_only_once(self):
        self.send("/register/", **self.details)
        state = self.client.session["verification"]
        self.send("/verify/", otp=state["otp"])
        with mock.patch.object(Account, "save") as save:
            result = self.client.post("/verify/", {"otp": state["otp"]}, follow=True)
        save.assert_not_called()
        self.assertContains(result, "รหัส OTP ใช้ซ้ำไม่ได้")
        self.send("/verify/", email=state["link"])  # the other channel still completes
        account = Account.objects.get()
        self.assertTrue(account.email_verified and account.phone_verified)

    def test_event_time_cannot_be_in_the_future(self):
        self.people()
        noon = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
        today = noon.date().isoformat()
        for found, url in ((False, "/posts/new/"), (True, "/posts/new/?type=found")):
            self.as_user(self.finder)
            with mock.patch("django.utils.timezone.now", return_value=noon):
                data = self.post_data(found) | {"event_date": today, "event_time": "12:01"}
                result = self.client.post(url, data)
                self.assertContains(result, "เวลาต้องไม่อยู่ในอนาคต")
                self.assertFalse(Post.objects.filter(post_type=PostType.FOUND if found else PostType.LOST).exists())
                self.send(url, **(self.post_data(found) | {"event_date": today, "event_time": "12:00"}))
        self.assertEqual(Post.objects.count(), 2)

    def test_find_time_cannot_be_moved_after_the_receipt(self):
        self.people()
        self.as_user(self.finder)
        self.send("/posts/new/?type=found", **self.post_data(True))
        post = Post.objects.get()
        found_at = timezone.make_aware(datetime.combine(post.event_date, post.event_time))
        review = reverse("review", args=[post.pk])
        self.as_user(self.officer)
        self.send(review, action="receive", **self.receipt_data(found_at + timedelta(hours=1)))
        self.send(review, action="revise", review_note="แก้เวลา")
        self.as_user(self.finder)
        edit = reverse("edit", args=[post.pk])
        result = self.client.post(edit, self.post_data() | {"event_time": "09:01"})
        self.assertContains(result, "เวลาที่พบต้องไม่หลังเวลารับฝาก")
        self.send(edit, **(self.post_data() | {"event_time": "09:00"}))

    def test_receipt_error_uses_the_buddhist_year(self):
        self.people()
        self.as_user(self.finder)
        self.send("/posts/new/?type=found", **self.post_data(True))
        post = Post.objects.get()
        found_at = timezone.make_aware(datetime.combine(post.event_date, post.event_time))
        self.as_user(self.officer)
        result = self.client.post(reverse("review", args=[post.pk]),
                                  self.receipt_data(found_at - timedelta(minutes=1)) | {"action": "receive"})
        error = result.context["receipt_form"].errors["received_time"][0]
        self.assertIn(f"{post.event_date.year + 543} · 08.00 น.", error)
        self.assertNotIn(str(post.event_date.year), error)

    @override_settings(SESSION_ENGINE="django.contrib.sessions.backends.file")
    def test_session_ends_after_thirty_idle_minutes(self):
        self.people()
        self.as_user(self.owner)

        def idle(minutes):
            # Age the server-side session file as if nothing had touched it.
            path = Path(SessionStore(self.client.session.session_key)._key_to_file())
            stamp = path.stat().st_mtime - minutes * 60
            utime(path, (stamp, stamp))

        self.visit("profile")
        for _ in range(3):
            idle(20)
            self.visit("profile")
        idle(31)
        self.assertEqual(self.client.get(reverse("profile")).status_code, 302)

    def test_rejection_reason_is_shown_only_to_its_claimant(self):
        self.people()
        found, winner = self.make_post(True), self.someone_else()
        claims = {}
        for account in (self.owner, winner):
            self.as_user(account)
            self.send(reverse("submit", args=[found.pk]), private_answer="หลักฐานของฉัน")
            claims[account] = Claim.objects.get(claimant=account)
        self.as_user(self.admin)
        self.assertContains(self.visit("inspect", claims[self.owner].pk), "ผู้ยื่นจะเห็นเหตุผลนี้")
        for account, reason, action in ((self.owner, "<b>สีฝาไม่ตรง</b>", "reject"),
                                        (winner, "เหตุผลของคำขอที่อนุมัติ", "approve")):
            self.send(reverse("inspect", args=[claims[account].pk]), action=action,
                      inspection_note="บันทึกตรวจภายใน", decision_note=reason)
        self.as_user(self.owner)
        for name in ("my_claims", "notifications"):
            result = self.visit(name)
            self.assertContains(result, "&lt;b&gt;สีฝาไม่ตรง&lt;/b&gt;")
            self.assertNotContains(result, "บันทึกตรวจภายใน")
            self.assertNotContains(result, "เหตุผลของคำขอที่อนุมัติ")
        self.as_user(winner)
        for name in ("my_claims", "notifications"):
            result = self.visit(name)
            self.assertNotContains(result, "สีฝาไม่ตรง")
            self.assertNotContains(result, "บันทึกตรวจภายใน")
            self.assertNotContains(result, "เหตุผลของคำขอที่อนุมัติ")

    def test_post_review_results_reach_the_poster(self):
        self.people()
        for account in (self.owner, self.finder):
            self.as_user(account)
            self.send("/posts/new/", **self.post_data())
        mine, other = Post.objects.order_by("pk")
        self.as_user(self.owner)
        self.assertNotContains(self.visit("home"), "bell unread")
        self.visit("notifications")

        self.as_user_keeping_alerts(self.officer)
        self.send(reverse("review", args=[mine.pk]), action="revise", review_note="ระบุจุดที่ทำหาย")
        self.as_user_keeping_alerts(self.owner)
        self.assertContains(self.visit("home"), "bell unread")
        result = self.visit("notifications")
        self.assertContains(result, "ผลตรวจประกาศ")
        self.assertContains(result, "ระบุจุดที่ทำหาย")
        self.assertContains(result, reverse("edit", args=[mine.pk]))
        self.assertNotContains(self.visit("home"), "bell unread")
        self.as_user(self.finder)
        self.assertNotContains(self.visit("notifications"), "ระบุจุดที่ทำหาย")

        self.as_user(self.owner)
        self.send(reverse("edit", args=[mine.pk]), **self.post_data())
        self.visit("notifications")
        self.as_user_keeping_alerts(self.admin)
        self.send(reverse("review", args=[mine.pk]), action="approve", review_note="บันทึกภายในตอนอนุมัติ")
        self.as_user_keeping_alerts(self.owner)
        self.assertContains(self.visit("home"), "bell unread")
        result = self.visit("notifications")
        self.assertContains(result, reverse("detail", args=[mine.pk]))
        self.assertContains(result, "เผยแพร่แล้ว")
        self.assertNotContains(result, "บันทึกภายในตอนอนุมัติ")
        self.assertNotContains(result, reverse("detail", args=[other.pk]))
        self.assertNotContains(self.visit("home"), "bell unread")

    def test_lost_post_requires_a_time_but_old_rows_still_open(self):
        self.people()
        self.as_user(self.owner)
        data = self.post_data() | {"event_time": ""}
        result = self.client.post("/posts/new/", data)
        self.assertEqual(result.status_code, 200)
        self.assertIn("event_time", result.context["form"].errors)
        self.assertFalse(Post.objects.exists())

        old = Post.objects.create(
            post_type=PostType.LOST, author_user=self.owner, item_name="ร่มเก่า", category_text="ร่ม",
            color_text="ดำ", place_text="ลานจอดรถ", event_date=timezone.localdate(), public_detail="ด้ามงอ",
        )
        self.visit("own")
        self.visit("edit", old.pk)
        url = reverse("edit", args=[old.pk])
        result = self.client.post(url, data)
        self.assertIn("event_time", result.context["form"].errors)
        self.send(url, **self.post_data())
        old.refresh_from_db()
        self.assertIsNotNone(old.event_time)

        Post.objects.filter(pk=old.pk).update(event_time=None)  # as stored before this rule
        old.refresh_from_db()
        old.post_status, old.reviewed_by_staff, old.reviewed_at = PostStatus.PUBLISHED, self.admin, timezone.now()
        old.save()
        name = self.post_data()["item_name"]  # the edit above renamed it
        self.assertContains(self.visit("detail", old.pk), name)
        self.assertContains(self.visit("home"), name)

    def assert_receipt_rejected(self, url, found_at, **extra):
        cases = {
            "confirmed": self.receipt_data(confirmed=""),
            "received_time": self.receipt_data(timezone.now() + timedelta(minutes=2)),
            "return_point": self.receipt_data(return_point="ก" * 121),
            "received_date": self.receipt_data(received_date=""),
        }
        cases["before"] = self.receipt_data(found_at - timedelta(minutes=1))
        for name, data in cases.items():
            with self.subTest(name):
                result = self.client.post(url, data | extra)
                self.assertEqual(result.status_code, 200)
                field = "received_time" if name == "before" else name
                self.assertIn(field, result.context["receipt_form"].errors)

    def test_found_post_receipt_is_checked_on_the_server(self):
        self.people()
        self.as_user(self.finder)
        self.send("/posts/new/?type=found", **self.post_data(True))
        post = Post.objects.get()
        url = reverse("review", args=[post.pk])
        self.as_user(self.poster)
        self.assertEqual(self.client.post(url, self.receipt_data() | {"action": "receive"}).status_code, 403)
        self.as_user(self.officer)
        page = self.visit("review", post.pk)
        self.assertContains(page, "ได้รับของจริงและตรวจแล้วว่าตรงกับประกาศ")
        form = page.context["receipt_form"]
        self.assertEqual(form["return_point"].value(), self.officer.return_point)
        self.assertEqual(form["received_date"].value(), timezone.localdate())
        found_at = timezone.make_aware(datetime.combine(post.event_date, post.event_time))
        self.assert_receipt_rejected(url, found_at, action="receive")
        post.refresh_from_db()
        self.assertEqual((post.received_at, post.received_by_staff, post.return_point), (None, None, None))

        when = found_at + timedelta(hours=1)
        self.send(url, action="receive", **self.receipt_data(when, return_point="สำนักงาน"))
        post.refresh_from_db()
        self.assertEqual((post.received_at, post.received_by_staff, post.return_point),
                         (when, self.officer, "สำนักงาน"))
        self.send(url, action="receive", **self.receipt_data())  # already received
        post.refresh_from_db()
        self.assertEqual(post.received_at, when)

    def make_report(self, lost, found_at):
        return FoundReport.objects.create(
            lost_post=lost, reporter_user=self.finder, found_detail="พบใต้โต๊ะ", found_place="ห้องสมุด",
            found_at=found_at, return_point="ห้องสมุด",
        )

    def test_report_receipt_is_checked_and_backdating_still_alerts_the_owner(self):
        self.people()
        lost = self.make_post()
        # Seconds in the stored find time, as an exact clock reading would have.
        found_at = (timezone.now() - timedelta(hours=2)).replace(second=30)
        report = self.make_report(lost, found_at)
        url = reverse("receive", args=[report.pk])
        self.as_user(self.owner)
        self.visit("notifications")
        self.assertNotContains(self.visit("home"), "bell unread")

        self.as_user_keeping_alerts(self.officer)
        page = self.visit("receive", report.pk)
        self.assertContains(page, "ตรวจว่าของจริงตรงกับรายการแจ้งพบแล้ว")
        self.assertContains(page, "เจ้าหน้าที่ ทดสอบ")
        self.assert_receipt_rejected(url, found_at)
        report.refresh_from_db()
        self.assertEqual((report.report_status, report.received_at), (ReportStatus.PENDING, None))
        self.as_user_keeping_alerts(self.owner)
        self.assertNotContains(self.visit("home"), "bell unread")

        # Same minute as the find, and earlier than the owner's last visit.
        self.as_user_keeping_alerts(self.officer)
        self.send(url, **self.receipt_data(found_at))
        report.refresh_from_db()
        self.assertEqual(report.report_status, ReportStatus.RECEIVED)
        self.assertEqual(report.received_at, found_at)
        self.as_user_keeping_alerts(self.owner)
        self.assertContains(self.visit("home"), "bell unread")
        self.assertContains(self.visit("notifications"), reverse("report_claim", args=[report.pk]))
        self.assertNotContains(self.visit("home"), "bell unread")

    def test_receipt_page_names_the_reporter(self):
        self.people()
        lost = self.make_post()
        Account.objects.filter(pk=self.finder.pk).update(first_name="สมหญิง", last_name="ผู้พบ")
        Staff.objects.filter(pk=self.admin.pk).update(first_name="อรยา", last_name="บันทึกแทน")
        common = dict(lost_post=lost, found_detail="ฝาเกลียว", found_place="ห้องสมุด",
                      found_at=timezone.now(), return_point="ห้องสมุด")
        own = FoundReport.objects.create(reporter_user=self.finder, **common)
        named = FoundReport.objects.create(recorded_by_staff=self.admin, reporter_name="คุณต้น", **common)
        unknown = FoundReport.objects.create(recorded_by_staff=self.admin, reporter_name="", **common)
        self.as_user(self.officer)
        page = self.visit("receive", own.pk)
        self.assertContains(page, "สมหญิง ผู้พบ")
        self.assertNotContains(page, "ไม่ทราบชื่อ")
        page = self.visit("receive", named.pk)
        self.assertContains(page, "คุณต้น")
        self.assertContains(page, "อรยา บันทึกแทน")
        page = self.visit("receive", unknown.pk)
        self.assertContains(page, "ไม่ทราบชื่อ")
        self.assertContains(page, "อรยา บันทึกแทน")
        self.as_user(self.poster)
        self.assertEqual(self.client.get(reverse("receive", args=[own.pk])).status_code, 403)

    def stored_files(self):
        return sorted(p.name for p in self.storage.rglob("*.jpg"))

    def test_resending_a_post_saves_it_once(self):
        self.people()
        for account, found, url in ((self.owner, False, "/posts/new/"),
                                    (self.finder, True, "/posts/new/?type=found"),
                                    (self.poster, True, "/admin/posts/new/")):
            with self.subTest(account=account.email):
                self.as_user(account)
                before = Post.objects.count()
                self.send(url, **self.post_data(found))
                files = self.stored_files()
                self.assertEqual(self.send(url, **self.post_data(found)).url, address(account, "own"))
                self.assertContains(self.visit("own"), "ไม่ได้บันทึกซ้ำ")
                self.assertEqual(Post.objects.count(), before + 1)
                self.assertEqual(self.stored_files(), files)

        self.as_user(self.owner)
        first = Post.objects.get(author_user=self.owner)
        # Any difference is a new item, including only a Thai tone mark.
        for change in ({"item_name": "เสือ"}, {"item_name": "เสื้อ"}, {"private_detail": "อีกชิ้น"},
                       {"event_time": "09:00"}):
            before = Post.objects.count()
            self.send("/posts/new/", **(self.post_data() | change))
            self.assertEqual(Post.objects.count(), before + 1, change)
        # Editing an existing post is not treated as a repeat.
        self.send(reverse("edit", args=[first.pk]), **self.post_data())
        first.refresh_from_db()
        self.assertEqual(first.item_name, "ขวดน้ำ")
        # Once the earlier one is no longer waiting for review, the same content is accepted.
        first.post_status, first.reviewed_by_staff, first.reviewed_at = PostStatus.PUBLISHED, self.admin, timezone.now()
        first.save()
        before = Post.objects.count()
        self.send("/posts/new/", **self.post_data())
        self.assertEqual(Post.objects.count(), before + 1)

    def report_data(self, **extra):
        found_at = timezone.localtime() - timedelta(hours=1)
        return dict(found_detail="ฝาเกลียว", found_place="ห้องสมุด", return_point="ห้องสมุด",
                    found_at=found_at.strftime("%Y-%m-%dT%H:%M")) | extra

    def test_resending_a_report_saves_it_once(self):
        self.people()
        lost = self.make_post()
        for person, extra in ((self.finder, {}), (self.officer, {"reporter_name": "คุณต้น"}),
                              (self.admin, {"reporter_name": ""})):
            with self.subTest(person=person.email):
                self.as_user(person)
                url = address(person, "report_new", lost.pk)
                before = FoundReport.objects.count()
                data = self.report_data(**extra)
                first = self.send(url, **data)
                self.assertEqual(self.send(url, **data).url, first.url)
                self.assertEqual(FoundReport.objects.count(), before + 1)
                self.send(url, **(data | {"found_detail": "มีสติกเกอร์"}))
                self.assertEqual(FoundReport.objects.count(), before + 2)

    def test_resending_a_claim_saves_it_once_and_others_are_accepted(self):
        self.people()
        found = self.make_post(True)
        url = reverse("submit", args=[found.pk])
        self.as_user(self.owner)
        self.send(url, evidence=photo())
        files = self.stored_files()
        self.assertEqual(self.send(url, evidence=photo()).url, reverse("my_claims"))
        self.assertEqual(Claim.objects.count(), 1)
        self.assertEqual(self.stored_files(), files)
        self.as_user(self.someone_else())
        self.send(url, private_answer="ของฉันเอง")
        self.assertEqual(Claim.objects.count(), 2)

    # ---- Decided by the team on 30 Dec 2026 ----
    def test_the_author_cannot_claim_the_item_they_found(self):
        """The button was hidden, but the address still worked."""
        self.people()
        found = self.make_post(True)
        self.assertEqual(found.author_user, self.finder)
        url, shown = reverse("submit", args=[found.pk]), reverse("detail", args=[found.pk])
        self.as_user(self.finder)
        self.assertRedirects(self.client.get(url), shown)
        result = self.client.post(url, {"private_answer": "ของฉัน", "evidence": photo()}, follow=True)
        self.assertRedirects(result, shown)
        self.assertContains(result, "ขอรับคืนสิ่งของที่คุณลงประกาศเองไม่ได้")
        self.assertFalse(Claim.objects.exists())
        self.as_user(self.owner)  # everyone else still can
        self.send(url, private_answer="มีสติกเกอร์")
        self.assertEqual(Claim.objects.get().claimant, self.owner)

    def test_staff_sign_out_to_the_staff_sign_in_page(self):
        """UC1.6. Members still go to the home page."""
        self.people()
        for person, target in ((self.admin, "staff_login"), (self.poster, "staff_login"), (self.owner, "home")):
            with self.subTest(person=person.pk, target=target):
                self.as_user(person)
                shown = self.visit("profile").content.decode()
                action = search(r'<form action="([^"]*/logout/)"', shown).group(1)
                self.assertRedirects(self.client.post(action), reverse(target))
                self.assertEqual(signed_in_as(self.client), {})
                # The same button after the session ended while the page was open.
                self.assertRedirects(self.client.post(action), reverse(target))

    def test_member_and_staff_sign_in_are_separate(self):
        self.people()
        for account in (self.owner, self.admin):
            account.set_password("temporary-pass")
            account.save()
        self.assertEqual(reverse("staff_login"), "/admin/")
        self.assertRedirects(self.client.get("/admin"), "/admin/", status_code=301)
        self.assertEqual(self.client.get("/staff/login/").status_code, 404)
        for name in ("home", "login", "register", "forgot_password"):  # no way in from the public pages
            with self.subTest(page=name):
                shown = self.visit(name)
                self.assertNotContains(shown, 'href="/admin')
                self.assertNotContains(shown, "เจ้าหน้าที่</a>")
        shown = self.visit("staff_login")
        self.assertContains(shown, "<h1>เข้าสู่ระบบเจ้าหน้าที่</h1>")
        self.assertNotContains(shown, "เข้าสู่ระบบผู้ใช้ทั่วไป")
        # Each form accepts only its own kind of account.
        for url, right, wrong in (("/login/", self.owner, self.admin), ("/admin/", self.admin, self.owner)):
            with self.subTest(url=url):
                self.client = Client()
                data = {"password": "temporary-pass"}
                self.assertEqual(self.client.post(url, data | {"identifier": wrong.email}).status_code, 200)
                self.assertEqual(signed_in_as(self.client), {})
                self.send(url, identifier=right.email, **data)
        self.assertEqual(signed_in_as(self.client), {"staff": self.admin.pk})
        self.client = Client()  # a staff page still leads to the staff sign-in and back
        self.assertRedirects(self.client.get("/staff/posts/"), "/admin/?next=%2Fstaff%2Fposts%2F")

    def both_signed_in(self, client):
        self.people()
        for account in (self.owner, self.poster):
            account.set_password("temporary-pass")
            account.save()
        for url, account in (("/admin/", self.poster), ("/login/", self.owner)):
            result = client.post(url, {"identifier": account.email, "password": "temporary-pass"})
            self.assertEqual(result.status_code, 302)
        self.assertEqual(signed_in_as(client), {"user": self.owner.pk, "staff": self.poster.pk})

    def test_one_browser_is_member_and_staff_at_once(self):
        """UC1.3 to UC1.6: each side has its own person, menu, messages and sign-out."""
        self.both_signed_in(self.client)
        for url, mine, other in (("/", self.owner, self.poster), ("/profile/", self.owner, self.poster),
                                 ("/admin/profile/", self.poster, self.owner)):
            with self.subTest(url=url):
                context = self.client.get(url).context
                self.assertEqual(context["person"], mine)
                self.assertNotEqual(type(context["person"]), type(other))
        # Links and redirects stay on their own side, and each post belongs to the side it came from.
        shown = self.client.get("/admin/posts/mine/")
        self.assertContains(shown, 'href="/admin/posts/new/"')
        self.assertNotContains(shown, 'href="/posts/new/"')
        self.assertNotContains(self.client.get("/posts/mine/"), '"/admin')
        self.assertRedirects(self.client.post("/admin/posts/new/", self.post_data(True)), "/admin/posts/mine/",
                             fetch_redirect_response=False)
        self.assertRedirects(self.client.post("/posts/new/", self.post_data()), "/posts/mine/",
                             fetch_redirect_response=False)
        by_staff, by_member = Post.objects.order_by("pk")
        self.assertEqual((by_staff.author_staff, by_staff.author_user), (self.poster, None))
        self.assertEqual((by_member.author_staff, by_member.author_user), (None, self.owner))
        for side in ("/admin/posts/mine/", "/posts/mine/"):  # one "sent" notice each, not shared
            self.assertContains(self.client.get(side), "ส่งประกาศให้เจ้าหน้าที่ตรวจแล้ว", count=1)
        # The staff member's rights do not reach the member's pages: a waiting photo stays hidden.
        self.assertEqual(self.client.get(reverse("picture", args=[by_staff.pk])).status_code, 404)
        self.assertEqual(self.client.get(address(self.poster, "picture", by_staff.pk)).status_code, 200)

    def test_leaving_one_side_keeps_the_other(self):
        self.both_signed_in(self.client)
        self.client.post("/logout/")
        self.assertEqual(signed_in_as(self.client), {"staff": self.poster.pk})
        self.assertRedirects(self.client.get("/profile/"), "/login/?next=%2Fprofile%2F")
        self.assertEqual(self.client.get("/admin/profile/").status_code, 200)
        enter(self.client, self.owner)
        self.client.post("/admin/logout/")
        self.assertEqual(signed_in_as(self.client), {"user": self.owner.pk})
        self.assertRedirects(self.client.get("/admin/profile/"), "/admin/?next=%2Fadmin%2Fprofile%2F")
        self.assertEqual(self.client.get("/profile/").status_code, 200)
        # A suspended staff member is signed out alone (BR-1.14).
        enter(self.client, self.poster)
        Staff.objects.filter(pk=self.poster.pk).update(is_active=False)
        self.assertEqual(self.client.get("/admin/profile/").status_code, 302)
        self.assertEqual(signed_in_as(self.client), {"user": self.owner.pk})

    def test_a_session_works_only_on_its_own_side(self):
        self.people()
        for person, own, other in ((self.owner, "sessionid", "staff_sessionid"),
                                   (self.admin, "staff_sessionid", "sessionid")):
            with self.subTest(cookie=own):
                self.as_user(person)
                key = self.client.cookies[own].value
                self.client = Client()
                self.client.cookies[other] = key  # the right session under the wrong name
                for url in ("/profile/", "/admin/profile/", "/staff/accounts/"):
                    self.assertEqual(self.client.get(url).status_code, 302)
        # A staff session from before the two were separated signs nobody in.
        self.client = Client()
        session = self.client.session
        session["staff"] = self.admin.pk
        session.save()
        self.assertIsNone(self.client.get("/").context["person"])

    def test_signing_in_on_one_side_keeps_open_forms_on_the_other(self):
        browser = Client(enforce_csrf_checks=True)
        self.people()
        self.poster.set_password("temporary-pass")
        self.poster.save()
        enter(browser, self.owner)
        token = r'name="csrfmiddlewaretoken" value="([^"]+)"'
        waiting = search(token, browser.get("/posts/new/").content.decode()).group(1)
        staff = search(token, browser.get("/admin/").content.decode()).group(1)
        sign_in = {"identifier": self.poster.email, "password": "temporary-pass"}
        self.assertEqual(browser.post("/admin/", sign_in | {"csrfmiddlewaretoken": waiting}).status_code, 403)
        self.assertEqual(browser.post("/admin/", sign_in | {"csrfmiddlewaretoken": staff}).status_code, 302)
        self.assertRedirects(browser.post("/posts/new/", self.post_data() | {"csrfmiddlewaretoken": waiting}),
                             "/posts/mine/")

    def test_going_back_to_correct_a_sign_up(self):
        sms = self.live()
        self.send("/register/?next=%2Fposts%2Fnew%2F", **self.details | {"phone_number": "0899999999"})
        old, old_link, old_otp = Account.objects.get(), self.emailed_link(), self.texted_otp(sms)
        edit = reverse("register_edit") + "?next=%2Fposts%2Fnew%2F"
        self.assertContains(self.client.get("/verify/?next=%2Fposts%2Fnew%2F"), f'href="{edit}"')
        shown = self.client.get(edit)
        for value in ("test@example.org", "0899999999"):
            self.assertContains(shown, f'value="{value}"')
        self.assertNotContains(shown, self.details["password"])
        stale = self.client.session["verification"]
        # Right after the mistake, without the usual one-minute wait.
        self.assertEqual(self.send(edit, **self.details).url, "/verify/?next=%2Fposts%2Fnew%2F")
        account = Account.objects.get()
        self.assertEqual((account.phone_number, sms.call_count, len(mail.outbox)), ("0800000001", 2, 2))
        # What went to the wrong place proves nothing about the corrected account.
        self.assertContains(Client().post(old_link), "ลิงก์ไม่ถูกต้องหรือหมดอายุแล้ว")
        other = Client()
        other.get("/")
        session = other.session
        session["verification"] = stale
        session.save()
        self.assertRedirects(other.post("/verify/", {"otp": old_otp}), "/login/")
        self.assertRedirects(other.get("/verify/"), "/login/")
        account.refresh_from_db()
        self.assertFalse(account.email_verified or account.phone_verified)
        self.assertNotEqual(account.pk, old.pk)
        self.send(self.emailed_link())
        self.assertEqual(self.send("/verify/", otp=self.texted_otp(sms)).url, "/login/")

    def test_correcting_keeps_only_what_is_still_proven(self):
        for field, value, kept in (("phone_number", "0800000002", (True, False)),
                                   ("email", "other@example.org", (False, False)),
                                   ("email", "Test@example.org", (False, False))):
            with self.subTest(field=field, value=value):
                Account.objects.all().delete()
                cache.clear()
                self.client = Client()
                self.send("/register/", **self.details)
                self.send("/verify/", email=self.client.session["verification"]["link"])
                self.assertTrue(Account.objects.get().email_verified)
                self.send(reverse("register_edit"), **self.details | {field: value})
                account = Account.objects.get()
                self.assertEqual((account.email_verified, account.phone_verified), kept)

    def test_an_unfinished_sign_up_does_not_block_a_new_one(self):
        """BR-1.4 still holds: one account per address, and a verified one is never replaced."""
        self.people()
        self.send("/register/", **self.details | {"phone_number": "0800000008"})
        self.send("/register/", **self.details | {"email": "wrong@example.org", "phone_number": "0800000009"})
        elsewhere = Client()  # one matches by email and the other by phone
        elsewhere.post("/register/", self.details | {"phone_number": "0800000009", "password": "second-pass", "confirm": "second-pass"})
        account = Account.objects.get(email_verified=False)
        self.assertEqual((account.email, account.phone_number), ("test@example.org", "0800000009"))
        self.assertTrue(account.check_password("second-pass"))
        for url in ("/register/", reverse("register_edit")):
            for field in ("email", "phone_number"):
                result = elsewhere.post(url, self.details | {field: getattr(self.owner, field)})
                self.assertEqual(list(result.context["form"].errors), [field])
        self.assertEqual(Account.objects.count(), 3)

    def test_correcting_needs_an_unfinished_sign_up(self):
        self.people()
        edit = reverse("register_edit")
        self.assertRedirects(self.client.get(edit), "/register/")
        self.assertRedirects(self.client.post(edit, self.details), "/register/")
        self.assertEqual(Account.objects.count(), 2)
        self.as_user(self.owner)
        self.assertRedirects(self.client.get(edit), "/profile/")
        # Verified in another browser meanwhile: nothing is replaced.
        self.client = Client()
        self.send("/register/", **self.details)
        Account.objects.filter(email=self.details["email"]).update(email_verified=True, phone_verified=True)
        self.assertRedirects(self.client.post(edit, self.details | {"phone_number": "0800000005"}), "/register/",
                             fetch_redirect_response=False)
        self.assertEqual(Account.objects.get(email=self.details["email"]).phone_number, "0800000001")

    def test_signing_up_again_does_not_reset_the_message_limits(self):
        sms = self.live()
        for n in range(8):
            cache.delete(accounts.limit_key("send-wait", self.details["phone_number"]))
            Client().post("/register/", self.details | {"email": f"test{n}@example.org"})
        self.assertEqual(sms.call_count, 5)
        self.client.post("/register/", self.details | {"email": "last@example.org"})
        for n in range(3):
            self.send(reverse("register_edit"), **self.details | {"email": f"edit{n}@example.org"})
        self.assertEqual(sms.call_count, 5)

    def test_the_owner_found_the_lost_item_alone(self):
        self.people()
        lost, found = self.make_post(), self.make_post(True)
        waiting = FoundReport.objects.create(lost_post=lost, reporter_user=self.finder, found_detail="ฝาสีขาว",
                                             found_place="โรงอาหาร", found_at=timezone.now(), return_point="ห้องสมุด")
        # The reviewer may have lost their rights since; closing is not a review.
        Staff.objects.filter(pk=lost.reviewed_by_staff_id).update(is_active=False)
        url, own = reverse("self_found", args=[lost.pk]), reverse("own")
        self.client = Client()  # signed out; the suspended session would be flushed
        self.assertRedirects(self.client.post(url), "/login/?next=" + url.replace("/", "%2F"))
        for person, code in ((self.finder, 404), (self.officer, 302)):  # to the members' sign-in
            self.as_user(person)
            self.assertEqual(self.client.post(url).status_code, code)
            self.assertEqual(Post.objects.get(pk=lost.pk).post_status, PostStatus.PUBLISHED)
            self.assertNotContains(self.visit("detail", lost.pk), "เจอของเองแล้ว")
        self.as_user(self.finder)  # not for an item handed in as found
        self.assertEqual(self.client.post(reverse("self_found", args=[found.pk])).status_code, 404)
        self.assertNotContains(self.visit("own"), "เจอของเองแล้ว")

        self.as_user(self.owner)
        for name, args in (("detail", [lost.pk]), ("own", [])):
            self.assertContains(self.visit(name, *args), f'action="{url}"')
        self.assertRedirects(self.client.get(url), own)  # opening the address changes nothing
        self.assertEqual(Post.objects.get(pk=lost.pk).post_status, PostStatus.PUBLISHED)
        self.assertRedirects(self.client.post(url), own, fetch_redirect_response=False)
        shown = self.visit("own")
        self.assertContains(shown, '<span class="pill blue">เจอของเองแล้ว</span>')
        self.assertNotContains(shown, f'action="{url}"')
        self.assertContains(self.client.post(url, follow=True), "ปิดประกาศนี้แล้ว")  # a second click
        self.assertEqual(self.client.get(reverse("detail", args=[lost.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("edit", args=[lost.pk])).status_code, 404)
        self.assertNotContains(self.visit("home"), f"/posts/{lost.pk}/")
        self.assertIsNone(self.visit("matches").context["post"])
        self.assertNotContains(self.visit("home"), "bell unread")

        self.as_user(self.finder)
        self.assertContains(self.client.get(reverse("report_new", args=[lost.pk]), follow=True), "เจ้าของเจอของเอง")
        self.as_user(self.officer)
        self.assertContains(self.visit("reports"), "ประกาศเจอของเองแล้ว")
        self.assertContains(self.visit("receive", waiting.pk), "ให้ลงประกาศเก็บของได้แทน")
        now = timezone.localtime()
        self.client.post(reverse("receive", args=[waiting.pk]), dict(
            return_point="ห้องสมุด", received_date=now.date().isoformat(), received_time=now.strftime("%H:%M"), confirmed="on"))
        waiting.refresh_from_db()
        self.assertEqual(waiting.report_status, ReportStatus.PENDING)

    def test_a_post_stays_open_while_its_item_is_at_the_desk(self):
        self.people()
        lost = self.make_post()
        report = FoundReport.objects.create(lost_post=lost, reporter_user=self.finder, found_detail="ฝาสีขาว",
                                            found_place="โรงอาหาร", found_at=timezone.now(), return_point="ห้องสมุด")
        report.report_status, report.received_at = ReportStatus.RECEIVED, timezone.now()
        report.received_by_staff = self.officer
        report.save()
        self.as_user(self.owner)
        result = self.client.post(reverse("self_found", args=[lost.pk]), follow=True)
        self.assertRedirects(result, reverse("own"), target_status_code=200)
        self.assertContains(result, "กรุณาติดต่อแอดมินก่อนปิดประกาศ")
        self.assertEqual(Post.objects.get(pk=lost.pk).post_status, PostStatus.PUBLISHED)
        self.send(reverse("report_claim", args=[report.pk]), private_answer="มีสติกเกอร์")  # still claimable

    # ---- Bugs found and fixed on 30 Dec 2026 ----
    def test_signing_out_after_the_session_ended(self):
        """It used to lead to /logout/ again after the next sign-in, a blank page."""
        for url in (reverse("home"), reverse("login")):
            self.client.get(url)
        self.assertEqual(self.send("/logout/").url, reverse("home"))

    def test_damaged_png_is_an_error_message_not_a_crash(self):
        self.people()
        self.as_user(self.finder)
        result = self.client.post("/posts/new/?type=found", self.post_data() | {"picture": damaged_png()})
        self.assertEqual(list(result.context["form"].errors), ["picture"])

    def test_impossible_years_are_refused(self):
        """Year 1 crashed on saving, and a mistyped year such as 0026 was published as 569 BE."""
        self.people()
        lost = self.make_post()
        self.as_user(self.finder)
        for year in ("0001", "0026", "1999"):
            with self.subTest(year=year):
                result = self.client.post("/posts/new/", self.post_data() | {"event_date": f"{year}-01-01"})
                self.assertEqual(list(result.context["form"].errors), ["event_date"])
                result = self.client.post(reverse("report_new", args=[lost.pk]),
                                          self.report_data(found_at=f"{year}-01-01T00:00"))
                self.assertEqual(list(result.context["form"].errors), ["found_at"])
        self.assertEqual((Post.objects.count(), FoundReport.objects.count()), (1, 0))

    def test_approval_covers_only_what_the_reviewer_saw(self):
        """BR-2.9: the author changes the post while a reviewer has it open."""
        self.people()
        for found, action in ((False, "approve"), (True, "receive")):
            with self.subTest(action=action):
                author = self.finder if found else self.owner
                query = "?type=found" if found else ""
                self.as_user(author)
                self.send("/posts/new/" + query, **self.post_data(found))
                post = Post.objects.latest("pk")
                url = reverse("review", args=[post.pk])
                self.as_user(self.admin)
                old = self.visit("review", post.pk).context["seen"]
                self.as_user(author)
                self.send(reverse("edit", args=[post.pk]), **(self.post_data() | {"public_detail": "ข้อความใหม่"}))
                self.as_user(self.admin)
                data = dict(action=action, **(self.receipt_data() if found else {}))
                self.send(url, seen=old, **data)
                post.refresh_from_db()
                self.assertEqual((post.post_status, post.received_at), (PostStatus.PENDING, None))
                page = self.visit("review", post.pk)
                self.assertContains(page, "แก้ไขประกาศนี้ระหว่างที่คุณเปิดดู")
                self.assertContains(page, "ข้อความใหม่")
                self.send(url, seen=page.context["seen"], **data)
                post.refresh_from_db()
                self.assertTrue(post.received_at if found else post.post_status == PostStatus.PUBLISHED)

    def test_incomplete_decision_keeps_what_was_typed(self):
        self.people()
        found = self.make_post(True)
        self.as_user(self.owner)
        self.send(reverse("submit", args=[found.pk]), private_answer="จุดสังเกต")
        claim = Claim.objects.get()
        url = reverse("inspect", args=[claim.pk])
        self.as_user(self.admin)
        for note, reason, problem in (("เทียบกับของจริงแล้ว", "", "กรอกเหตุผล"), ("", "หลักฐานตรงกัน", "กรอกผลตรวจ")):
            for action in ("approve", "reject"):
                with self.subTest(problem=problem, action=action):
                    result = self.client.post(url, dict(action=action, inspection_note=note, decision_note=reason))
                    self.assertContains(result, problem)
                    self.assertContains(result, note or reason)
        claim.refresh_from_db()
        self.assertEqual((claim.claim_status, claim.inspected_at), ("รอตรวจสอบ", None))

    def test_waiting_list_does_not_take_a_handover_number_for_a_claim(self):
        self.people()
        found = self.make_post(True)
        self.as_user(self.owner)
        self.send(reverse("submit", args=[found.pk]), private_answer="จุดสังเกต")
        claim = Claim.objects.get()
        self.as_user(self.admin)
        self.send(reverse("inspect", args=[claim.pk]), action="approve", inspection_note="ตรง", decision_note="ตรง")
        for term, shown in ((f"C{claim.pk:03}", 1), (f"c{claim.pk}", 1), (str(claim.pk), 1), (f"H{claim.pk:03}", 0),
                            (f"P{claim.pk}", 0), ("C", 0)):
            with self.subTest(term=term):
                self.assertEqual(len(self.client.get(reverse("handovers"), {"q": term}).context["rows"]), shown)


@override_settings(SESSION_ENGINE="django.contrib.sessions.backends.cache")
class ConcurrentSubmitTests(TransactionTestCase):
    """Two requests that really overlap, each on its own database connection (NFR-4.2)."""

    setUp = WebTests.setUp
    people = WebTests.people
    post_data = WebTests.post_data
    report_data = WebTests.report_data

    def send_twice(self, model, person, url, data):
        clients, statuses, errors = [], [], []
        for _ in range(2):
            client = Client()
            enter(client, person)
            clients.append(client)
        barrier = Barrier(2)
        save = model.save

        def slow_save(row, *args, **kwargs):
            sleep(0.5)  # a slow write keeps both requests in flight together
            return save(row, *args, **kwargs)

        def run(client):
            try:
                barrier.wait(timeout=10)
                statuses.append(client.post(url, data()).status_code)
            except BaseException as error:
                errors.append(error)
            finally:
                connections.close_all()

        with mock.patch.object(model, "save", slow_save):
            threads = [Thread(target=run, args=(client,)) for client in clients]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=60)
        self.assertEqual((errors, statuses), ([], [302, 302]))

    def published(self, kind):
        post = Post.objects.create(
            post_type=kind, author_user=self.finder if kind == PostType.FOUND else self.owner,
            item_name="ขวดน้ำ", category_text="ภาชนะใส่น้ำ", color_text="เขียว", place_text="ห้องสมุด",
            event_date=timezone.localdate(), event_time="00:00", public_detail="ฝาเกลียว",
            image_path="posts/test.jpg",
        )
        if kind == PostType.FOUND:
            post.received_at, post.received_by_staff = timezone.now(), self.officer
            post.return_point = "ห้องสมุด"
        post.post_status, post.reviewed_by_staff, post.reviewed_at = PostStatus.PUBLISHED, self.admin, timezone.now()
        post.save()
        return post

    def test_simultaneous_posts(self):
        self.people()
        self.send_twice(Post, self.owner, "/posts/new/", self.post_data)
        self.assertEqual(Post.objects.count(), 1)
        self.send_twice(Post, self.poster, "/admin/posts/new/", lambda: self.post_data(True))
        self.assertEqual(Post.objects.count(), 2)

    def test_simultaneous_reports(self):
        self.people()
        lost, data = self.published(PostType.LOST), self.report_data()
        self.send_twice(FoundReport, self.finder, address(self.finder, "report_new", lost.pk), lambda: data)
        self.assertEqual(FoundReport.objects.count(), 1)
        self.send_twice(FoundReport, self.officer, address(self.officer, "report_new", lost.pk), lambda: data)
        self.assertEqual(FoundReport.objects.count(), 2)

    def test_simultaneous_claims(self):
        self.people()
        url = reverse("submit", args=[self.published(PostType.FOUND).pk])
        self.send_twice(Claim, self.owner, url, lambda: {"private_answer": "จุดสังเกต"})
        self.assertEqual(Claim.objects.count(), 1)

    def test_simultaneous_chat_messages(self):
        self.people()
        self.send_twice(ChatMessage, self.owner, "/chat/", lambda: {"body": "ขอถาม"})
        self.assertEqual(ChatMessage.objects.count(), 1)
        url = reverse("chat_reply", args=[self.owner.pk])
        self.send_twice(ChatMessage, self.officer, url, lambda: {"body": "ตอบแล้ว"})
        self.assertEqual(ChatMessage.objects.count(), 2)

    def test_two_admins_cannot_remove_each_other(self):
        """The one demoted first must not finish demoting the other, or no level 1 is left (BR-1.13)."""
        self.people()
        self.officer.permission_level = 1
        self.officer.save()
        admins, statuses = (self.admin, self.officer), []
        barrier, identity, ready = Barrier(2), access.identity, set()

        def both_signed_in(request):
            result = identity(request)
            if request.method == "POST" and request.staff.pk not in ready:
                ready.add(request.staff.pk)
                barrier.wait(timeout=10)  # both have passed the permission check by now
            return result

        def run(person, target):
            try:
                client = Client()
                enter(client, person)
                statuses.append(client.post(reverse("staff_edit", args=[target.pk]), {
                    "return_point": "ห้องสมุด", "permission_level": 3, "is_active": "on"}).status_code)
            finally:
                connections.close_all()

        with mock.patch.object(access, "identity", both_signed_in):
            threads = [Thread(target=run, args=pair) for pair in (admins, admins[::-1])]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=60)
        self.assertEqual(sorted(statuses), [302, 403])
        self.assertEqual(Staff.objects.filter(permission_level=1, is_active=True).count(), 1)
