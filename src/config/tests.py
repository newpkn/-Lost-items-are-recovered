import os
from runpy import run_path
from unittest.mock import patch

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import OperationalError
from django.test import Client, SimpleTestCase


class StartupTests(SimpleTestCase):
    @patch("config.views.connection")
    def test_database_result_is_checked(self, connection):
        db = connection.cursor.return_value.__enter__.return_value
        db.fetchone.return_value = (1,)
        response = self.client.get("/health/")
        db.execute.assert_called_once_with("SELECT 1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"web": "ok", "db": "ok"})
        self.assertContains(self.client.get("/status/"), "เชื่อมต่อฐานข้อมูลแล้ว")

    @patch("config.views.connection")
    def test_database_failure_is_visible(self, connection):
        connection.cursor.side_effect = OperationalError("unavailable")
        self.assertEqual(self.client.get("/health/").status_code, 503)
        self.assertContains(self.client.get("/status/"), "ยังเชื่อมต่อฐานข้อมูลไม่ได้")


class ErrorPageTests(SimpleTestCase):
    """What people see with DEBUG off: a Thai page, with no internals and no database needed."""

    def shown(self, response, code, text):
        self.assertContains(response, text, status_code=code)
        self.assertContains(response, 'href="/"', status_code=code)
        self.assertNotContains(response, "Traceback", status_code=code)

    def test_debug_is_off_by_default(self):
        with patch.dict("os.environ"):
            os.environ.pop("DJANGO_DEBUG", None)
            self.assertFalse(run_path(settings.BASE_DIR / "config/settings.py")["DEBUG"])
            os.environ["DJANGO_DEBUG"] = "1"
            self.assertTrue(run_path(settings.BASE_DIR / "config/settings.py")["DEBUG"])

    def test_not_found(self):
        self.shown(self.client.get("/nothing-here/"), 404, "ไม่พบหน้านี้")

    def test_bad_host(self):
        with self.assertLogs("django.security.DisallowedHost"):
            self.shown(self.client.get("/health/", headers={"host": "evil.example"}), 400, "คำขอไม่ถูกต้อง")

    def test_forbidden(self):
        with patch("config.views.database_ready", side_effect=PermissionDenied("internal reason")):
            response = self.client.get("/health/")
        self.shown(response, 403, "คุณไม่มีสิทธิ์เปิดหน้านี้")
        self.assertNotContains(response, "internal reason", status_code=403)

    def test_expired_form(self):
        with self.assertLogs("django.security.csrf"):
            self.shown(Client(enforce_csrf_checks=True).post("/login/"), 403, "หน้านี้หมดอายุแล้ว")

    def test_crash_is_hidden_from_people_but_logged(self):
        self.client.raise_request_exception = False
        with patch("config.views.database_ready", side_effect=RuntimeError("secret detail")), \
                self.assertLogs("django.request", "ERROR") as logs:
            response = self.client.get("/health/")
        self.shown(response, 500, "ระบบขัดข้องชั่วคราว")
        self.assertNotContains(response, "secret detail", status_code=500)
        self.assertIn("secret detail", logs.output[0])

    def test_static_files_are_served(self):
        response = self.client.get("/static/site.css")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/css", response["Content-Type"])
