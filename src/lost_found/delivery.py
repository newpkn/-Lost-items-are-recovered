"""Send the verification link by email (SMTP) and the OTP by SMS (ThaiBulkSMS API v2)."""
import base64
import json
import logging
from http.client import HTTPException
from smtplib import SMTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.mail import send_mail

SMS_URL = "https://api-v2.thaibulksms.com/sms"
log = logging.getLogger("django.server")


def send_link(address, link):
    try:
        send_mail("ยืนยันอีเมล | ของหายได้คืน",
                  f"กดลิงก์นี้เพื่อยืนยันอีเมลของคุณ ลิงก์ใช้ได้ 5 นาที\n\n{link}\n\n"
                  "ถ้าคุณไม่ได้สมัครสมาชิก ไม่ต้องทำอะไร", None, [address])
    except (SMTPException, OSError, ValueError) as error:
        log.warning("Verification email not sent: %s", type(error).__name__)
        return False
    return True


def send_otp(phone, otp):
    # One Thai SMS holds 70 characters; longer text costs a second credit.
    body = {"msisdn": phone, "sender": settings.SMS_SENDER,
            "message": f"รหัส OTP ของหายได้คืน: {otp} ใช้ได้ 5 นาที ห้ามบอกผู้อื่น"}
    login = base64.b64encode(f"{settings.SMS_API_KEY}:{settings.SMS_API_SECRET}".encode()).decode()
    request = Request(SMS_URL, urlencode(body).encode(), {"Authorization": f"Basic {login}"})
    try:
        with urlopen(request, timeout=10) as reply:
            if json.load(reply).get("phone_number_list"):
                return True
        reason = "number refused"
    except HTTPError as error:
        reason = f"HTTP {error.code} {error_name(error)}"
    except (OSError, HTTPException, ValueError, AttributeError) as error:
        reason = type(error).__name__
    # Never log the number, the code or the key.
    log.warning("OTP SMS not sent: %s", reason)
    return False


def error_name(reply):
    """ThaiBulkSMS names the problem, such as ERROR_USER_TRIAL or ERROR_SENDER."""
    try:
        return str(json.load(reply)["error"]["name"])[:60]
    except (OSError, HTTPException, ValueError, KeyError, TypeError):
        return ""
