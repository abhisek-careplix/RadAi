"""Uploads: DICOM with or without the Part 10 preamble, compressed DICOM, multi-frame, and common image formats."""
import io

import numpy as np
import pydicom
import pytest
from PIL import Image
from pydicom.data import get_testdata_file

from app import imaging


def _no_preamble(path: str) -> bytes:
    """The same dataset written without the 128-byte preamble and file meta, as some PACS exports do."""
    ds = pydicom.dcmread(path)
    ds.preamble = None
    ds.file_meta = pydicom.dataset.FileMetaDataset()
    buf = io.BytesIO()
    pydicom.dcmwrite(buf, ds, implicit_vr=True, little_endian=True, enforce_file_format=False)
    return buf.getvalue()


def test_part10_dicom_decodes():
    data = open(get_testdata_file("CT_small.dcm"), "rb").read()
    assert imaging.is_dicom(data) and imaging.decode(data).size == (128, 128)


def test_dicom_without_preamble_is_recognised_and_normalised():
    raw = _no_preamble(get_testdata_file("CT_small.dcm"))
    assert raw[128:132] != b"DICM" and imaging.is_dicom(raw)
    assert imaging.decode(raw).size == (128, 128)
    fixed = imaging.to_part10(raw)
    assert fixed[128:132] == b"DICM"
    assert pydicom.dcmread(io.BytesIO(fixed)).SOPInstanceUID == pydicom.dcmread(get_testdata_file("CT_small.dcm")).SOPInstanceUID


@pytest.mark.parametrize("name", ["JPEG2000.dcm", "JPGExtended.dcm", "JPEG-LL.dcm", "MR_small_jpeg_ls_lossless.dcm", "SC_rgb_jpeg.dcm"])
def test_compressed_dicom_decodes(name):
    data = open(get_testdata_file(name), "rb").read()
    assert imaging._decode_dicom(data).mode == "RGB"  # some test images are smaller than MIN_SIDE


def test_dicom_without_pixels_gives_a_clear_error():
    data = open(get_testdata_file("rtplan.dcm"), "rb").read()
    with pytest.raises(imaging.DecodeError, match="holds no image"):
        imaging.decode(data)


@pytest.mark.parametrize("fmt", ["TIFF", "BMP", "WEBP", "PNG", "JPEG"])
def test_common_image_formats(fmt):
    a = (np.random.default_rng(0).random((300, 260)) * 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(a, "L").save(buf, format=fmt)
    assert imaging.decode(buf.getvalue()).size == (260, 300)


def test_16_bit_tiff():
    a = (np.random.default_rng(1).random((300, 300)) * 4095).astype(np.uint16)
    buf = io.BytesIO()
    Image.fromarray(a).save(buf, format="TIFF")
    assert imaging.decode(buf.getvalue()).mode == "RGB"


def test_not_an_image():
    with pytest.raises(imaging.DecodeError, match="Not an image"):
        imaging.decode(b"hello, this is a text file" * 20)
