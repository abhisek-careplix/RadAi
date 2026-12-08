"""Fetch a series straight from the Orthanc PACS.

Cloud Run caps an HTTP/1 request at 32 MB, so the API cannot post a CT series (often 100-500 MB) to this service.
It sends the Orthanc series id instead and this service pulls the archive itself; Orthanc streams it, which has
no size cap. On Cloud Run both services are private: Cloud Run IAM reads X-Serverless-Authorization (an ID token
from the metadata server) and Orthanc's own basic auth uses Authorization.

ORTHANC_URL, ORTHANC_USER (default radai), ORTHANC_PASSWORD, ORTHANC_AUTH (google on Cloud Run).
"""
from __future__ import annotations

import base64
import os
import threading
import time
import urllib.parse
import urllib.request

_tok: dict[str, tuple[str, float]] = {}
_lock = threading.Lock()


def _id_token(audience: str) -> str:
    with _lock:
        t = _tok.get(audience)
        if t and t[1] > time.time() + 60:
            return t[0]
    url = ("http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity?audience="
           + urllib.parse.quote(audience, safe=""))
    req = urllib.request.Request(url, headers={"Metadata-Flavor": "Google"})
    with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310 - fixed metadata-server URL
        token = r.read().decode()
    with _lock:
        _tok[audience] = (token, time.time() + 50 * 60)
    return token


def series_archive(series_id: str) -> bytes:
    base = os.environ.get("ORTHANC_URL", "http://127.0.0.1:8042").rstrip("/")
    if not series_id.replace("-", "").isalnum():
        raise ValueError("bad series id")
    user, pw = os.environ.get("ORTHANC_USER", "radai"), os.environ.get("ORTHANC_PASSWORD", "")
    headers = {"Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()}
    if os.environ.get("ORTHANC_AUTH") == "google":
        u = urllib.parse.urlsplit(base)
        headers["X-Serverless-Authorization"] = f"Bearer {_id_token(f'{u.scheme}://{u.netloc}')}"
    req = urllib.request.Request(f"{base}/series/{series_id}/archive", headers=headers)
    with urllib.request.urlopen(req, timeout=600) as r:  # noqa: S310 - configured PACS URL
        return r.read()
