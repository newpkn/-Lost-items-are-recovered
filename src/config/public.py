"""What changes once the site is reachable from the internet, behind Tailscale (PUBLIC_HOST)."""

from ipaddress import ip_address, ip_network

from django.conf import settings
from django.core.exceptions import SuspiciousOperation

# Photos are limited to 5 MB by the forms, but only after the whole upload is on this disk.
MAX_BODY = 30 * 1024 * 1024


def client_ip(request):
    """The visitor's address, for the login and OTP limits."""
    address = request.META.get("REMOTE_ADDR", "")
    if settings.PUBLIC_HOST:
        # Everyone arrives through Tailscale, which replaces this header with the real address.
        address = request.META.get("HTTP_X_FORWARDED_FOR", address).rsplit(",", 1)[-1].strip()
    try:
        ip = ip_address(address)
        # One home or phone owns a whole /64, so a new address in it is not a new visitor.
        return str(ip_network((int(ip), 64), strict=False)) if ip.version == 6 else str(ip)
    except ValueError:
        return address


def limit_body(get_response):
    def middleware(request):
        if int(request.META.get("CONTENT_LENGTH") or 0) > MAX_BODY:
            raise SuspiciousOperation("Request body too large")
        return get_response(request)
    return middleware
