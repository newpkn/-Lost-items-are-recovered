from unittest.mock import patch

from django.db import OperationalError
from django.test import SimpleTestCase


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
