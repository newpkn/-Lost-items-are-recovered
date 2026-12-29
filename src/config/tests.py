import os
from runpy import run_path
from unittest.mock import patch

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import OperationalError
from django.test import Client, RequestFactory, SimpleTestCase

from config.public import MAX_BODY, client_ip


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


class PublicSiteTests(SimpleTestCase):
    """PUBLIC_HOST puts the site on the internet, behind Tailscale's HTTPS (NFR-1.2)."""

    def loaded(self, **env):
        with patch.dict("os.environ"):
            for name in ("PUBLIC_HOST", "DJANGO_DEBUG", "LOCAL_VERIFICATION"):
                os.environ.pop(name, None)
            os.environ.update(env)
            return run_path(settings.BASE_DIR / "config/settings.py")

    def test_public_site_turns_the_development_helpers_off(self):
        risky = {"DJANGO_DEBUG": "1", "LOCAL_VERIFICATION": "1"}
        for name in ("site.example.ts.net", " https://site.example.ts.net/ "):
            public = self.loaded(PUBLIC_HOST=name, **risky)
            self.assertFalse(public["DEBUG"])
            self.assertFalse(public["LOCAL_VERIFICATION"])  # or strangers would see the OTP
            self.assertTrue(public["SESSION_COOKIE_SECURE"] and public["CSRF_COOKIE_SECURE"])
            self.assertIn("site.example.ts.net", public["ALLOWED_HOSTS"])

    def test_nothing_changes_without_a_public_name(self):
        local = self.loaded(PUBLIC_HOST="", DJANGO_DEBUG="1", LOCAL_VERIFICATION="1")
        self.assertTrue(local["DEBUG"] and local["LOCAL_VERIFICATION"])
        self.assertEqual(local["ALLOWED_HOSTS"], ["127.0.0.1", "localhost", "[::1]"])
        for name in ("SECURE_PROXY_SSL_HEADER", "SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE"):
            self.assertNotIn(name, local)

    def test_visitor_address(self):
        def seen(forwarded):
            return client_ip(RequestFactory().get("/", headers={"x-forwarded-for": forwarded}))
        self.assertEqual(seen("203.0.113.9"), "127.0.0.1")  # not public: anyone could write the header
        with self.settings(PUBLIC_HOST="site.example.ts.net"):
            self.assertEqual(seen("203.0.113.9"), "203.0.113.9")
            self.assertEqual(seen("1.1.1.1, 203.0.113.9"), "203.0.113.9")
            self.assertEqual(seen("2001:db8:1:2::5"), seen("2001:db8:1:2:ffff::9"))
            self.assertNotEqual(seen("2001:db8:1:2::5"), seen("2001:db8:1:3::5"))
            self.assertEqual(client_ip(RequestFactory().get("/")), "127.0.0.1")

    def test_huge_upload_is_refused_before_it_is_read(self):
        with self.assertLogs("django.security.SuspiciousOperation"):
            response = self.client.post("/login/", CONTENT_LENGTH=str(MAX_BODY + 1))
        self.assertContains(response, "คำขอไม่ถูกต้อง", status_code=400)
