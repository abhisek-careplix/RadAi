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


# CT of a region no CarePlix module reads (unless the chest is in it too, as in chest-abdomen-pelvis)
OTHER_CT = ("ABDOMEN", "ABD ", "PELVIS", "LIVER", "KIDNEY", "RENAL", "UROGRAM", "COLON", "ENTERO", "SPINE",
            "LUMBAR", "CERVICAL", "KNEE", "ANKLE", "WRIST", "SHOULDER", "HIP", "SINUS", "FACIAL", "ORBIT", "NECK",
            "EXTREMITY", "CARDIAC", "CORONARY")
MODALITY_NAMES = {"NM": "a nuclear medicine study", "PT": "a PET study", "MR": "an MRI study", "US": "an ultrasound",
                  "MG": "a mammogram", "XA": "an angiogram", "RF": "a fluoroscopy study", "SR": "a structured report",
                  "PR": "a presentation state", "SEG": "a segmentation", "DOC": "a document", "KO": "a key-object note",
                  "RTSTRUCT": "a radiotherapy structure set", "RTPLAN": "a radiotherapy plan", "ECG": "an ECG"}
READS = "RadAI reads chest X-rays, bone X-rays, chest CT and head CT"


def unsupported(modality: str = "", body_part: str = "", *descriptions: str) -> str:
    """Why no module reads this study, in a sentence for the person who sent it."""
    m = (modality or "").upper()
    what = MODALITY_NAMES.get(m)
    if what:
        return f"{READS}; this is {what}. It is stored in the PACS but not analysed."
    region = " ".join(p for p in [body_part, *descriptions] if p).strip()
    return f"{READS}; this {m or 'study'}{f' ({region[:60]})' if region else ''} is not one of them. It is stored " \
           "in the PACS but not analysed."


def detect(modality: str = "", body_part: str = "", *descriptions: str) -> str:
    text = " ".join([body_part, *descriptions]).upper()
    m = (modality or "").upper()
    if m == "CT":
        if any(k in text for k in HEAD):
            return "head_ct"
        if any(k in text for k in CHEST) or not text.strip():
            return "chest_ct"
        # an unlabelled or oddly labelled CT is read as chest; a CT of another region is not
        return "unknown" if any(k in f"{text} " for k in OTHER_CT) else "chest_ct"
    if (m in XRAY and m != "XA") or not m or m == "OT":
        if any(k in text for k in BONE) and not any(k in text for k in CHEST):
            return "msk_xray"
        return "chest_xray"
    return "unknown"
