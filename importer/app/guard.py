"""Keep other websites away from this app."""

import ipaddress
import os
from urllib.parse import urlsplit

from flask import abort, request

HOME_SUFFIXES = (".local", ".lan", ".home.arpa", ".internal", ".localhost")
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


def protect(app) -> None:
    extra = {h.strip().lower() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()}

    @app.before_request
    def check():
        host = _name(request.host)
        # A public name pointed at a home address (DNS rebinding) is refused.
        if not (host in extra or _is_home(host)):
            abort(421)
        origin = request.headers.get("Origin")
        if request.method == "POST" and origin is not None:
            try:
                sender = urlsplit(origin).netloc
            except ValueError:
                sender = ""
            if sender.lower() != request.host.lower():
                abort(403)

    @app.after_request
    def headers(response):
        for name, value in HEADERS.items():
            response.headers[name] = value
        return response


def _name(host: str) -> str:
    """The host without its port."""
    host = host.lower()
    if host.startswith("["):
        return host[1:].split("]")[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def _is_home(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    if not host:
        return False
    return "." not in host or host.endswith(HOME_SUFFIXES)
