"""Thin Orthanc REST client (PACS). Orthanc also serves DICOMweb and the OHIF viewer."""
from __future__ import annotations

import httpx

from .config import get_settings


class Orthanc:
    def __init__(self) -> None:
        s = get_settings()
        self.base = s.orthanc_url.rstrip("/")
        self.public = s.orthanc_public_url.rstrip("/")
        self.client = httpx.Client(auth=(s.orthanc_user, s.orthanc_password), timeout=60,
                                   event_hooks={"request": [self._cloud_run_auth]} if s.orthanc_auth == "google" else {})

    def _cloud_run_auth(self, request: httpx.Request) -> None:
        # Cloud Run IAM reads X-Serverless-Authorization, leaving Authorization for Orthanc's own basic auth.
        from .gcp import audience, id_token

        request.headers["X-Serverless-Authorization"] = f"Bearer {id_token(audience(self.base))}"

    def ping(self) -> dict:
        r = self.client.get(f"{self.base}/system")
        r.raise_for_status()
        j = r.json()
        return {"version": j.get("Version"), "name": j.get("Name")}

    def store(self, dicom: bytes) -> dict:
        """Store one instance. Returns {'ID','ParentStudy','ParentSeries',...}."""
        r = self.client.post(f"{self.base}/instances", content=dicom,
                             headers={"Content-Type": "application/dicom"})
        r.raise_for_status()
        return r.json()

    def study(self, orthanc_study_id: str) -> dict:
        r = self.client.get(f"{self.base}/studies/{orthanc_study_id}")
        r.raise_for_status()
        return r.json()

    def first_image_instance(self, orthanc_study_id: str) -> tuple[str, str]:
        """(instance id, modality) of the first original image in a study, skipping our AI series."""
        r = self.client.get(f"{self.base}/studies/{orthanc_study_id}/series", params={"expand": "true"})
        r.raise_for_status()
        for series in sorted(r.json(), key=lambda s: int(s["MainDicomTags"].get("SeriesNumber") or 0)):
            tags = series["MainDicomTags"]
            if tags.get("SeriesDescription", "").startswith("RadAI"):
                continue
            if series["Instances"]:
                return series["Instances"][0], tags.get("Modality", "")
        raise LookupError("Study has no image instances")

    def instance_file(self, instance_id: str) -> bytes:
        r = self.client.get(f"{self.base}/instances/{instance_id}/file")
        r.raise_for_status()
        return r.content

    def instance_tags(self, instance_id: str) -> dict:
        r = self.client.get(f"{self.base}/instances/{instance_id}/simplified-tags")
        r.raise_for_status()
        return r.json()

    def ohif_url(self, study_instance_uid: str) -> str:
        return f"{self.public}/ohif/viewer?StudyInstanceUIDs={study_instance_uid}"


_client: Orthanc | None = None


def orthanc() -> Orthanc:
    global _client
    if _client is None:
        _client = Orthanc()
    return _client
