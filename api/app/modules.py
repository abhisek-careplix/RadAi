"""Which CarePlix module reads a study: chest X-ray, bone X-ray, head CT or chest CT.

Decided from the DICOM header (modality, body part, descriptions), or chosen by the user when an image file
without a header is uploaded. Each module routes its own tasks through the engine's gates.
"""
from __future__ import annotations

MODULES = {
    "chest_xray": "Chest X-ray",
    "msk_xray": "Bone X-ray",
    "head_ct": "Head CT",
    "chest_ct": "Chest CT",
}
XRAY = {"CR", "DX", "DR", "RG", "PX", "XA"}
HEAD = ("HEAD", "BRAIN", "SKULL", "CRANI", "CEREBR", "STROKE", "NCCT HEAD", "CT HEAD")
CHEST = ("CHEST", "THORAX", "LUNG", "THX", "CXR", "PA ", "AP ", "LDCT", "PULM")
BONE = ("HAND", "WRIST", "FINGER", "ELBOW", "FOREARM", "HUMERUS", "SHOULDER", "CLAVICLE", "HIP", "PELVIS",
        "FEMUR", "KNEE", "TIBIA", "FIBULA", "LEG", "ANKLE", "FOOT", "TOE", "SPINE", "EXTREMITY", "ARM")


def detect(modality: str = "", body_part: str = "", *descriptions: str) -> str:
    text = " ".join([body_part, *descriptions]).upper()
    m = (modality or "").upper()
    if m == "CT":
        if any(k in text for k in HEAD):
            return "head_ct"
        return "chest_ct" if any(k in text for k in CHEST) or not text.strip() else "unknown"
    if m in XRAY or not m or m == "OT":
        if any(k in text for k in BONE) and not any(k in text for k in CHEST):
            return "msk_xray"
        return "chest_xray"
    return "unknown"
