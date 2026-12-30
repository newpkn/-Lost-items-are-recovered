"""Real-browser tests with Playwright: what Django's test client cannot see (JavaScript, layout, whole journeys).

Run them in Docker, see README. The file name keeps them out of the plain `manage.py test` run,
because only the e2e image has the browsers. BROWSER picks chromium, firefox or webkit (NFR-5.3).
"""
import os
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import expect, sync_playwright

from lost_found.models import Account, ChatMessage, Claim, ClaimStatus, Handover, Post, PostStatus, Staff
from lost_found.test_cases import DESK, FOUND, LOST, PASSWORD, Sample, address, picture_bytes

BROWSER = os.environ.get("BROWSER", "chromium")
RESULTS = Path("/results")
SAVE = "main form button.primary"
expect.set_options(timeout=10_000)


@override_settings(LOCAL_VERIFICATION=True, EMAIL_LIVE=False, SMS_LIVE=False,
                   SESSION_ENGINE="django.contrib.sessions.backends.cache",
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class BrowserTests(Sample, StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        cls.browser = getattr(cls.playwright, BROWSER).launch()
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        super().setUp()
        self.add_people()  # Rows are flushed after each test, so add them each time.
        self.pages, self.problems = [], []

    def tearDown(self):
        result = self._outcome.result
        if any(test is self for test, _ in result.errors + result.failures):
            for number, page in enumerate(self.pages):
                page.screenshot(path=RESULTS / f"{BROWSER}-{self._testMethodName}-{number}.png", full_page=True)
        for page in self.pages:
            page.context.close()

    # ---- Helpers ----
    def open(self, person=None, width=1280, beside=None):
        """A separate browser, or a new tab beside another page, signed in through the login form."""
        context = beside.context if beside else self.browser.new_context(
            base_url=self.live_server_url, locale="th-TH", timezone_id="Asia/Bangkok",
            viewport={"width": width, "height": 800})
        page = context.new_page()
        page.on("pageerror", lambda error: self.problems.append(f"script error: {error}"))
        page.on("response", lambda reply: reply.status >= 400 and self.problems.append(f"{reply.status} {reply.url}"))
        self.pages.append(page)
        if person:
            page.goto(reverse("staff_login" if isinstance(person, Staff) else "login"))
            self.fill(page, identifier=person.email, password=PASSWORD)
            page.click(SAVE)
            expect(page.locator(".who").first).to_be_visible()
        return page

    def fill(self, page, **values):
        for name, value in values.items():
            box = page.locator(f"main [name={name}]")
            if box.evaluate("box => box.tagName") == "SELECT":
                box.select_option(value)
            else:
                box.fill(value)

    def fill_post(self, page, **extra):
        self.fill(page, **dict(item_name="กระติกน้ำ", category_text="ภาชนะใส่น้ำ", color_text="เขียว",
                               place_text="โรงอาหาร", event_date=self.yesterday(), event_time="08:00",
                               public_detail="มีหูหิ้ว", private_detail="ใต้ขวดมีตัวอักษร M") | extra)

    def yesterday(self):
        return (timezone.localdate() - timedelta(days=1)).isoformat()

    @contextmanager
    def dialog(self, page, accept=True):
        """Answer the confirm box that the action inside must open."""
        seen = []

        def answer(box):
            seen.append(box.message)
            box.accept() if accept else box.dismiss()

        page.once("dialog", answer)
        yield
        self.assertEqual(len(seen), 1, "no confirm box appeared")

    def no_problems(self):
        self.assertEqual(self.problems, [])

    # ---- Tests ----
    def test_sign_up_verify_and_sign_in(self):
        page = self.open()
        page.goto(reverse("register"))
        self.fill(page, **self.registration())
        page.click(SAVE)
        expect(page.locator("h1")).to_have_text("ยืนยันตัวตน")
        page.get_by_role("button", name="เปิดลิงก์ยืนยันอีเมลทดสอบ").click()
        expect(page.get_by_text("ยืนยันอีเมลแล้ว", exact=True)).to_be_visible()
        self.fill(page, otp=page.locator("strong.code").inner_text())
        page.get_by_role("button", name="ยืนยันเบอร์โทรศัพท์").click()
        expect(page.get_by_text("ยืนยันบัญชีครบแล้ว")).to_be_visible()
        self.fill(page, identifier="new@example.org", password=PASSWORD)
        page.get_by_role("button", name="แสดงรหัสผ่าน").click()
        expect(page.locator("[name=password]")).to_have_attribute("type", "text")
        page.click(SAVE)
        expect(page.locator(".who").first).to_be_visible()
        account = Account.objects.get(email="new@example.org")
        self.assertTrue(account.email_verified and account.phone_verified)
        self.no_problems()

    def test_correcting_a_mistyped_sign_up(self):
        page = self.open(width=320)
        page.goto(reverse("register"))
        self.fill(page, **self.registration(email="nwe@example.org"))
        page.click(SAVE)
        page.get_by_role("link", name="แก้ข้อมูลการสมัคร").click()
        expect(page.locator("h1")).to_have_text("แก้ข้อมูลการสมัคร")
        expect(page.locator("[name=email]")).to_have_value("nwe@example.org")
        expect(page.locator("[name=password]")).to_have_value("")
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 320)
        self.fill(page, email="new@example.org", password=PASSWORD, confirm=PASSWORD)
        page.click(SAVE)
        expect(page.locator("h1")).to_have_text("ยืนยันตัวตน")
        expect(page.get_by_text("new@example.org")).to_be_visible()
        self.assertFalse(Account.objects.filter(email="nwe@example.org").exists())
        self.no_problems()

    def test_owner_closes_a_lost_post(self):
        post = self.p001()
        page = self.open(self.u1, width=320)
        page.goto(reverse("detail", args=[post.pk]))
        button = page.get_by_role("button", name="เจอของเองแล้ว")
        with self.dialog(page, accept=False):
            button.click()
        post.refresh_from_db()
        self.assertEqual(post.post_status, PostStatus.PUBLISHED)
        with self.dialog(page):
            button.click()
        expect(page.locator(".pill", has_text="เจอของเองแล้ว")).to_be_visible()
        expect(page.get_by_role("button", name="เจอของเองแล้ว")).to_have_count(0)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 320)
        self.no_problems()

    def test_member_and_staff_in_one_browser(self):
        post = self.p001(status=PostStatus.PENDING)
        member = self.open(self.u1)
        staff = self.open(self.s1, beside=member)
        staff.goto(reverse("review", args=[post.pk]))
        with self.dialog(staff):
            staff.get_by_role("button", name="อนุมัติและเผยแพร่").click()
        expect(staff.get_by_text("บันทึกประกาศ")).to_be_visible()
        member.goto(reverse("own"))
        expect(member.locator(".who")).to_contain_text(self.u1.first_name)
        expect(member.locator(".pill", has_text="เผยแพร่แล้ว")).to_be_visible()
        staff.locator("#navigation").get_by_role("link", name="ลงแทน").click()
        expect(staff.locator("h1")).to_have_text("ประกาศที่ลงแทน")
        staff.locator(".who").click()
        with self.dialog(staff):
            staff.get_by_role("button", name="ออกจากระบบ").click()
        expect(staff.locator("h1")).to_have_text("เข้าสู่ระบบเจ้าหน้าที่")
        member.reload()
        expect(member.locator(".who")).to_contain_text(self.u1.first_name)
        self.no_problems()

    def test_forgotten_password(self):
        elsewhere, page = self.open(self.u1), self.open(width=320)
        page.goto(reverse("login"))
        page.get_by_role("link", name="ลืมรหัสผ่าน?").click()
        self.fill(page, email=self.u1.email)
        page.click(SAVE)
        page.get_by_role("link", name="เปิดลิงก์ตั้งรหัสผ่านทดสอบ").click()
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 320)
        self.fill(page, password="brand-new-pass", confirm="brand-new-pass")
        page.click(SAVE)
        expect(page.get_by_text("ตั้งรหัสผ่านใหม่แล้ว")).to_be_visible()
        self.fill(page, identifier=self.u1.email, password="brand-new-pass")
        page.click(SAVE)
        expect(page.locator(".who").first).to_be_visible()
        elsewhere.goto(reverse("profile"))
        expect(elsewhere.locator("h1")).to_have_text("เข้าสู่ระบบ")
        self.no_problems()

    def test_lost_item_returns_to_its_owner(self):
        """The whole path, P2 to P6, with the owner, the finder and the staff in three windows."""
        owner, finder, staff = self.open(self.u1), self.open(self.u2), self.open(self.s1)

        owner.goto(reverse("new"))
        self.fill_post(owner, item_name="ขวดน้ำ")
        owner.click(SAVE)
        expect(owner.get_by_text("ส่งประกาศให้เจ้าหน้าที่ตรวจแล้ว")).to_be_visible()

        finder.goto(reverse("new") + "?type=found")
        self.fill_post(finder)
        finder.set_input_files("[name=picture]", {"name": "item.png", "mimeType": "image/png",
                                                  "buffer": picture_bytes()})
        expect(finder.locator("img.preview")).to_be_visible()
        finder.click(SAVE)
        expect(finder.get_by_text("ส่งประกาศให้เจ้าหน้าที่ตรวจแล้ว")).to_be_visible()
        lost, found = Post.objects.order_by("pk")

        # Saying no to the confirm box must not publish.
        staff.goto(reverse("review", args=[lost.pk]))
        with self.dialog(staff, accept=False):
            staff.get_by_role("button", name="อนุมัติและเผยแพร่").click()
        self.assertEqual(self.status(lost), PostStatus.PENDING)
        with self.dialog(staff):
            staff.get_by_role("button", name="อนุมัติและเผยแพร่").click()
        expect(staff.get_by_text("บันทึกประกาศ")).to_be_visible()

        # A found item cannot be published before the desk has it.
        staff.goto(reverse("review", args=[found.pk]))
        expect(staff.get_by_role("button", name="อนุมัติและเผยแพร่")).to_have_count(0)
        staff.check("[name=confirmed]")
        staff.get_by_role("button", name="ยืนยันรับฝากของจริง").click()
        with self.dialog(staff):
            staff.get_by_role("button", name="อนุมัติและเผยแพร่").click()
        expect(staff.get_by_text("บันทึกประกาศ")).to_be_visible()

        owner.goto(reverse("matches"))
        expect(owner.locator(".tile")).to_have_count(1)
        expect(owner.locator(".tile .pill.blue")).to_have_text("100/100")
        owner.click(".tile")
        expect(owner.locator("main")).not_to_contain_text("ใต้ขวดมีตัวอักษร M")
        owner.get_by_role("link", name="ขอรับคืน").click()
        self.fill(owner, private_answer="ใต้ขวดมีตัวอักษร M")
        owner.click(SAVE)
        expect(owner.locator("main .line")).to_have_count(1)
        claim = Claim.objects.get()

        staff.goto(reverse("queue"))
        staff.click("main a.line")
        self.fill(staff, inspection_note="ตรงกับของจริง", decision_note="หลักฐานตรงกัน")
        with self.dialog(staff):
            staff.get_by_role("button", name="อนุมัติคำขอ").click()
        expect(staff.get_by_role("button", name="อนุมัติคำขอ")).to_have_count(0)
        self.assertEqual(self.status(claim), ClaimStatus.APPROVED)

        staff.goto(reverse("deliver", args=[claim.pk]))
        # The owner's matching lost post is already chosen, so both posts close.
        expect(staff.locator("[name=lost_post]")).to_have_value(str(lost.pk))
        self.fill(staff, return_point=DESK, handed_at=timezone.localtime().strftime("%Y-%m-%dT%H:%M"))
        staff.check("[name=identity]")
        staff.check("[name=delivered]")
        with self.dialog(staff):
            staff.click(SAVE)
        expect(staff.get_by_text("ปิดรายการแล้ว")).to_be_visible()
        self.assertEqual(Handover.objects.get().claim_id, claim.pk)
        self.assertEqual({self.status(lost), self.status(found)}, {PostStatus.RETURNED})

        owner.goto("/")
        expect(owner.locator(".tile")).to_have_count(0)
        self.no_problems()

    def test_staff_never_approves_unseen_changes_or_loses_typing(self):
        post = self.add_post(LOST, self.u1, status=PostStatus.PENDING)
        claim = self.add_claim(self.u1, self.p014())
        owner, staff = self.open(self.u1), self.open(self.s1)
        staff.goto(reverse("review", args=[post.pk]))
        owner.goto(reverse("edit", args=[post.pk]))
        self.fill(owner, public_detail="ข้อความใหม่")
        owner.click(SAVE)
        expect(owner.get_by_text("ส่งประกาศให้เจ้าหน้าที่ตรวจแล้ว")).to_be_visible()
        approve = staff.get_by_role("button", name="อนุมัติและเผยแพร่")
        with self.dialog(staff):
            approve.click()
        expect(staff.get_by_text("แก้ไขประกาศนี้ระหว่างที่คุณเปิดดู")).to_be_visible()
        expect(staff.get_by_text("ข้อความใหม่")).to_be_visible()
        with self.dialog(staff):
            approve.click()
        expect(staff.get_by_text("เผยแพร่แล้ว")).to_be_visible()

        staff.goto(reverse("inspect", args=[claim.pk]))
        self.fill(staff, inspection_note="เทียบกับของจริงแล้ว")
        with self.dialog(staff):
            staff.get_by_role("button", name="อนุมัติคำขอ").click()
        expect(staff.get_by_text("กรอกเหตุผลประกอบการพิจารณา")).to_be_visible()
        expect(staff.locator("[name=inspection_note]")).to_have_value("เทียบกับของจริงแล้ว")
        self.no_problems()

    def test_signing_out_after_the_session_ended(self):
        page = self.open(self.u1)
        page.goto(reverse("profile"))
        page.context.clear_cookies(name="sessionid")
        with self.dialog(page):
            page.get_by_role("button", name="ออกจากระบบ").click()
        expect(page.locator("#search")).to_be_visible()
        self.no_problems()

    def test_double_click_saves_once_and_back_works(self):
        page = self.open(self.u1)
        page.goto(reverse("new"))
        self.fill_post(page)
        page.dblclick(SAVE)
        expect(page).to_have_url(self.live_server_url + reverse("own"))
        self.assertEqual(Post.objects.count(), 1)
        page.go_back()
        expect(page.locator(SAVE)).to_be_enabled()

    def test_typing_another_value(self):
        page = self.open(self.u1)
        page.goto(reverse("new"))
        other = page.locator("[name=color_other]")
        expect(other).to_be_hidden()
        self.fill_post(page, color_text="__other__")
        expect(other).to_be_visible()
        page.click(SAVE)  # The browser itself stops an empty required box.
        self.assertFalse(Post.objects.exists())
        other.fill("กรมท่า")
        page.click(SAVE)
        expect(page).to_have_url(self.live_server_url + reverse("own"))
        self.assertEqual(Post.objects.get().color_text, "กรมท่า")
        self.no_problems()

    def test_search_and_filter(self):
        self.p014()
        self.add_post(FOUND, self.u2, "ร่มพับ", "ร่ม", "น้ำเงิน", "ห้องสมุด")
        page = self.open()
        page.goto("/")
        expect(page.locator(".tile")).to_have_count(2)
        page.fill("[name=q]", "ร่ม")
        page.keyboard.press("Enter")
        expect(page.locator(".tile")).to_have_count(1)
        page.goto("/")
        page.get_by_role("button", name="ตัวกรอง", exact=True).click()
        page.select_option("[name=color]", "เขียว")
        page.get_by_role("button", name="ใช้ตัวกรอง").click()
        expect(page.locator(".tile")).to_contain_text(["กระติกน้ำ"])
        page.get_by_role("link", name="ล้างตัวกรอง").click()
        expect(page.locator(".tile")).to_have_count(2)
        page.locator("[data-kind='ของหาย']").click()
        expect(page.get_by_text("ไม่พบประกาศที่ตรงกัน")).to_be_visible()
        self.no_problems()

    def test_chat_reply_appears_without_reloading(self):
        """TC-125, the part that needs a browser."""
        user, staff = self.open(self.u1), self.open(self.s2)
        user.goto(reverse("chat"))
        self.fill(user, body="ของฝากไว้ที่ไหน")
        user.click(SAVE)
        expect(user.locator("#chat-log")).to_contain_text("ของฝากไว้ที่ไหน")
        user.evaluate("window.sameDocument = true")
        staff.goto(reverse("chat_reply", args=[self.u1.pk]))
        self.fill(staff, body="ห้องประชาสัมพันธ์ค่ะ")
        staff.click(SAVE)
        expect(user.locator("#chat-log")).to_contain_text("ห้องประชาสัมพันธ์ค่ะ")
        expect(user.locator("#chat-log")).to_contain_text("แอดมิน")
        expect(user.locator("#chat-log")).not_to_contain_text(self.s2.first_name)
        self.assertTrue(user.evaluate("window.sameDocument"))
        self.assertEqual(ChatMessage.objects.get(staff__isnull=False).staff_id, self.s2.pk)
        self.no_problems()

    def test_mobile_menu(self):
        page = self.open(self.u1, width=320)
        page.goto("/")
        link = page.locator("#navigation").get_by_role("link", name="ติดต่อแอดมิน")
        expect(link).to_be_hidden()
        page.get_by_role("button", name="เปิดเมนู").click()
        expect(link).to_be_visible()
        page.keyboard.press("Escape")
        expect(link).to_be_hidden()
        self.no_problems()

    def test_every_page_fits_the_screen(self):
        """NFR-5.4, NFR-5.5: no sideways scrolling, at 320 CSS pixels and on a desktop."""
        lost, found = self.p001(), self.p014()
        other, waiting = self.p004(), self.p014(status=PostStatus.PENDING, received=False)
        revise = self.add_post(FOUND, self.u1, status=PostStatus.REVISE, note="เพิ่มรายละเอียด")
        report, new_report = self.r002(other), self.r002(other, received=False)
        pending = self.add_claim(self.u1, found)
        approved = self.add_claim(self.u3, report, status=ClaimStatus.APPROVED)
        ChatMessage.objects.create(user=self.u1, body="ย" * 300)  # one long word
        visits = {
            None: ["/", "/?color=ฟ้า", ("detail", found.pk), "login", "register", "forgot_password", "staff_login", "status"],
            self.u1: ["own", "new", "/posts/new/?type=found", ("edit", revise.pk), "matches", "notifications", "chat",
                      "my_claims", "profile", ("detail", lost.pk), ("report_new", other.pk)],
            self.u3: [("submit", found.pk), ("ticket", approved.pk)],
            self.s1: ["reviews", ("review", waiting.pk), "reports", ("receive", new_report.pk), "report_select",
                      "queue", ("inspect", pending.pk), "handovers", ("deliver", approved.pk), "history", "chats",
                      ("chat_reply", self.u1.pk), "own", "new", "team", "staff_new", ("staff_edit", self.s2.pk), "profile"],
        }
        for person, names in visits.items():
            page = self.open(person)
            for name in names:
                name, *args = name if isinstance(name, tuple) else (name,)
                path = name if name.startswith("/") else address(person, name, *args)
                page.set_viewport_size({"width": 1280, "height": 800})
                self.assertEqual(page.goto(path).status, 200, path)
                for width in (1280, 320):
                    page.set_viewport_size({"width": width, "height": 800})
                    with self.subTest(path=path, width=width):
                        extra = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
                        self.assertLessEqual(extra, 0)
        self.no_problems()

    def test_error_page_and_access(self):
        page = self.open(self.s3)
        page.goto("/nothing-here/")
        expect(page.locator("h1")).to_have_text("ไม่พบหน้านี้")
        page.goto(reverse("reviews"))
        expect(page.locator("h1")).to_have_text("คุณไม่มีสิทธิ์เปิดหน้านี้")
        page.get_by_role("link", name="กลับหน้าค้นหาประกาศ").click()
        expect(page.locator("#search")).to_be_visible()
        self.assertEqual([problem[:3] for problem in self.problems], ["404", "403"])
