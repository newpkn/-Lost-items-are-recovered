"""Exercise the normalized tables and their constraints against a disposable MySQL."""

from contextlib import contextmanager
from datetime import time, timedelta

from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.utils import timezone

from .models import (
    Account, ChatMessage, Claim, ClaimStatus, FoundReport, Handover, Post, PostStatus,
    PostType, ReportStatus, Staff,
)


class RecoveryDataTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.now = timezone.now()
        cls.point = "ห้องประชาสัมพันธ์"

        def login(model, n, **data):
            account = model(
                first_name="มีนา", last_name="ใจดี", email=f"demo{n}@example.org",
                phone_number=f"081234000{n}", **data,
            )
            account.set_password(None)  # disabled credentials in fixtures
            account.save()
            return account

        cls.owner = login(Account, 1, email_verified=True, phone_verified=True)
        cls.finder = login(Account, 2, email_verified=True, phone_verified=True)
        cls.other = login(Account, 6, email_verified=True, phone_verified=True)
        cls.admin = login(Staff, 3, permission_level=1, return_point=cls.point)
        cls.officer = login(Staff, 4, permission_level=2, return_point=cls.point)
        cls.poster = login(Staff, 5, permission_level=3, return_point=cls.point)

    @contextmanager
    def mysql_rejects(self, error=3819):
        # Roll back only the invalid statement. 3819 = check constraint violation.
        with self.assertRaises(DatabaseError) as exc, transaction.atomic():
            yield
        self.assertEqual(exc.exception.args[0], error)

    def post(self, kind=PostType.LOST, *, publish=True, **overrides):
        data = dict(
            post_type=kind, author_user=self.owner, item_name="กระติกน้ำ",
            category_text="ภาชนะใส่น้ำ", color_text="ฟ้า", place_text="โรงอาหาร",
            event_date=self.now.date(), public_detail="กระติกฝาเกลียว",
            private_detail="อักษรใต้ขวด",
        )
        if kind == PostType.FOUND:
            data.update(author_user=self.finder, event_time=time(8), image_path="found.jpg")
        post = Post.objects.create(**(data | overrides))
        if publish:
            if kind == PostType.FOUND:
                post.received_by_staff = self.officer
                post.return_point = self.point
                post.received_at = self.now
            post.reviewed_by_staff = self.admin
            post.reviewed_at = self.now
            post.post_status = PostStatus.PUBLISHED
            post.save()
        return post

    def report(self, post, *, receive=True, **overrides):
        data = dict(
            lost_post=post, found_detail="ฝาเกลียว", found_place="โรงอาหาร",
            found_at=self.now, return_point=self.point, reporter_user=self.finder,
        )
        report = FoundReport.objects.create(**(data | overrides))
        if receive:
            report.received_at = self.now
            report.received_by_staff = self.officer
            report.report_status = ReportStatus.RECEIVED
            report.save()
        return report

    def claim(self, **overrides):
        data = dict(claimant=self.owner, private_answer="อักษรใต้ขวด", submitted_at=self.now)
        return Claim.objects.create(**(data | overrides))

    def approve(self, claim, staff=None):
        claim.inspected_by_staff = self.officer
        claim.inspection_note = "หลักฐานตรงกัน"
        claim.inspected_at = self.now
        claim.decided_by_staff = staff or self.admin
        claim.decision_note = "ยืนยันเจ้าของ"
        claim.decided_at = self.now
        claim.claim_status = ClaimStatus.APPROVED
        claim.save()
        return claim

    def deliver(self, claim, **overrides):
        data = dict(claim=claim, handover_staff=self.officer, return_point=self.point)
        return Handover.objects.create(**(data | overrides))

    def test_seven_tables_and_primary_keys(self):
        expected = {
            "ACCOUNT": ("user_id", 8), "STAFF": ("staff_id", 9), "POST": ("post_id", 20),
            "FOUND_REPORT": ("report_id", 12), "CLAIM": ("claim_id", 14),
            "HANDOVER": ("handover_id", 6), "CHAT_MESSAGE": ("message_id", 6),
        }
        with connection.cursor() as db:
            db.execute("""
                SELECT table_name, MAX(IF(column_key='PRI', column_name, NULL)), COUNT(*)
                FROM information_schema.columns
                WHERE table_schema=DATABASE() AND table_name <> 'django_migrations'
                GROUP BY table_name
            """)
            self.assertEqual({t: (pk, n) for t, pk, n in db.fetchall()}, expected)
            db.execute("""
                SELECT COUNT(*) FROM information_schema.key_column_usage
                WHERE table_schema=DATABASE() AND referenced_table_name IS NOT NULL
            """)
            self.assertEqual(db.fetchone()[0], 18)

    def test_p1_hash_and_unique_contact_info(self):
        self.owner.set_password("only-a-test")
        self.owner.save()
        self.owner.refresh_from_db()
        self.assertNotEqual(self.owner.password_hash, "only-a-test")
        self.assertTrue(self.owner.check_password("only-a-test"))
        self.assertTrue(self.owner.phone_number.startswith("0"))
        for key in ("phone_number", "email"):
            with self.mysql_rejects(1062):
                Account.objects.filter(pk=self.finder.pk).update(**{key: getattr(self.owner, key)})

    def test_p1_prevent_accidental_plaintext_storage(self):
        self.owner.password_hash = "not-a-hash"
        with self.assertRaises(ValidationError):
            self.owner.save()

    def test_p1_permission_level_restricted(self):
        with self.mysql_rejects():
            Staff.objects.filter(pk=self.admin.pk).update(permission_level=4)

    def test_p2_one_author_including_staff_posting_on_behalf(self):
        with self.mysql_rejects():
            self.post(author_user=None)
        with self.mysql_rejects():
            self.post(author_staff=self.poster)
        found = self.post(PostType.FOUND, author_user=None, author_staff=self.poster)
        self.assertEqual(found.author_staff_id, self.poster.pk)
        self.assertEqual(found.reviewed_by_staff_id, self.admin.pk)

    def test_p2_found_requires_time_photo_and_receipt_before_publish(self):
        with self.mysql_rejects():
            self.post(PostType.FOUND, image_path=None)
        found = self.post(PostType.FOUND, publish=False)
        with self.mysql_rejects():
            Post.objects.filter(pk=found.pk).update(
                post_status=PostStatus.PUBLISHED, reviewed_by_staff=self.admin, reviewed_at=self.now
            )

    def test_p2_only_level_one_publishes(self):
        post = self.post(publish=False)
        post.reviewed_by_staff = self.officer
        post.reviewed_at = self.now
        post.post_status = PostStatus.PUBLISHED
        with self.assertRaises(ValidationError):
            post.save()

    def test_no_skipping_initial_reviews(self):
        with self.assertRaises(ValidationError):
            self.post(post_status=PostStatus.PUBLISHED)
        with self.assertRaises(ValidationError):
            self.report(self.post(), report_status=ReportStatus.RECEIVED)
        with self.assertRaises(ValidationError):
            self.claim(found_post=self.post(PostType.FOUND), claim_status=ClaimStatus.APPROVED)

    def test_p3_public_columns_and_status(self):
        post = self.post()
        self.post(publish=False)
        item, = Post.objects.public_details()
        self.assertEqual(item["item_name"], "กระติกน้ำ")
        self.assertNotIn("private_detail", item)
        self.assertNotIn("author_user_id", item)
        with self.assertRaises(ProtectedError):
            post.author_user.delete()

    def test_p4_only_open_lost_posts_and_one_reporter(self):
        with self.assertRaises(ValidationError):
            self.report(self.post(PostType.FOUND))
        post = self.post()
        with self.mysql_rejects():
            self.report(post, recorded_by_staff=self.officer)
        report = self.report(
            post, reporter_user=None, recorded_by_staff=self.officer, reporter_name="ต้น"
        )
        self.assertEqual(report.report_status, ReportStatus.RECEIVED)

    def test_p5_requires_exactly_one_source_and_evidence(self):
        found = self.post(PostType.FOUND)
        report = self.report(self.post())
        with self.mysql_rejects():
            self.claim()
        with self.mysql_rejects():
            self.claim(found_post=found, report=report)
        with self.mysql_rejects():
            self.claim(found_post=found, private_answer="   ")
        self.claim(found_post=found, private_answer=None, evidence_image_path="evidence.jpg")

    def test_p5_rejects_wrong_post_and_unreceived_or_unrelated_report(self):
        lost = self.post()
        with self.assertRaises(ValidationError):
            self.claim(found_post=lost)
        with self.assertRaises(ValidationError):
            self.claim(report=self.report(lost, receive=False))
        with self.assertRaises(ValidationError):
            self.claim(report=self.report(lost), claimant=self.finder)

    def test_p5_two_claimants_but_one_approval_per_post(self):
        found = self.post(PostType.FOUND)
        with self.assertRaises(ValidationError):  # nobody claims the item they posted as found
            self.claim(found_post=found, claimant=self.finder)
        first = self.claim(found_post=found)
        second = self.claim(found_post=found, claimant=self.other)
        self.approve(first)
        with self.mysql_rejects(1062):
            self.approve(second)

    def test_p5_one_approval_per_report(self):
        report = self.report(self.post())
        first, second = self.claim(report=report), self.claim(report=report)
        self.approve(first)
        with self.mysql_rejects(1062):
            self.approve(second)

    def test_p5_decision_requires_level_one(self):
        pending = self.claim(found_post=self.post(PostType.FOUND))
        with self.assertRaises(ValidationError):
            self.approve(pending, staff=self.officer)

    def test_p6_requires_approved_claim_and_active_level_one_or_two(self):
        pending = self.claim(found_post=self.post(PostType.FOUND))
        with self.assertRaises(ValidationError):
            self.deliver(pending)
        approved = self.approve(pending)
        with self.assertRaises(ValidationError):
            self.deliver(approved, handover_staff=self.poster)
        with self.assertRaises(ValidationError):
            self.deliver(approved, handed_at=self.now - timedelta(minutes=1))
        Staff.objects.filter(pk=self.officer.pk).update(is_active=False)
        with self.assertRaises(ValidationError):
            self.deliver(approved)
        self.assertFalse(Handover.objects.exists())

    def test_p6_only_found_post_and_duplicate_handover(self):
        found = self.post(PostType.FOUND)
        claim = self.approve(self.claim(found_post=found))
        receipt = self.deliver(claim)
        self.assertEqual(receipt.claim.claimant, self.owner)
        self.assertIsNone(receipt.lost_post_id)
        self.assertFalse(Post.objects.public_details().exists())
        with self.assertRaises(ValidationError):
            self.claim(found_post=found)
        # Bypass model save() to check the MySQL UNIQUE constraint itself.
        with self.mysql_rejects(1062):
            Handover.objects.bulk_create([
                Handover(claim=claim, handover_staff=self.officer, return_point=self.point)
            ])

    def test_p6_matched_pair_closes_only_confirmed_posts(self):
        lost, found, unrelated = self.post(), self.post(PostType.FOUND), self.post()
        self.deliver(self.approve(self.claim(found_post=found)), lost_post=lost)
        self.assertEqual(list(Post.objects.published()), [unrelated])

    def test_p6_report_closes_only_one_report_and_its_lost_post(self):
        lost = self.post()
        report, other = self.report(lost), self.report(lost)
        receipt = self.deliver(self.approve(self.claim(report=report)))
        self.assertIsNone(receipt.lost_post_id)
        self.assertEqual(receipt.claim.report.lost_post_id, lost.pk)
        report.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(report.report_status, ReportStatus.RETURNED)
        self.assertEqual(other.report_status, ReportStatus.RECEIVED)
        self.assertFalse(Post.objects.published().exists())

    def test_p6_failed_insert_rolls_back_status_changes(self):
        report = self.report(self.post())
        claim = self.approve(self.claim(report=report))
        with self.mysql_rejects():
            self.deliver(claim, return_point="")
        report.refresh_from_db()
        self.assertEqual(report.report_status, ReportStatus.RECEIVED)
        self.assertEqual(report.lost_post.post_status, PostStatus.PUBLISHED)
        self.assertFalse(Handover.objects.exists())

    def test_p6_incorrect_owner_rolls_back_both_changes(self):
        found = self.post(PostType.FOUND)
        wrong = self.post(author_user=self.finder)
        claim = self.approve(self.claim(found_post=found))
        with self.assertRaises(ValidationError):
            self.deliver(claim, lost_post=wrong)
        self.assertEqual(Post.objects.published().count(), 2)
        self.assertFalse(Handover.objects.exists())

    def test_chat_needs_text_and_an_authorized_replier(self):
        with self.mysql_rejects():
            ChatMessage.objects.create(user=self.owner, body="  ")
        with self.assertRaises(ValidationError):
            ChatMessage.objects.create(user=self.owner, staff=self.poster, body="ตอบ")
        ChatMessage.objects.create(user=self.owner, staff=self.officer, body="ตอบ")
