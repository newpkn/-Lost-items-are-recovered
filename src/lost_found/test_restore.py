"""NFR-4.10: the check that runs after a restore accepts a full copy and rejects one with something missing."""
import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.apps import apps
from django.conf import settings
from django.core.management import CommandError, call_command
from django.test import TestCase

from .test_cases import Sample


class RestoreCheck(Sample, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.add_people()

    def check(self, **changed):
        rows = {model._meta.db_table: model.objects.count()
                for model in apps.get_app_config("lost_found").get_models()}
        with TemporaryDirectory() as folder:
            manifest = Path(folder) / "manifest.json"
            manifest.write_text(json.dumps({"rows": rows | changed}))
            output = StringIO()
            call_command("check_restore", str(manifest), str(settings.MEDIA_ROOT), stdout=output)
            return output.getvalue()

    def test_full_copy_passes(self):
        self.p014()
        self.assertIn("OK 8 rows, 1 pictures", self.check())

    def test_missing_rows_or_pictures_fail(self):
        post = self.p014()
        with self.assertRaisesMessage(CommandError, "ACCOUNT: 4 rows, expected 5"):
            self.check(ACCOUNT=5)
        (Path(settings.MEDIA_ROOT) / post.image_path).unlink()
        with self.assertRaisesMessage(CommandError, post.image_path):
            self.check()
