"""A CT series as one calibrated volume: every CT module reads this, never raw DICOM.

    s = load_dir("/path/to/dicoms")           # or load_zip(bytes) for an Orthanc series archive
    s.hu        float32 [z, y, x] Hounsfield units, z ordered feet -> head (increasing patient z)
    s.spacing   (z, y, x) millimetres
    s.files     DICOM paths in the same z order (for models that want files, e.g. Sybil)
    s.to_sitk() SimpleITK image (origin, spacing, direction set) for MONAI / nnU-Net style models
"""
from __future__ import annotations

import io
import os
import tempfile
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np


@dataclass
class Series:
    hu: np.ndarray
    spacing: tuple[float, float, float]
    origin: tuple[float, float, float]
    direction: tuple[float, ...]
    files: list[str]
    meta: dict = field(default_factory=dict)

    def to_sitk(self):
        import SimpleITK as sitk

        img = sitk.GetImageFromArray(self.hu)
        img.SetSpacing((self.spacing[2], self.spacing[1], self.spacing[0]))
        img.SetOrigin(self.origin)
        img.SetDirection(self.direction)
        return img


def _read(path: str):
    import pydicom

    try:
        return pydicom.dcmread(path, stop_before_pixels=True)
    except Exception:  # noqa: BLE001 - not DICOM
        return None


def load_dir(root: str | os.PathLike, series_uid: str | None = None) -> Series:
    """Pick the axial series with the most slices (or `series_uid`) and stack it in patient-z order."""
    import pydicom

    groups: dict[str, list[tuple[str, object]]] = defaultdict(list)
    for p in Path(root).rglob("*"):
        if p.is_file():
            ds = _read(str(p))
            if ds is not None and hasattr(ds, "ImagePositionPatient") and getattr(ds, "Rows", None):
                groups[str(getattr(ds, "SeriesInstanceUID", ""))].append((str(p), ds))
    if not groups:
        raise ValueError("No CT image slices found")
    uid = series_uid if series_uid in groups else max(groups, key=lambda k: len(groups[k]))
    items = groups[uid]
    iop = np.array(items[0][1].ImageOrientationPatient, float)
    normal = np.cross(iop[:3], iop[3:])
    items.sort(key=lambda t: float(np.dot(normal, np.array(t[1].ImagePositionPatient, float))))
    z = np.array([np.dot(normal, np.array(ds.ImagePositionPatient, float)) for _, ds in items])
    dz = float(np.median(np.diff(z))) if len(z) > 1 else float(getattr(items[0][1], "SliceThickness", 1) or 1)
    slices = []
    for path, _ in items:
        ds = pydicom.dcmread(path)
        a = ds.pixel_array.astype(np.float32)
        slices.append(a * float(getattr(ds, "RescaleSlope", 1) or 1) + float(getattr(ds, "RescaleIntercept", 0) or 0))
    first = items[0][1]
    py, px = (float(v) for v in first.PixelSpacing)
    direction = tuple(np.concatenate([iop[:3], iop[3:], normal]).reshape(3, 3).T.flatten().tolist())
    meta = {k: str(getattr(first, k, "")) for k in ("Modality", "BodyPartExamined", "SeriesDescription",
                                                     "StudyDescription", "SliceThickness", "ConvolutionKernel",
                                                     "Manufacturer", "SeriesInstanceUID", "StudyInstanceUID")}
    meta["n_slices"] = len(items)
    return Series(np.stack(slices), (abs(dz), py, px), tuple(float(v) for v in first.ImagePositionPatient),
                  direction, [p for p, _ in items], meta)


def load_zip(data: bytes, workdir: str | None = None) -> Series:
    """An Orthanc /series/{id}/archive (or any zip of DICOM files)."""
    d = workdir or tempfile.mkdtemp(prefix="ct-")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        z.extractall(d)
    return load_dir(d)
