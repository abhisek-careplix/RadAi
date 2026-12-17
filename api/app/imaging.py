"""Image decoding and DICOM creation.

- `decode`: PNG / JPEG / single-frame grayscale DICOM -> PIL RGB, windowed for display and inference.
- `to_dicom`: wrap a PNG/JPEG upload as a DICOM Secondary Capture so it lives in the PACS (Orthanc)
  and opens in OHIF like any other study.
- `secondary_capture`: an AI overlay (e.g. heatmap) as a new series inside an existing study.
"""
from __future__ import annotations

import base64
import io
from datetime import datetime

import numpy as np
from PIL import Image, ImageOps

Image.MAX_IMAGE_PIXELS = 64_000_000
SC_SOP_CLASS = "1.2.840.10008.5.1.4.1.1.7"  # Secondary Capture Image Storage
MIN_SIDE = 128


class DecodeError(ValueError):
    pass


IMAGE_FORMATS = ("PNG", "JPEG", "TIFF", "BMP", "WEBP")


def is_dicom(data: bytes) -> bool:
    """DICOM with or without the 128-byte Part 10 preamble (many PACS and CD exports leave it out)."""
    if len(data) > 132 and data[128:132] == b"DICM":
        return True
    if len(data) < 64:
        return False
    try:
        import pydicom

        ds = pydicom.dcmread(io.BytesIO(data), force=True, stop_before_pixels=True)
        return any(k in ds for k in ("SOPClassUID", "Rows", "Modality"))
    except Exception:  # noqa: BLE001 - not DICOM
        return False


def to_part10(data: bytes) -> bytes:
    """The same DICOM as a standard Part 10 file (preamble + file meta), which the PACS requires."""
    if len(data) > 132 and data[128:132] == b"DICM":
        return data
    import pydicom
    from pydicom.uid import ExplicitVRLittleEndian, ImplicitVRLittleEndian

    ds = pydicom.dcmread(io.BytesIO(data), force=True)
    meta = ds.file_meta if hasattr(ds, "file_meta") else pydicom.dataset.FileMetaDataset()
    if "TransferSyntaxUID" not in meta:
        implicit = ds.original_encoding[0] if getattr(ds, "original_encoding", None) else True
        meta.TransferSyntaxUID = ImplicitVRLittleEndian if implicit else ExplicitVRLittleEndian
    meta.MediaStorageSOPClassUID = ds.get("SOPClassUID", SC_SOP_CLASS)
    if "SOPInstanceUID" not in ds:
        ds.SOPInstanceUID = pydicom.uid.generate_uid()
    meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
    ds.file_meta = meta
    ds.preamble = b"\0" * 128
    out = io.BytesIO()
    ds.save_as(out, enforce_file_format=True)
    return out.getvalue()


def decode(data: bytes) -> Image.Image:
    """Decode bytes to an RGB image. DICOM metadata never leaves this function."""
    if not data:
        raise DecodeError("Empty file")
    try:
        if is_dicom(data):
            im = _decode_dicom(data)
        else:
            with Image.open(io.BytesIO(data)) as raw:
                if raw.format not in IMAGE_FORMATS:
                    raise DecodeError("Supported files: DICOM, PNG, JPEG, TIFF, BMP or WebP")
                im = ImageOps.exif_transpose(raw)
                if im.mode in ("I;16", "I;16B", "I"):
                    a = np.asarray(im, dtype=np.float32)
                    im = Image.fromarray(_window(a), "L")
                im = im.convert("RGB")
    except DecodeError:
        raise
    except Exception as e:  # noqa: BLE001 - never echo file contents back
        from PIL import UnidentifiedImageError

        if isinstance(e, UnidentifiedImageError):
            raise DecodeError("Not an image: upload DICOM, PNG, JPEG, TIFF, BMP or WebP") from e
        raise DecodeError("Could not decode the image") from e
    if min(im.size) < MIN_SIDE:
        raise DecodeError("Image is too small to analyze")
    return im


def _window(a: np.ndarray) -> np.ndarray:
    lo, hi = np.percentile(a, [0.5, 99.5])
    return (np.clip((a - lo) / max(hi - lo, 1e-6), 0, 1) * 255).astype(np.uint8)


def _decode_dicom(data: bytes) -> Image.Image:
    import pydicom
    from pydicom.pixels import apply_modality_lut, apply_voi_lut

    ds = pydicom.dcmread(io.BytesIO(data), force=True)
    if not any(k in ds for k in ("PixelData", "FloatPixelData", "DoubleFloatPixelData")):
        raise DecodeError("This DICOM file holds no image (for example a report or a plan)")
    if "TransferSyntaxUID" not in ds.file_meta:  # a file without its meta header: say how it is encoded
        from pydicom.uid import ExplicitVRLittleEndian, ImplicitVRLittleEndian

        implicit = ds.original_encoding[0] if getattr(ds, "original_encoding", None) else True
        ds.file_meta.TransferSyntaxUID = ImplicitVRLittleEndian if implicit else ExplicitVRLittleEndian
    try:
        px = ds.pixel_array
    except Exception as e:  # noqa: BLE001
        raise DecodeError(f"This DICOM's compression ({ds.file_meta.TransferSyntaxUID.name}) could not be "
                          "decoded") from e
    if int(getattr(ds, "NumberOfFrames", 1) or 1) > 1:
        px = px[0]  # multi-frame (e.g. a cine or tomosynthesis export): the first frame
    if int(getattr(ds, "SamplesPerPixel", 1)) == 3:
        return Image.fromarray(px.astype(np.uint8), "RGB")
    a = apply_voi_lut(apply_modality_lut(px, ds), ds).astype(np.float32)
    a8 = _window(a)
    if str(getattr(ds, "PhotometricInterpretation", "")).upper() == "MONOCHROME1":
        a8 = 255 - a8
    return Image.fromarray(a8, "L").convert("RGB")


# Hounsfield windows (centre, width) a reader switches between on CT
CT_WINDOWS = {"lung": (-600, 1500), "soft": (40, 400), "bone": (400, 1800), "brain": (40, 80), "subdural": (75, 215)}


def decode_ct(data: bytes, window: str) -> Image.Image:
    """One CT slice in a named Hounsfield window (lung, soft tissue, bone, brain or subdural)."""
    import pydicom
    from pydicom.pixels import apply_modality_lut

    centre, width = CT_WINDOWS[window]
    try:
        ds = pydicom.dcmread(io.BytesIO(data), force=True)
        hu = apply_modality_lut(ds.pixel_array, ds).astype(np.float32)
    except Exception as e:  # noqa: BLE001
        raise DecodeError("Could not decode this CT slice") from e
    if hu.ndim > 2:
        hu = hu[0]
    a = np.clip((hu - (centre - width / 2)) / width, 0, 1) * 255
    return Image.fromarray(a.astype(np.uint8), "L")


def png_bytes(im: Image.Image) -> bytes:
    out = io.BytesIO()
    im.save(out, format="PNG")
    return out.getvalue()


def data_uri(im: Image.Image, max_side: int = 1024, fmt: str = "PNG") -> str:
    im = im.copy()
    im.thumbnail((max_side, max_side))
    out = io.BytesIO()
    im.save(out, format=fmt, quality=92)
    mime = "image/png" if fmt == "PNG" else "image/jpeg"
    return f"data:{mime};base64," + base64.b64encode(out.getvalue()).decode()


def _base_dataset(series_desc: str, study_uid: str | None, label: str):
    from pydicom.dataset import FileMetaDataset
    from pydicom.uid import ExplicitVRLittleEndian, generate_uid
    from pydicom.dataset import FileDataset

    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = SC_SOP_CLASS
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = FileDataset(None, {}, file_meta=meta, preamble=b"\0" * 128)
    now = datetime.now()
    ds.SOPClassUID = SC_SOP_CLASS
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.StudyInstanceUID = study_uid or generate_uid()
    ds.SeriesInstanceUID = generate_uid()
    ds.StudyDate = ds.SeriesDate = ds.ContentDate = now.strftime("%Y%m%d")
    ds.StudyTime = ds.SeriesTime = ds.ContentTime = now.strftime("%H%M%S")
    # Research uploads carry no identity: anonymous placeholders only.
    ds.PatientName = "ANONYMOUS^RESEARCH"
    ds.PatientID = "RADAI-" + ds.StudyInstanceUID[-8:]
    ds.StudyDescription = label[:64]
    ds.SeriesDescription = series_desc[:64]
    ds.Modality = "OT"
    ds.ConversionType = "WSD"
    ds.BodyPartExamined = "CHEST"
    ds.InstanceNumber = 1
    return ds


def _attach_pixels(ds, im: Image.Image, color: bool) -> None:
    if color:
        a = np.asarray(im.convert("RGB"), dtype=np.uint8)
        ds.SamplesPerPixel = 3
        ds.PhotometricInterpretation = "RGB"
        ds.PlanarConfiguration = 0
    else:
        a = np.asarray(im.convert("L"), dtype=np.uint8)
        ds.SamplesPerPixel = 1
        ds.PhotometricInterpretation = "MONOCHROME2"
    ds.Rows, ds.Columns = a.shape[:2]
    ds.BitsAllocated = ds.BitsStored = 8
    ds.HighBit = 7
    ds.PixelRepresentation = 0
    ds.PixelData = a.tobytes()


def _serialize(ds) -> bytes:
    out = io.BytesIO()
    ds.save_as(out, enforce_file_format=True)
    return out.getvalue()


def to_dicom(im: Image.Image, label: str = "Chest X-ray (imported)", body_part: str = "CHEST") -> bytes:
    ds = _base_dataset("Imported image", None, label)
    if body_part:
        ds.BodyPartExamined = body_part
    elif "BodyPartExamined" in ds:
        del ds.BodyPartExamined
    ds.SeriesNumber = 1
    _attach_pixels(ds, im, color=False)
    return _serialize(ds)


def secondary_capture(im: Image.Image, study_uid: str, patient_id: str, patient_name: str,
                      series_desc: str, series_number: int = 900) -> bytes:
    """A derived RGB image (AI overlay) stored as a new series in an existing study."""
    ds = _base_dataset(series_desc, study_uid, series_desc)
    ds.PatientID = patient_id
    ds.PatientName = patient_name
    ds.SeriesNumber = series_number
    ds.ImageComments = "CarePlix AI evidence map: where the AI found its evidence. Decision support only, not a diagnosis."
    _attach_pixels(ds, im, color=True)
    return _serialize(ds)
