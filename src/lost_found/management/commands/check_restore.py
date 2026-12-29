"""Check a restored database and its pictures against the backup's manifest (NFR-4.10). Read-only."""
import json
from pathlib import Path

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from PIL import Image

from lost_found.models import Claim, Post


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument("manifest", type=Path)
        parser.add_argument("media", type=Path)

    def handle(self, manifest, media, **options):
        expected = json.loads(manifest.read_text(encoding="utf-8-sig"))["rows"]
        problems, rows = [], 0
        with connection.cursor() as cursor:
            for model in apps.get_app_config("lost_found").get_models():
                table = model._meta.db_table
                cursor.execute(f"SELECT COUNT(*) FROM {connection.ops.quote_name(table)}")
                found, wanted = cursor.fetchone()[0], expected.get(table, 0)
                rows += found
                if found != wanted:
                    problems.append(f"{table}: {found} rows, expected {wanted}")
        paths = [path for query in (Post.objects.values_list("image_path", flat=True),
                                    Claim.objects.values_list("evidence_image_path", flat=True))
                 for path in query if path]
        for path in paths:
            try:
                with Image.open(media / path) as picture:
                    picture.verify()
            except Exception as error:  # Any unreadable picture is a failed restore; report them all.
                problems.append(f"{path}: {type(error).__name__}")
        if problems:
            raise CommandError("Restore check failed:\n" + "\n".join(problems[:20]))
        self.stdout.write(f"OK {rows} rows, {len(paths)} pictures")
