from app.modules import detect


def test_routes_by_dicom_header():
    assert detect("DX", "CHEST") == "chest_xray"
    assert detect("CR", "", "PA chest") == "chest_xray"
    assert detect("DX", "WRIST", "Left wrist 2 views") == "msk_xray"
    assert detect("CT", "HEAD", "CT head without contrast") == "head_ct"
    assert detect("CT", "CHEST", "LDCT lung screening") == "chest_ct"
    assert detect("CT", "ABDOMEN", "CT abdomen") == "unknown"
    assert detect("", "") == "chest_xray"  # headerless image upload defaults to the chest X-ray module
