"""Google Cloud service-to-service auth: ID tokens for calling private Cloud Run services."""
from __future__ import annotations

import threading
import time

_cache: dict[str, tuple[str, float]] = {}
_lock = threading.Lock()


def id_token(audience: str) -> str:
    """ID token for `audience` (the target service URL), from the metadata server; cached ~50 min."""
    with _lock:
        tok = _cache.get(audience)
        if tok and tok[1] > time.time() + 60:
            return tok[0]
    import google.auth.transport.requests
    import google.oauth2.id_token

    token = google.oauth2.id_token.fetch_id_token(google.auth.transport.requests.Request(), audience)
    with _lock:
        _cache[audience] = (token, time.time() + 50 * 60)
    return token


def audience(url: str) -> str:
    from urllib.parse import urlsplit

    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}"
