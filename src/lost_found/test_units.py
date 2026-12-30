"""Unit tests: one function or form at a time, without pages. Only the last class needs the database."""
from datetime import date, datetime, timedelta
from http.client import HTTPMessage
from io import BytesIO
from unittest import mock
from urllib.error import HTTPError
from urllib.parse import parse_qs
from zlib import compress, crc32

from PIL import Image
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from . import accounts, delivery
from .choices import CATEGORIES, COLORS, OTHER, PLACES, canonical
from .claims import search
from .forms import ChatForm, ClaimForm, DeliveryForm, PostForm, ReceiptForm, RegisterForm, ReportForm, clean_photo
from .models import Account, Claim, ClaimStatus, FoundReport, Handover, Post, PostStatus, PostType, Staff
from .templatetags import ui
from .test_cases import DESK, FOUND, LOST, Sample

# A fixed "now": 30 Dec 2026, 14:30:45 in Bangkok.
NOW = timezone.make_aware(datetime(2026, 12, 30, 14, 30, 45))


def at(*values):
    return timezone.make_aware(datetime(*values))


def frozen():
    return mock.patch("django.utils.timezone.now", return_value=NOW)


def upload(image, kind="PNG", **options):
    output = BytesIO()
    image.save(output, kind, **options)
    return SimpleUploadedFile("item", output.getvalue())


def damaged_png():
    """Half of the picture data, then a chunk whose name is not text."""
    def chunk(name, data):
        return len(data).to_bytes(4, "big") + name + data + crc32(name + data).to_bytes(4, "big")

    pixels = compress(bytes(41 * 40))
    return SimpleUploadedFile("item.png", b"\x89PNG\r\n\x1a\n" + chunk(
        b"IHDR", bytes([0, 0, 0, 40, 0, 0, 0, 40, 8, 0, 0, 0, 0])
    ) + chunk(b"IDAT", pixels[:len(pixels) // 2]) + chunk(b"IEN\xc3", b""), "image/png")


class ChoiceTests(SimpleTestCase):
    def test_typed_text_becomes_the_listed_spelling(self):
        for typed, options, prefix, expected in (
            ("  หูฟัง ", CATEGORIES, "", "หูฟัง"), ("กระเป๋า สตางค์", CATEGORIES, "", "กระเป๋าสตางค์"),
            ("สีดำ", COLORS, "สี", "ดำ"), ("สี ดำ", COLORS, "สี", "ดำ"), ("สี", COLORS, "สี", "สี"),
            ("กรมท่า", COLORS, "สี", "กรมท่า"), ("ตึก  5   ชั้น 2", PLACES, "", "ตึก 5 ชั้น 2"), ("   ", COLORS, "สี", ""),
        ):
            with self.subTest(typed=typed):
                self.assertEqual(canonical(typed, options, prefix), expected)

    def test_lists_have_no_repeats_and_fit_their_columns(self):
        for options, column in ((CATEGORIES, "category_text"), (COLORS, "color_text"), (PLACES, "place_text")):
            self.assertEqual(len(options), len(set(options)))
            self.assertLessEqual(max(map(len, options)), Post._meta.get_field(column).max_length)
            self.assertNotIn(OTHER, options)


class DisplayTests(SimpleTestCase):
    def test_thai_dates(self):
        self.assertEqual(ui.thai(date(2026, 1, 5)), "5 ม.ค. 2569")
        self.assertEqual(ui.thai(date(2024, 2, 29)), "29 ก.พ. 2567")
        self.assertEqual(ui.thai(None), "—")

    def test_times_are_shown_in_bangkok(self):
        late = datetime(2026, 12, 31, 17, 5, tzinfo=timezone.get_fixed_timezone(0))
        self.assertEqual(ui.thai(late), "1 ม.ค. 2570 · 00.05 น.")
        self.assertEqual(ui.day(late), "1 ม.ค. 2570")

    def test_reference_numbers(self):
        for row, expected in ((Account(pk=7), "U007"), (Staff(pk=1), "S001"), (Post(pk=42), "P042"),
                              (FoundReport(pk=2), "R002"), (Claim(pk=1234), "C1234"), (Handover(pk=10), "H010")):
            self.assertEqual(ui.ref(row), expected)

    def test_status_colours(self):
        for status, colour in (("เผยแพร่แล้ว", "green"), ("ไม่ผ่าน", "red"), ("คืนแล้ว", "blue"), ("รอตรวจสอบ", "yellow")):
            self.assertEqual(ui.tone(status), colour)

    def test_icon_name_is_escaped(self):
        self.assertNotIn("<script>", ui.icon("<script>"))


class PhotoTests(SimpleTestCase):
    def cleaned(self, *args, **options):
        return Image.open(clean_photo(upload(*args, **options)))

    def test_no_photo(self):
        self.assertIsNone(clean_photo(None))

    def test_becomes_a_small_enough_jpeg(self):
        result = self.cleaned(Image.new("RGB", (3000, 1500), "green"))
        self.assertEqual((result.format, result.size), ("JPEG", (1800, 900)))

    def test_every_colour_mode(self):
        for mode in ("1", "L", "P", "RGBA", "I;16"):
            with self.subTest(mode=mode):
                self.assertEqual(self.cleaned(Image.new(mode, (9, 9))).mode, "RGB")

    def test_phone_photo_is_turned_upright_and_loses_its_location(self):
        exif = Image.Exif()
        exif[0x0112] = 6  # taken with the phone on its side
        exif.get_ifd(0x8825)[1] = "N"
        result = self.cleaned(Image.new("RGB", (40, 20)), "JPEG", exif=exif)
        self.assertEqual((result.size, dict(result.getexif())), ((20, 40), {}))

    def test_refused_files(self):
        good = upload(Image.new("RGB", (40, 40), "green")).read()
        big = SimpleUploadedFile("big.png", b"")
        big.size = 5 * 1024 * 1024 + 1
        for name, file in (
            ("too large", big), ("empty", SimpleUploadedFile("a.png", b"")), ("text", SimpleUploadedFile("a.png", b"hi")),
            ("gif", upload(Image.new("L", (4, 4)), "GIF")), ("cut off", SimpleUploadedFile("a.png", good[:60])),
            ("broken end", damaged_png()),
            ("too many pixels", upload(Image.new("1", (6000, 4001)))),
        ):
            with self.subTest(name), self.assertRaises(ValidationError):
                clean_photo(file)


class FormTests(SimpleTestCase):
    def errors(self, form):
        form.is_valid()
        return set(form.errors)

    def post_form(self, received_at=None, kind=LOST, **changes):
        data = dict(item_name="ขวดน้ำ", category_text="ภาชนะใส่น้ำ", color_text="เขียว", place_text="โรงอาหาร",
                    event_date="2026-12-30", event_time="14:30", public_detail="มีหูหิ้ว") | changes
        # Without the database: only the form's own rules are under test.
        form = PostForm(data, instance=Post(post_type=kind, received_at=received_at))
        form._post_clean = lambda: None
        return form

    def test_post_dates(self):
        with frozen():
            for changes, wrong in (
                ({}, set()), ({"event_time": "14:31"}, {"event_time"}), ({"event_date": "2026-12-31"}, {"event_date"}),
                ({"event_date": "2569-12-30"}, {"event_date"}), ({"event_date": "1999-12-31"}, {"event_date"}),
                ({"event_date": "2000-01-01"}, set()), ({"event_date": "2026-02-30"}, {"event_date"}),
                ({"event_time": ""}, {"event_time"}),
            ):
                with self.subTest(changes=changes):
                    self.assertEqual(self.errors(self.post_form(**changes)), wrong)

    def test_find_is_not_after_the_receipt(self):
        with frozen():
            for clock, wrong in (("10:00", set()), ("10:01", {"event_time"})):
                form = self.post_form(at(2026, 12, 30, 10), event_time=clock)
                self.assertEqual(self.errors(form), wrong)

    def test_found_post_needs_a_picture_unless_it_has_one(self):
        with frozen():
            self.assertEqual(self.errors(self.post_form(kind=FOUND)), {"picture"})
            form = PostForm(instance=Post(post_type=FOUND, image_path="posts/a.jpg"))
            self.assertFalse(form.fields["picture"].required)
            self.assertEqual(form.fields["event_date"].label, "วันที่พบ")

    def test_typed_values(self):
        with frozen():
            form = self.post_form(color_text=OTHER, color_other="สีดำ")
            self.assertEqual(self.errors(form), set())
            self.assertEqual(form.cleaned_data["color_text"], "ดำ")
            self.assertEqual(self.errors(self.post_form(place_text=OTHER, place_other="  ")), {"place_other"})
            self.assertEqual(self.errors(self.post_form(category_text="ไม่มีในรายการ")), {"category_text"})

    def receipt(self, found_at, day="2026-12-30", clock="14:30", **extra):
        return ReceiptForm(found_at, "ตรงกัน", DESK, dict(
            return_point=DESK, received_date=day, received_time=clock, confirmed="on") | extra)

    def test_receipt_time(self):
        found_at = at(2026, 12, 30, 9, 15, 20)
        with frozen():
            for clock, wrong in (("14:30", set()), ("14:31", {"received_time"}), ("09:14", {"received_time"}), ("09:16", set())):
                with self.subTest(clock=clock):
                    self.assertEqual(self.errors(self.receipt(found_at, clock=clock)), wrong)
            # The same minute as the find counts as the find's own second, never earlier.
            form = self.receipt(found_at, clock="09:15")
            self.assertTrue(form.is_valid())
            self.assertEqual(form.cleaned_data["received_at"], found_at)
            self.assertEqual(self.errors(self.receipt(found_at, day="0001-01-01")), {"received_time"})
            self.assertEqual(self.errors(self.receipt(found_at, confirmed="")), {"confirmed"})
            self.assertEqual(self.errors(self.receipt(found_at, day="", clock="")), {"received_date", "received_time"})

    def test_report_time(self):
        data = dict(found_detail="ร่ม", found_place="ห้องสมุด", return_point=DESK)
        with frozen():
            for stamp, wrong in (("2026-12-30T14:30", set()), ("2026-12-30T14:31", {"found_at"}),
                                 ("0001-01-01T00:00", {"found_at"}), ("1999-12-31T23:59", {"found_at"}), ("", {"found_at"})):
                with self.subTest(stamp=stamp):
                    self.assertEqual(self.errors(ReportForm(data | {"found_at": stamp})), wrong)

    def test_delivery_time_and_checks(self):
        claim = Claim(report_id=1, decided_at=at(2026, 12, 30, 14, 28, 10))
        data = dict(return_point=DESK, identity="on", delivered="on")
        with frozen():
            for clock, wrong in (("14:27", {"handed_at"}), ("14:28", set()), ("14:29", set()), ("14:31", {"handed_at"})):
                with self.subTest(clock=clock):
                    form = DeliveryForm(claim, data | {"handed_at": "2026-12-30T" + clock})
                    self.assertEqual(self.errors(form), wrong)
                    if not wrong:
                        self.assertGreaterEqual(form.cleaned_data["handed_at"], claim.decided_at)
            self.assertEqual(self.errors(DeliveryForm(claim, {"handed_at": "2026-12-30T14:29", "return_point": DESK})),
                             {"identity", "delivered"})
            self.assertNotIn("lost_post", DeliveryForm(claim).fields)

    def test_claim_needs_an_answer_or_a_photo(self):
        photo = upload(Image.new("RGB", (4, 4)))
        self.assertEqual(self.errors(ClaimForm({"private_answer": "  "})), {"__all__"})
        self.assertEqual(self.errors(ClaimForm({"private_answer": "มีรอยขีด"})), set())
        self.assertEqual(self.errors(ClaimForm({}, {"evidence": photo})), set())
        self.assertEqual(self.errors(ClaimForm({"private_answer": "ก" * 3001})), {"private_answer"})
        self.assertEqual(self.errors(ClaimForm({}, {"evidence": damaged_png()})), {"evidence"})

    def test_chat_message_length(self):
        for body, wrong in (("ก" * 1000, set()), ("ก" * 1001, {"body"}), (" \n ", {"body"})):
            self.assertEqual(self.errors(ChatForm({"body": body})), wrong)

    def test_registration_rules(self):
        good = dict(first_name="มีนา", last_name="ใจดี", email="a@example.org", phone_number="0812345678",
                    password="12345678", confirm="12345678")
        with mock.patch.object(RegisterForm, "model") as model:
            model.objects.filter.return_value.exists.return_value = False
            for changes, wrong in (
                ({}, set()), ({"phone_number": "812345678"}, {"phone_number"}), ({"phone_number": "08123456789"}, {"phone_number"}),
                ({"phone_number": "๐๘๑๒๓๔๕๖๗๘"}, {"phone_number"}), ({"email": "a@"}, {"email"}),
                ({"password": "1234567", "confirm": "1234567"}, {"password", "confirm"}), ({"confirm": "12345679"}, {"confirm"}),
                ({"first_name": "  "}, {"first_name"}),
            ):
                with self.subTest(changes=changes):
                    self.assertEqual(self.errors(RegisterForm(good | changes)), wrong)
            model.objects.filter.return_value.exists.return_value = True
            self.assertEqual(self.errors(RegisterForm(good)), {"email", "phone_number"})


class AccountHelperTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_limit_counts_each_key_alone(self):
        self.assertEqual([accounts.allowed("a", 2, 60) for _ in range(4)], [True, True, False, False])
        self.assertTrue(accounts.allowed("b", 2, 60))

    def test_limit_that_expires_between_the_two_calls(self):
        with mock.patch.object(accounts.cache, "incr", side_effect=ValueError):
            self.assertTrue(accounts.allowed("a", 1, 60))

    def test_next_page_stays_on_this_site(self):
        for target, expected in (("/chat/", "/chat/"), ("//evil.example", ""), ("https://evil.example/", ""), ("/\\evil.example", ""),
                                 ("chat/", ""), ("", ""), ("/" + "a" * 2000, "")):
            with self.subTest(target=target[:20]):
                self.assertEqual(accounts.destination(RequestFactory().get("/login/", {"next": target})), expected)

    def test_otp_is_kept_only_as_a_keyed_hash(self):
        self.assertNotIn("123456", accounts.otp_hash("123456"))
        self.assertNotEqual(accounts.otp_hash("123456"), accounts.otp_hash("123457"))
        before = accounts.otp_hash("123456")
        with override_settings(SECRET_KEY="another"):
            self.assertNotEqual(accounts.otp_hash("123456"), before)

    def test_verification_needs_both_channels_or_local_mode(self):
        for local, email, sms, expected in ((True, False, False, True), (False, True, True, True),
                                            (False, True, False, False), (False, False, True, False)):
            with override_settings(LOCAL_VERIFICATION=local, EMAIL_LIVE=email, SMS_LIVE=sms):
                self.assertEqual(accounts.can_verify(), expected)

    def test_password_is_hashed_and_marks_follow_it(self):
        person = Account()
        person.set_password("first-pass")
        mark = person.password_mark("session")
        self.assertNotIn("first-pass", person.password_hash)
        self.assertTrue(person.check_password("first-pass"))
        self.assertFalse(person.check_password("First-pass"))
        self.assertNotEqual(mark, person.password_mark("reset-password"))
        person.set_password("second-pass")
        self.assertNotEqual(mark, person.password_mark("session"))


@override_settings(SMS_API_KEY="key", SMS_API_SECRET="secret", SMS_SENDER="Demo")
class SmsTests(SimpleTestCase):
    def send(self, **result):
        with mock.patch.object(delivery, "urlopen", **result) as opened, self.assertLogs("django.server") as logs:
            delivery.log.warning("start")  # assertLogs needs at least one line
            sent = delivery.send_otp("0812345678", "654321")
        return sent, opened, " ".join(logs.output[1:])

    def reply(self, text):
        return mock.MagicMock(**{"__enter__.return_value": BytesIO(text)})

    def test_sent(self):
        sent, opened, log = self.send(return_value=self.reply(b'{"phone_number_list": [{"number": "0812345678"}]}'))
        body = parse_qs(opened.call_args.args[0].data.decode())
        self.assertEqual((sent, log, body["msisdn"], body["sender"]), (True, "", ["0812345678"], ["Demo"]))
        self.assertIn("654321", body["message"][0])
        self.assertLessEqual(len(body["message"][0]), 70)  # one credit

    def test_failures_are_logged_without_the_number_or_the_code(self):
        def refused(text):
            return HTTPError("https://sms.example", 400, "Bad", HTTPMessage(), BytesIO(text))

        for name, result, reason in (
            ("number refused", {"return_value": self.reply(b'{"phone_number_list": []}')}, "number refused"),
            ("not json", {"return_value": self.reply(b"<html>")}, "JSONDecodeError"),
            ("a list", {"return_value": self.reply(b"[]")}, "AttributeError"),
            ("offline", {"side_effect": OSError}, "OSError"),
            ("named error", {"side_effect": refused(b'{"error": {"name": "ERROR_SENDER"}}')}, "HTTP 400 ERROR_SENDER"),
            ("unnamed error", {"side_effect": refused(b"oops")}, "HTTP 400"),
        ):
            with self.subTest(name):
                sent, _, log = self.send(**result)
                self.assertFalse(sent)
                self.assertIn(reason, log)
                for secret in ("0812345678", "654321", "secret"):
                    self.assertNotIn(secret, log)


class SearchTests(SimpleTestCase):
    def found(self, text, history):
        """The filter that would run, or None when nothing can match."""
        rows = mock.Mock()
        rows.none.return_value = None
        rows.filter.side_effect = lambda *either, **exact: either or exact
        result = search(rows, text, history)
        return "all" if result is rows else str(result[0]) if isinstance(result, tuple) else result

    def test_reference_numbers(self):
        for text, waiting, history in (
            ("", "all", "all"), ("C012", {"claim_id": 12}, {"claim_id": 12}), ("H012", None, {"pk": 12}),
            ("12", {"claim_id": 12}, "(OR: ('pk', 12), ('claim_id', 12))"), ("P012", None, None), ("C", None, None),
            ("CH12", None, None), ("C-1", None, None), ("²", None, None), ("C12345678901", None, None),
        ):
            with self.subTest(text=text):
                self.assertEqual((self.found(text, False), self.found(text, True)), (waiting, history))


class ModelRuleTests(Sample, TestCase):
    """Rules in save() that no page can reach, because the forms stop the person first."""

    @classmethod
    def setUpTestData(cls):
        cls.add_people()

    def refuse(self, row, **changes):
        for name, value in changes.items():
            setattr(row, name, value)
        with self.assertRaises(ValidationError):
            row.save()
        row.refresh_from_db()

    def test_owner_and_kind_of_a_post_never_change(self):
        post = self.add_post(LOST, self.u1)
        self.refuse(post, author_user=self.u2)
        self.refuse(post, post_type=PostType.FOUND)

    def test_only_a_handover_closes_a_post(self):
        self.refuse(self.add_post(LOST, self.u1), post_status="คืนแล้ว")

    def test_only_a_published_lost_post_ends_as_found_by_its_owner(self):
        closed = "เจอของเองแล้ว"
        self.refuse(self.p014(), post_status=closed)
        self.refuse(self.add_post(LOST, self.u1, status=PostStatus.PENDING), post_status=closed)
        self.refuse(self.add_post(LOST, self.u1, status=PostStatus.REVISE, note="แก้"), post_status=closed)
        self.refuse(self.add_post(LOST, self.s1), post_status=closed)
        post = self.p001()
        post.post_status = closed
        post.save()
        for status in (PostStatus.PUBLISHED, PostStatus.PENDING, PostStatus.RETURNED):
            self.refuse(post, post_status=status)

    def test_report_keeps_its_post_and_reporter(self):
        report = self.r002(self.p004(), received=False)
        self.refuse(report, reporter_user=self.u1)
        self.refuse(report, lost_post=self.p001())

    def test_claim_keeps_its_claimant_and_its_result(self):
        claim = self.add_claim(self.u1, self.p014())
        self.refuse(claim, claimant=self.u3)
        done = self.add_claim(self.u1, self.p014(), status=ClaimStatus.APPROVED)
        self.refuse(done, claim_status=ClaimStatus.REJECTED)

    def test_handover_needs_an_approval_first_and_is_never_edited(self):
        waiting = self.add_claim(self.u1, self.p014())
        approved = self.add_claim(self.u1, self.p014(), status=ClaimStatus.APPROVED)
        for claim, when in ((waiting, timezone.now()), (approved, approved.decided_at - timedelta(seconds=1))):
            with self.assertRaises(ValidationError):
                Handover.objects.create(claim=claim, handover_staff=self.s1, return_point=DESK, handed_at=when)
        row = Handover.objects.create(claim=approved, handover_staff=self.s1, return_point=DESK)
        self.refuse(row, return_point="ที่อื่น")

    def test_direct_report_names_no_second_lost_post(self):
        post = self.p004()
        claim = self.add_claim(self.u3, self.r002(post), status=ClaimStatus.APPROVED)
        with self.assertRaises(ValidationError):
            Handover.objects.create(claim=claim, handover_staff=self.s1, return_point=DESK, lost_post=post)
        self.assertEqual(self.status(post), "เผยแพร่แล้ว")
