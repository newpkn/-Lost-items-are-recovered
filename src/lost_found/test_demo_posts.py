"""The sample posts for demonstrations: added through the normal rules, and removable without touching others."""
from datetime import date
from io import StringIO

from django.core.files.storage import default_storage
from django.core.management import CommandError, call_command
from django.test import TestCase

from .models import Claim, Post, Staff
from .reports import recommendations
from .test_cases import FOUND, LOST, Sample


class DemoPosts(Sample, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.add_people()
        cls.admin = Staff.objects.get(permission_level=1)

    def run_command(self, *args, **options):
        output = StringIO()
        call_command("demo_posts", *args, stdout=output, **options)
        return output.getvalue()

    def test_add_match_and_remove(self):
        own = self.add_post(FOUND, self.u2, "ลูกบอล", "ของเล่น", "ครีม", "สวน", date(2026, 12, 1))
        self.run_command("add", staff=self.admin.pk, member=self.u1.pk)
        found = Post.objects.published().filter(author_staff=self.admin)
        lost = Post.objects.published().filter(author_user=self.u1, post_type=LOST)
        self.assertEqual((found.count(), found.values("item_name").distinct().count(), lost.count()), (40, 40, 2))
        self.assertFalse(found.exclude(post_type=FOUND).exists())
        same, other = lost.order_by("pk")
        self.assertEqual([same.item_name, 100], [recommendations(same)[0].item_name, recommendations(same)[0].score])
        self.assertLess(recommendations(same)[1].score, 100)
        self.assertEqual(recommendations(other), [])
        paths = list(found.values_list("image_path", flat=True))
        self.assertTrue(all(map(default_storage.exists, paths)))
        with self.assertRaisesMessage(CommandError, "already"):
            self.run_command("add", staff=self.admin.pk, member=self.u1.pk)

        claimed = found.first()
        Claim.objects.create(claimant=self.u1, found_post=claimed, private_answer="ทดสอบ")
        self.assertIn("Removed 41 sample posts, kept 1", self.run_command("remove"))
        self.assertEqual(set(Post.objects.values_list("pk", flat=True)), {own.pk, claimed.pk})
        self.assertEqual([path for path in paths if default_storage.exists(path)], [claimed.image_path])

    def test_needs_a_level_one_staff_and_a_member(self):
        for staff in Staff.objects.exclude(permission_level=1):
            with self.assertRaises(CommandError):
                self.run_command("add", staff=staff.pk, member=self.u1.pk)
        with self.assertRaises(CommandError):
            self.run_command("add", staff=self.admin.pk)
        self.assertFalse(Post.objects.exists())
