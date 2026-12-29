"""Add or remove the 42 sample posts in demo_posts/: 40 found items by staff, 2 lost items by a member.

Everything goes through Post.save(), so the staff permission rules still apply (BR-1.10, BR-2.1).
"""
import csv
from datetime import date, datetime, time, timedelta
from pathlib import Path

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import ProtectedError
from django.utils import timezone

from lost_found.models import Account, Post, PostStatus, PostType, Staff

FOLDER = Path(__file__).parents[2] / "demo_posts"
MARK = "posts/demo-"  # The picture name marks a sample; uploaded pictures never start like this.


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["add", "remove"])
        parser.add_argument("--staff", type=int, help="staff_id, level 1 (add)")
        parser.add_argument("--member", type=int, help="user_id who lost the two items (add)")

    def handle(self, action, staff, member, **options):
        self.add(staff, member) if action == "add" else self.remove()

    def add(self, staff_id, member_id):
        staff = Staff.objects.filter(pk=staff_id, is_active=True, permission_level=1).first()
        member = Account.objects.filter(pk=member_id, email_verified=True, phone_verified=True).first()
        if not staff or not member:
            raise CommandError("Give --staff (active, level 1) and --member (verified)")
        if Post.objects.filter(image_path__startswith=MARK).exists():
            raise CommandError("Sample posts are already there; remove them first")
        with (FOLDER / "posts.csv").open(encoding="utf-8", newline="") as file:
            rows = list(csv.DictReader(file))
        saved = []
        try:
            with transaction.atomic():
                for row in rows:
                    number, kind = int(row.pop("no")), row.pop("type")
                    row["event_date"] = date.fromisoformat(row["event_date"])
                    row["event_time"] = time.fromisoformat(row["event_time"])
                    found = kind == PostType.FOUND
                    picture = ContentFile((FOLDER / f"{number:02}.jpg").read_bytes())
                    saved.append(default_storage.save(f"{MARK}{number:02}.jpg", picture))
                    post = Post(post_type=kind, image_path=saved[-1], author_staff=staff if found else None,
                                author_user=None if found else member, **row)
                    post.save()
                    if found:
                        happened = timezone.make_aware(datetime.combine(post.event_date, post.event_time))
                        post.received_at = happened + timedelta(minutes=30)
                        post.received_by_staff, post.return_point = staff, staff.return_point
                    post.post_status = PostStatus.PUBLISHED
                    post.reviewed_by_staff, post.reviewed_at = staff, timezone.now()
                    post.save()
        except Exception:
            for path in saved:
                default_storage.delete(path)
            raise
        self.stdout.write(f"Added {len(rows)} sample posts")

    def remove(self):
        removed = kept = 0
        for post in Post.objects.filter(image_path__startswith=MARK):
            label, path = f"P{post.pk:03}", post.image_path
            try:
                post.delete()
            except ProtectedError:
                kept += 1
                self.stdout.write(f"Kept {label}: it has a claim, report or handover")
                continue
            default_storage.delete(path)
            removed += 1
        self.stdout.write(f"Removed {removed} sample posts, kept {kept}")
