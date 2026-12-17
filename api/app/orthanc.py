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

    def store_zip(self, data: bytes) -> list[dict]:
        """Store every DICOM instance in a zip with one request (Orthanc >= 1.8.2 unpacks it server side)."""
        r = self.client.post(f"{self.base}/instances", content=data, headers={"Content-Type": "application/zip"},
                             timeout=600)
        r.raise_for_status()
        out = r.json()
        return out if isinstance(out, list) else [out]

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
            if is_ai_series(tags):
                continue
            if series["Instances"]:
                return series["Instances"][0], tags.get("Modality", "")
        raise LookupError("Study has no image instances")

    def series(self, orthanc_study_id: str) -> list[dict]:
        """Original series of a study (our AI series excluded), largest first."""
        r = self.client.get(f"{self.base}/studies/{orthanc_study_id}/series", params={"expand": "true"})
        r.raise_for_status()
        out = [s for s in r.json() if not is_ai_series(s["MainDicomTags"])]
        return sorted(out, key=lambda s: len(s["Instances"]), reverse=True)

    def ai_series(self, orthanc_study_id: str) -> list[str]:
        """Ids of the series RadAI itself stored in a study (evidence maps), earlier names included."""
        r = self.client.get(f"{self.base}/studies/{orthanc_study_id}/series", params={"expand": "true"})
        r.raise_for_status()
        return [s["ID"] for s in r.json() if is_ai_series(s["MainDicomTags"])]

    def series_instances(self, series_id: str) -> list[dict]:
        """Every instance of a series with its main tags (Orthanc keeps position and orientation there)."""
        r = self.client.get(f"{self.base}/series/{series_id}/instances")
        r.raise_for_status()
        return r.json()

    def series_archive(self, series_id: str) -> bytes:
        """Zip of every DICOM file in a series (what the CT service reads)."""
        r = self.client.get(f"{self.base}/series/{series_id}/archive", timeout=600)
        r.raise_for_status()
        return r.content

    def instance_file(self, instance_id: str) -> bytes:
        r = self.client.get(f"{self.base}/instances/{instance_id}/file")
        r.raise_for_status()
        return r.content

    def instance_tags(self, instance_id: str) -> dict:
        r = self.client.get(f"{self.base}/instances/{instance_id}/simplified-tags")
        r.raise_for_status()
        return r.json()

    def patient_studies(self, orthanc_patient_id: str) -> list[str]:
        """Orthanc ids of every study of one patient (Orthanc groups studies by PatientID)."""
        r = self.client.get(f"{self.base}/patients/{orthanc_patient_id}")
        r.raise_for_status()
        return r.json().get("Studies", [])

    def ohif_url(self, study_instance_uid: str) -> str:
        return f"{self.public}/ohif/viewer?StudyInstanceUIDs={study_instance_uid}"


# Series RadAI writes into a study (the evidence map). "RadAI" is the name earlier versions used.
AI_SERIES_PREFIXES = ("RadAI", "CarePlix AI")
EVIDENCE_SERIES = "CarePlix AI evidence map (decision support)"


def is_ai_series(main_tags: dict) -> bool:
    return str(main_tags.get("SeriesDescription", "")).startswith(AI_SERIES_PREFIXES)


_client: Orthanc | None = None


def orthanc() -> Orthanc:
    global _client
    if _client is None:
        _client = Orthanc()
    return _client
