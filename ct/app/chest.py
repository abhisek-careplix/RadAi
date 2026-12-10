"""Chest CT (qCT Lung + qCT CAC class): lung nodules, lung-cancer risk, coronary artery calcium, emphysema.

Research prototype, not a medical device. Each model loads lazily once per process. A model that fails is reported
as "failed" in `models` and contributes nothing else - no score is ever invented.

Models
------
* Nodules - MONAI model-zoo bundle `lung_nodule_ct_detection` (3D RetinaNet, ResNet-50 FPN; Apache-2.0), trained on
  LUNA16 (LIDC-IDRI) fold 0. Preprocessing and postprocessing come from the bundle's own configs/inference.json in its
  raw-image mode: RAS orientation, resample to 0.703125 x 0.703125 x 1.25 mm, HU [-1024, 300] -> [0, 1], sliding
  window 512x512x192 (overlap 0.25), score >= 0.02, NMS 0.22, boxes mapped back to patient (LPS) coordinates.
  One addition for CPU: after the bundle's resampling the network sees only the lung bounding box + 20 mm, cut at
  multiples of its stride (CHEST_NODULE_CROP=off restores the bundle's full-volume sliding window; ct/eval/
  eval_luna16.py cropcheck measures the difference). Our in-memory path reproduces the bundle's own ITKReader path
  on LUNA16 exactly (same boxes and scores).
  The detector was trained on boxes whose side equals the LUNA16 nodule diameter, so the estimated diameter is the
  mean box side. The size category uses Lung-RADS size bands (<6, 6-<8, 8-<15, >=15 mm) and is only a size band,
  not a Lung-RADS assessment (no attenuation, growth or morphology is assessed).
* Lung-cancer risk - Sybil (MIT; Mikhael et al., J Clin Oncol 2023), the authors' 5-model ensemble + calibrator,
  1-6 year risk from a single chest CT. Validated on low-dose screening CT (NLST, MGH, CGMH); outputs on diagnostic or
  contrast-enhanced CT are outside the validated setting. Sybil reads the series' DICOM files itself (without DICOM
  files it gets 8-bit PNGs windowed exactly as its DICOM loader does; that fallback is not benchmarked).
* Coronary artery calcium - AI-CAC (MIT; Hagopian et al., NEJM AI 2025, VA): 2D SwinUNETR segmentation of CAC on
  non-gated, non-contrast chest CT, then the repo's Agatston-equivalent scoring (per connected lesion: area x
  max-HU weight, normalised to 3 mm slices). AI-CAC was developed on 2.5-5 mm slices, so a thinner series is averaged
  in HU into contiguous ~3 mm slabs first (k = round(3 / spacing) slices); a series thicker than 5 mm is not scored.
  For CPU time only the heart's slices are scored: TotalSegmentator's heart range (same run as the lobes) -10/+15 mm,
  else the lung mask's range. The slab grid is the whole series', so each scored slab sees exactly the input it
  would in a whole-series run; only calcium outside that range is lost (CHEST_CAC_RANGE=all scores every slab).
* Emphysema - % low-attenuation area below -950 HU (LAA-950) inside a lung mask. The lung mask comes from
  TotalSegmentator `total --fast` (Apache-2.0; 5 lung lobes, 3 mm model, CPU) when it is installed, else from a
  classical threshold + connected-component mask (which keeps the large airways, so it overstates LAA a little).
  The lobes also give each nodule its location. LAA-950 depends on kernel, dose and slice thickness.

Environment
-----------
CHEST_NODULE_BUNDLE     MONAI bundle dir (default /models/lung_nodule_ct_detection)
CHEST_NODULE_THRESHOLD  per-nodule flag threshold (default NODULE_THRESHOLD, see Operating point)
CHEST_NODULE_CROP       on (default) | off - lung bounding-box crop before the detector
SYBIL_CACHE             dir with Sybil checkpoints + calibrator (default ~/.sybil; downloaded there if missing)
SYBIL_MODEL             sybil_ensemble (default) or a single member, e.g. sybil_base
AICAC_WEIGHTS           AI-CAC weights (default /models/ai_cac/ai_cac_v1.0.0_model_only.pt; the release .pth loads too)
TOTALSEG_HOME_DIR       TotalSegmentator weights dir (its own variable)
CHEST_LUNG_MASK         auto (default: TotalSegmentator if importable, else threshold) | totalseg | threshold
CHEST_TASKS             comma list of nodules,risk,cac,emphysema (default all)
CHEST_CAC_RANGE         heart (default) | all - slices AI-CAC scores
CHEST_TORCH_THREADS     torch intra-op threads (default: torch's own)

Operating point
---------------
NODULE_THRESHOLD (0.5738) is the detector score that gives 1 false positive per scan on LUNA16 subset0 (held out
from the bundle's training; ct/eval/eval_luna16.py): nodule sensitivity 0.929 there, CPM 0.920. Detections down to
NODULE_REPORT_FLOOR (0.0612, ~4 FP/scan, sensitivity 0.973) are listed unflagged (at most NODULE_MAX_LISTED) so a
reader can review them. "Lung nodule present" uses the same threshold on the top score: on LUNA16 it flags nearly
every scan (subset0 scan-level AUROC 0.85, specificity 0.27), partly because LUNA16 "nodule-free" scans still hold
sub-3 mm or minority-read nodules.

A candidate with no lung within its radius plus LUNG_MARGIN_MM of its centre (a skin lesion, a nipple, chest wall
or bowel) is not a lung nodule: it is left out of the list, the flag and the top score, and the model detail says
how many were left out. Juxtapleural nodules keep their centre inside that margin. LUNA16 nodules all lie in the
lungs, so the filter can only remove false positives there (the CPM above was measured before it was added).
"""
from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

from .series import Series

log = logging.getLogger("radai.ct.chest")

NODULE_MODEL = "monai/lung_nodule_ct_detection"
SYBIL_MODEL_ID = "sybil"
CAC_MODEL = "ai-cac"
LUNG_MASK_MODEL = "lung-mask"
EMPHYSEMA_MODEL = "emphysema-laa950"

SYBIL_COMMIT = "d9fc81b93c1c6239a570c1c570c1f2a2e6266a4a"  # reginabarzilaygroup/Sybil main (checkpoints v1.5.0)
AICAC_RELEASE = "v1.0.0"

# from ct/eval/benchmarks/luna16.json (subset0, 89 scans / 112 nodules): 1 FP/scan at sensitivity 0.929
NODULE_THRESHOLD = float(os.environ.get("CHEST_NODULE_THRESHOLD", "0.5738"))
NODULE_REPORT_FLOOR = 0.0612  # ~4 FP/scan on subset0 (sensitivity 0.973): listed unflagged for review
NODULE_MAX_LISTED = 10
LUNG_MARGIN_MM = 5.0  # lung must lie within (nodule radius + this) of a candidate's centre
CROP_MARGIN_MM = 20.0
SIZE_BANDS = [(6.0, "<6 mm"), (8.0, "6-<8 mm"), (15.0, "8-<15 mm"), (float("inf"), ">=15 mm")]
CAC_BANDS = [(1, "0 (no CAC)"), (100, "1-99 (mild)"), (400, "100-399 (moderate)"), (float("inf"), ">=400 (severe)")]
LAA_HU = -950.0
HEART_LABEL = 51  # TotalSegmentator `total` "heart"
CAC_MARGIN_MM = (10.0, 15.0)  # below / above the heart's slice range (coronary ostia sit at the aortic root)
LOBES = {10: "left upper lobe", 11: "left lower lobe", 12: "right upper lobe", 13: "right middle lobe",
         14: "right lower lobe"}

_lock = threading.Lock()
_cache: dict[str, object] = {}


def _cached(key: str, build):
    with _lock:
        if key not in _cache:
            _cache[key] = build()
        return _cache[key]


def _threads() -> None:
    n = os.environ.get("CHEST_TORCH_THREADS")
    if n:
        import torch

        torch.set_num_threads(int(n))


# ---------------------------------------------------------------- geometry
def affine_lps(series: Series) -> np.ndarray:
    """4x4 matrix: voxel index (x, y, z) -> patient LPS millimetres (DICOM / ITK convention)."""
    a = np.eye(4)
    a[:3, :3] = np.array(series.direction, float).reshape(3, 3) * np.array(series.spacing[::-1], float)[None, :]
    a[:3, 3] = series.origin
    return a


def world_to_zyx(series: Series, p_lps) -> np.ndarray:
    a = affine_lps(series)
    return np.linalg.solve(a[:3, :3], np.asarray(p_lps, float) - a[:3, 3])[::-1]


def _nifti(series: Series, data: np.ndarray | None = None):
    import nibabel as nib

    arr = series.hu if data is None else data
    return nib.Nifti1Image(np.ascontiguousarray(arr.transpose(2, 1, 0)), np.diag([-1, -1, 1, 1]) @ affine_lps(series))


def _band(value: float, bands) -> str:
    return next(label for upper, label in bands if value < upper)


# ---------------------------------------------------------------- nodules (MONAI RetinaNet bundle)
class _NoduleDetector:
    def __init__(self) -> None:
        import torch
        from monai.bundle import ConfigParser
        from monai.transforms import Compose

        root = Path(os.environ.get("CHEST_NODULE_BUNDLE", "/models/lung_nodule_ct_detection"))
        p = ConfigParser()
        p.read_config(str(root / "configs" / "inference.json"))
        p.read_meta(str(root / "configs" / "metadata.json"))
        p["bundle_root"] = str(root)
        p["device"] = "$torch.device('cpu')"
        p["whether_raw_luna16"] = True  # raw (not pre-resampled) images: the bundle's Spacingd step is enabled
        self.detector = p.get_parsed_content("detector")
        p.get_parsed_content("detector_ops")  # box selector + sliding-window settings, as the bundle sets them
        state = torch.load(root / "models" / "model.pt", map_location="cpu", weights_only=True)
        self.detector.network.load_state_dict(state.get("model", state))
        self.detector.eval()
        pre = p.get_parsed_content("preprocessing").transforms
        # we build the channel-first MetaTensor ourselves, so drop the file loaders and EnsureChannelFirstd
        self.pre = Compose([t for t in pre if type(t).__name__ not in ("LoadImaged", "EnsureChannelFirstd")])
        post = p.get_parsed_content("postprocessing").transforms
        for t in post:  # keep scores aligned with boxes if any box is clipped away
            if type(t).__name__ == "ClipBoxToImaged":
                t.label_keys = ["label", "label_scores"]
        self.post = Compose([t for t in post if type(t).__name__ != "DeleteItemsd"])
        self.patch = list(p["infer_patch_size"])
        self.window_numel = int(np.prod(self.patch))
        self.force_sw = bool(p["force_sliding_window"])
        self.size_divisible = list(p["size_divisible"])
        self.version = f"lung_nodule_ct_detection {p['_meta_']['version']} (MONAI bundle, fold 0)"


def lung_roi(series: Series, mask: np.ndarray | None = None, margin_mm: float = CROP_MARGIN_MM):
    """(z, y, x) slices of the lung bounding box plus a margin, or None when there is no plausible lung mask
    (1-12 litres), in which case the whole volume is used."""
    try:
        body = _body_mask(series.hu)
        mask = lung_mask_threshold(series, body) if mask is None else mask
    except Exception:  # noqa: BLE001
        return None
    ml = float((mask > 0).sum()) * float(np.prod(series.spacing)) / 1000.0
    if not 1000.0 <= ml <= 12000.0 or not body.any():
        return None

    def extent(m, ax):
        hit = np.where(m.any(axis=tuple(a for a in range(3) if a != ax)))[0]
        return int(hit.min()), int(hit.max()) + 1

    out = []
    for ax, sp in enumerate(series.spacing):
        lo, hi = extent(mask > 0, ax)
        if ax > 0:  # in-plane: if the mask spans < 60% of the body (a lung missed), use the body's extent instead
            blo, bhi = extent(body, ax)
            if hi - lo < 0.6 * (bhi - blo):
                lo, hi = blo, bhi
        m = int(np.ceil(margin_mm / sp))
        out.append(slice(max(lo - m, 0), min(hi + m, mask.shape[ax])))
    return tuple(out)


def detect_nodules(series: Series, roi_mask: np.ndarray | None = None) -> list[dict]:
    """All detections (score >= 0.02) as dicts with LPS centre, box size (mm) and score. Used by eval_luna16.py.

    The bundle's preprocessing runs on the whole volume; the network then sees only the lung bounding box + 20 mm
    (from `roi_mask`, else the threshold lung mask), cut from the resampled image at multiples of the network's
    stride (size_divisible) so the anchor grid is unchanged. On CPU the bundle's 512x512x192 sliding window over a
    whole scan costs 4-8 windows (several minutes each), mostly on air, neck and abdomen. CHEST_NODULE_CROP=off runs
    the full volume exactly as the bundle does."""
    import torch
    from monai.data import MetaTensor
    from monai.transforms import SpatialCrop

    det: _NoduleDetector = _cached("nodules", _NoduleDetector)
    ras = np.diag([-1.0, -1.0, 1.0, 1.0]) @ affine_lps(series)  # as ITKReader(affine_lps_to_ras=True) builds it
    img = MetaTensor(torch.from_numpy(np.ascontiguousarray(series.hu.transpose(2, 1, 0), dtype=np.float32))[None],
                     affine=torch.as_tensor(ras, dtype=torch.float64))
    x = det.pre({"image": img})["image"]
    roi = lung_roi(series, roi_mask) if os.environ.get("CHEST_NODULE_CROP", "on").lower() != "off" else None
    if roi is not None:
        # ROI corners (x, y, z original indices) -> world RAS -> resampled indices, snapped outward to the stride grid
        cz, cy, cx = ([r.start, r.stop - 1] for r in roi)
        corners = np.array([[i, j, k, 1.0] for i in cx for j in cy for k in cz]).T
        idx = np.linalg.inv(np.asarray(x.affine, float)) @ (ras @ corners)
        div = np.array(det.size_divisible)
        lo = np.maximum(np.floor(idx[:3].min(1) / div) * div, 0).astype(int)
        hi = np.minimum(np.ceil((idx[:3].max(1) + 1) / div) * div, x.shape[1:]).astype(int)
        x = SpatialCrop(roi_start=lo.tolist(), roi_end=hi.tolist())(x)
    use_sw = det.force_sw or x[0].numel() >= det.window_numel  # the bundle's RetinaNetInferer rule
    # a cropped volume narrower than the 512x512 window would be zero-padded up to it by the sliding window (up to
    # ~2x wasted compute); shrink the window in-plane to the crop instead (z window and overlap stay the bundle's)
    det.detector.inferer.roi_size = tuple(min(w, n) for w, n in zip(det.patch, x.shape[1:])) if roi is not None \
        else tuple(det.patch)
    with torch.no_grad():
        out = det.detector([x], use_inferer=use_sw)[0]
    out = det.post({**out, "image": x})  # -> world (LPS) cccwhd boxes
    boxes = np.asarray(out["box"], float).reshape(-1, 6)
    scores = np.asarray(out["label_scores"], float).reshape(-1)
    order = np.argsort(-scores)
    return [{"centre_lps": boxes[i, :3].tolist(), "size_mm": boxes[i, 3:].tolist(), "score": float(scores[i])}
            for i in order]


def in_lung(series: Series, centre_lps, diameter_mm: float, lung: np.ndarray | None) -> bool:
    """Whether any lung voxel lies within the candidate's radius plus LUNG_MARGIN_MM of its centre (True when
    there is no usable lung mask, so nothing is dropped on a failed segmentation)."""
    if lung is None or not lung.any():
        return True
    shape = np.array(lung.shape)
    z, y, x = np.clip(np.round(world_to_zyx(series, centre_lps)).astype(int), 0, shape - 1)
    r = np.maximum(1, np.ceil((diameter_mm / 2.0 + LUNG_MARGIN_MM) / np.array(series.spacing)).astype(int))
    return bool(lung[max(z - r[0], 0):z + r[0] + 1, max(y - r[1], 0):y + r[1] + 1, max(x - r[2], 0):x + r[2] + 1].any())


def _nodule_findings(series: Series, dets: list[dict], lobes: np.ndarray | None, mask_mid_x: float | None,
                     lung: np.ndarray | None = None):
    lung = lobes if lobes is not None else lung
    dets = [d for d in dets if in_lung(series, d["centre_lps"], float(np.mean(d["size_mm"])), lung)]
    findings, evidence = [], []
    thr = NODULE_THRESHOLD
    top = dets[0]["score"] if dets else 0.0
    findings.append({"name": "Lung nodule present", "score": round(top, 4), "threshold": thr, "flag": bool(top >= thr),
                     "model": NODULE_MODEL,
                     "detail": f"Highest nodule-detector score; {sum(d['score'] >= thr for d in dets)} candidate(s) "
                               f"at or above the operating point (~1 false positive per scan on LUNA16 subset0)."})
    shape = np.array(series.hu.shape)
    for k, d in enumerate([d for d in dets if d["score"] >= NODULE_REPORT_FLOOR][:NODULE_MAX_LISTED], 1):
        zyx = world_to_zyx(series, d["centre_lps"])
        idx = np.clip(np.round(zyx).astype(int), 0, shape - 1)
        diam = float(np.mean(d["size_mm"]))
        half_zyx = np.array(d["size_mm"][::-1]) / 2.0  # LPS (x, y, z) extents -> (z, y, x)
        c_mm = zyx * np.array(series.spacing)
        loc = _locate(series, idx, d["centre_lps"], lobes, mask_mid_x)
        f = {"name": f"Lung nodule {k}", "score": round(d["score"], 4), "threshold": thr,
             "flag": bool(d["score"] >= thr), "model": NODULE_MODEL,
             "detail": f"Estimated diameter {diam:.1f} mm; size category {_band(diam, SIZE_BANDS)} "
                       f"(Lung-RADS size band only, not a Lung-RADS assessment)",
             "diameter_mm": round(diam, 1), "size_category": _band(diam, SIZE_BANDS),
             "centre_lps_mm": [round(v, 1) for v in d["centre_lps"]], "slice": int(idx[0]),
             "box_zyx_mm": [round(v, 1) for v in np.concatenate([c_mm - half_zyx, c_mm + half_zyx])]}
        if loc:
            f["location"] = loc
        findings.append(f)
        if f["flag"]:
            label = f"Nodule {k}: {diam:.0f} mm, score {d['score']:.2f}" + (f", {loc}" if loc else "")
            evidence.append({"slice": int(idx[0]), "kind": "nodule", "label": label})
    return findings, evidence


def _locate(series: Series, idx, centre_lps, lobes, mask_mid_x) -> str | None:
    if lobes is not None:
        z, y, x = idx
        r = np.maximum(1, np.round(np.array([5.0, 5.0, 5.0]) / np.array(series.spacing)).astype(int))
        cube = lobes[max(z - r[0], 0):z + r[0] + 1, max(y - r[1], 0):y + r[1] + 1, max(x - r[2], 0):x + r[2] + 1]
        lab = int(lobes[z, y, x])
        if lab not in LOBES:
            vals, counts = np.unique(cube[np.isin(cube, list(LOBES))], return_counts=True)
            lab = int(vals[np.argmax(counts)]) if len(vals) else 0
        if lab in LOBES:
            return LOBES[lab]
    if mask_mid_x is not None:  # LPS: +x is patient left
        return "left lung" if centre_lps[0] > mask_mid_x else "right lung"
    return None


# ---------------------------------------------------------------- lung mask + emphysema
def _lung_mask_method() -> str:
    m = os.environ.get("CHEST_LUNG_MASK", "auto").lower()
    if m != "auto":
        return m
    try:
        import totalsegmentator  # noqa: F401

        return "totalseg"
    except ImportError:
        return "threshold"


def lungs_and_heart_totalseg(series: Series) -> tuple[np.ndarray, tuple[int, int] | None]:
    """Lobe labels (10-14, TotalSegmentator `total` ids, 0 elsewhere) on Series.hu's grid, and the heart's slice
    range [first, last] (same model run, label 51), or None when no heart voxel was found."""
    from totalsegmentator.python_api import totalsegmentator

    n = int(os.environ.get("CHEST_TORCH_THREADS", "4") or 4)
    seg = totalsegmentator(_nifti(series), None, fast=True, ml=True, roi_subset=[
        "lung_upper_lobe_left", "lung_lower_lobe_left", "lung_upper_lobe_right", "lung_middle_lobe_right",
        "lung_lower_lobe_right", "heart"], device="cpu", quiet=True, nr_thr_resamp=n, nr_thr_saving=1)
    lab = np.asarray(seg.dataobj).astype(np.uint8).transpose(2, 1, 0)
    zs = np.where((lab == HEART_LABEL).any(axis=(1, 2)))[0]
    lab[~np.isin(lab, list(LOBES))] = 0
    return lab, ((int(zs.min()), int(zs.max())) if len(zs) else None)


def lung_mask_totalseg(series: Series) -> np.ndarray:
    return lungs_and_heart_totalseg(series)[0]


def _body_mask(hu: np.ndarray) -> np.ndarray:
    """Largest > -500 HU component (opened), holes filled slice by slice: the body including the lungs."""
    from scipy import ndimage as ndi

    body = ndi.binary_opening(hu > -500, iterations=2)
    lab, n = ndi.label(body)
    if n == 0:
        return np.zeros(hu.shape, bool)
    body = lab == (np.argmax(ndi.sum(body, lab, range(1, n + 1))) + 1)
    return np.stack([ndi.binary_fill_holes(s) for s in body])


def lung_mask_threshold(series: Series, body: np.ndarray | None = None) -> np.ndarray:
    """Classical lung mask: air (< -320 HU) inside the body, not connected to outside air, the largest component (+ the
    second when lung-sized), slice-wise closed and hole-filled so vessels count as lung."""
    from scipy import ndimage as ndi

    hu = series.hu
    body = _body_mask(hu) if body is None else body
    air = (hu < -320) & body
    lab, n = ndi.label(air)
    if n == 0:
        return np.zeros(hu.shape, np.uint8)
    sizes = ndi.sum(air, lab, range(1, n + 1))
    vox_ml = float(np.prod(series.spacing)) / 1000.0
    order = np.argsort(-sizes)
    # the largest component, plus the second when it is lung-sized (lungs split by the mediastinum); when the
    # trachea joins both lungs into one component the runner-up is gut gas and is dropped
    keep = [order[0] + 1]
    if n > 1 and sizes[order[1]] >= 0.3 * sizes[order[0]]:
        keep.append(order[1] + 1)
    if sizes[order[0]] * vox_ml < 100.0:
        raise ValueError("no lung-sized air region found")
    mask = np.isin(lab, keep)
    mask = np.stack([ndi.binary_fill_holes(ndi.binary_closing(s, iterations=3)) for s in mask])  # vessels in
    return mask.astype(np.uint8)


def emphysema(series: Series, mask: np.ndarray) -> dict:
    lung = mask > 0
    n = int(lung.sum())
    if n == 0:
        raise ValueError("empty lung mask")
    vox_ml = float(np.prod(series.spacing)) / 1000.0
    out = {"laa950_pct": 100.0 * float((series.hu[lung] < LAA_HU).sum()) / n, "lung_ml": n * vox_ml}
    if set(np.unique(mask)) & set(LOBES):
        for side, labs in (("left", (10, 11)), ("right", (12, 13, 14))):
            m = np.isin(mask, labs)
            if m.any():
                out[f"laa950_pct_{side}"] = 100.0 * float((series.hu[m] < LAA_HU).sum()) / int(m.sum())
    return out


# ---------------------------------------------------------------- Sybil
class _Sybil:
    def __init__(self) -> None:
        from sybil import Sybil

        self.name = os.environ.get("SYBIL_MODEL", "sybil_ensemble")
        self.model = Sybil(self.name, cache=os.environ.get("SYBIL_CACHE", "~/.sybil/"), device="cpu")
        self.version = f"{self.name} @ Sybil {SYBIL_COMMIT[:7]} (checkpoints v1.5.0)"


def _is_dicom(path: str) -> bool:
    try:
        with open(path, "rb") as fh:
            fh.seek(128)
            return fh.read(4) == b"DICM"
    except OSError:
        return False


def sybil_risk(series: Series) -> tuple[list[float], str]:
    """Calibrated 1-6 year lung-cancer risk (0-1) and the input path used."""
    from sybil import Serie

    s: _Sybil = _cached("sybil", _Sybil)
    files = [f for f in series.files if _is_dicom(f)]
    if len(files) == len(series.hu) and files:
        serie, how = Serie(files), "DICOM files"
        out = s.model.predict([serie], threads=-1)
        return [float(v) for v in out.scores[0]], how
    # no DICOM on disk: write the slices as Sybil's own 8-bit PNGs (its DICOM loader's window -600/1500, //256)
    with tempfile.TemporaryDirectory(prefix="sybil-") as d:
        import cv2

        c, w = -600 - 0.5, 1500 - 1
        paths = []
        for i, sl in enumerate(series.hu):
            arr = np.clip(((sl - c) / w + 0.5) * 65535.0, 0, 65535) // 256
            p = os.path.join(d, f"{i:05d}.png")
            cv2.imwrite(p, arr.astype(np.uint8))
            paths.append(p)
        serie = Serie(paths, voxel_spacing=[series.spacing[1], series.spacing[2], series.spacing[0]], file_type="png")
        out = s.model.predict([serie], threads=-1)
        return [float(v) for v in out.scores[0]], "PNG slices (no DICOM files)"


# ---------------------------------------------------------------- AI-CAC
class _AICAC:
    def __init__(self) -> None:
        import torch
        from monai.networks.nets import SwinUNETR

        path = os.environ.get("AICAC_WEIGHTS", "/models/ai_cac/ai_cac_v1.0.0_model_only.pt")
        # same constructor as AI-CAC main_inference.py (img_size is a no-op in MONAI >= 1.3, kept for parity)
        self.net = SwinUNETR(img_size=(512, 512), in_channels=1, out_channels=1, feature_size=96,
                             use_checkpoint=False, spatial_dims=2, drop_rate=0.2)
        ck = torch.load(path, map_location="cpu", weights_only=True)
        sd = ck.get("model_state_dict", ck)
        self.net.load_state_dict({k.removeprefix("module."): v for k, v in sd.items()})
        self.net.eval()
        self.version = f"AI-CAC {AICAC_RELEASE} ({Path(path).name})"


def _center_crop_or_pad(a: np.ndarray, size=(512, 512)) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    """AI-CAC's center_crop_or_pad on [z, y, x]; returns the array and (sy, sx, ty, tx) offsets to map back."""
    h, w = a.shape[1:]
    th, tw = size
    ch, cw = min(h, th), min(w, tw)
    sy, sx = max((h - th) // 2, 0), max((w - tw) // 2, 0)
    ty, tx = max((th - h) // 2, 0), max((tw - w) // 2, 0)
    out = np.zeros((a.shape[0], th, tw), np.float32)
    out[:, ty:ty + ch, tx:tx + cw] = a[:, sy:sy + ch, sx:sx + cw]
    return out, (sy, sx, ty, tx)


def agatston(hu: np.ndarray, mask: np.ndarray, voxel_mm: tuple[float, float, float]) -> tuple[int, int, float]:
    """AI-CAC processing.compute_agatston_for_vol: per 3D-connected lesion (> 1 voxel), voxel count x pixel area x
    thickness / 3 x weight(max HU: 130-199 -> 1, 200-299 -> 2, 300-399 -> 3, >= 400 -> 4). voxel_mm = (y, x, z)."""
    from scipy import ndimage as ndi

    if not mask.any():
        return 0, 0, 0.0
    vv = voxel_mm[0] * voxel_mm[1] * voxel_mm[2]
    lab, n = ndi.label(mask)
    counts = ndi.sum(mask, lab, range(1, n + 1))
    peaks = ndi.maximum(hu, lab, range(1, n + 1))
    score, lesions, vol = 0, 0, 0.0
    for c, m in zip(counts, peaks):
        if c <= 1:
            continue
        w = 0 if m < 130 else 1 if m < 200 else 2 if m < 300 else 3 if m < 400 else 4
        score += round(c * vv / 3.0 * w)
        lesions += int(w > 0)
        vol += c * vv if w > 0 else 0.0
    return int(score), lesions, float(vol)


def cac_score(series: Series, z_range: tuple[int, int] | None = None, batch: int = 8) -> dict:
    """AI-CAC on slabs of k slices. `z_range` = [first, last] Series slice to score (e.g. the heart +- margin); the
    slab grid is the same as for the whole series, so every scored slab gets exactly the input (and the 2D model
    exactly the output) it would get in a whole-series run. None scores every slab, as the AI-CAC repo does."""
    import torch

    m: _AICAC = _cached("cac", _AICAC)
    dz = float(series.spacing[0])
    if dz > 5.0 + 1e-3:
        raise ValueError(f"slice spacing {dz:.2f} mm > 5 mm: outside AI-CAC's 2.5-5 mm development range")
    k = max(1, int(round(3.0 / dz))) if dz < 2.5 else 1
    n_all = len(series.hu) // k  # slabs in a whole-series run
    s0, s1 = (0, n_all) if z_range is None else (max(z_range[0] // k, 0), min(z_range[1] // k + 1, n_all))
    if s1 <= s0:
        raise ValueError(f"empty slice range {z_range}")
    hu = series.hu[s0 * k:s1 * k]
    hu = hu.reshape(-1, k, *hu.shape[1:]).mean(1) if k > 1 else hu
    x, _ = _center_crop_or_pad(np.asarray(hu, np.float32))
    logits = np.zeros_like(x)
    with torch.no_grad():
        for s in range(0, len(x), batch):
            logits[s:s + batch] = m.net(torch.from_numpy(x[s:s + batch, None]))[:, 0].numpy()
    mask = logits > 0  # AI-CAC thresholds the raw output at 0 (p = 0.5)
    score, lesions, vol = agatston(x, mask, (series.spacing[1], series.spacing[2], dz * k))
    per_slab = mask.sum((1, 2))
    best = int(np.argmax(per_slab)) + s0 if per_slab.any() else None
    return {"agatston": score, "lesions": lesions, "volume_mm3": vol, "k": k, "slab_mm": dz * k,
            "n_slabs": len(x), "n_slabs_series": n_all, "slices": [s0 * k, s1 * k - 1],
            "best_slice": None if best is None else int(best * k + k // 2),
            "best_pixels": int(per_slab.max()) if per_slab.any() else 0}


def cac_range(series: Series, heart_z, mask) -> tuple[tuple[int, int] | None, str]:
    """Slices AI-CAC scores: the TotalSegmentator heart range - 10 / + 15 mm; else the lung mask's range; else all."""
    if os.environ.get("CHEST_CAC_RANGE", "heart").lower() == "all":
        return None, "all slices (CHEST_CAC_RANGE=all)"
    dz, n = float(series.spacing[0]), len(series.hu)
    if heart_z is not None:
        lo, hi = heart_z[0] - int(np.ceil(CAC_MARGIN_MM[0] / dz)), heart_z[1] + int(np.ceil(CAC_MARGIN_MM[1] / dz))
        return (max(lo, 0), min(hi, n - 1)), "TotalSegmentator heart -10/+15 mm"
    if mask is not None and mask.any():
        zs = np.where(mask.any(axis=(1, 2)))[0]
        return (int(zs.min()), int(zs.max())), "lung-mask slice range (no heart segmentation)"
    return None, "all slices"


# ---------------------------------------------------------------- module entry point
def _version(name: str) -> str:
    try:
        from importlib.metadata import version

        return version(name)
    except Exception:  # noqa: BLE001
        return "unknown"


def _fail(models: dict, key: str, version: str, t0: float, e: Exception) -> None:
    log.exception("%s failed", key)
    models[key] = {"version": version, "seconds": round(time.monotonic() - t0, 2), "state": "failed",
                   "detail": f"{type(e).__name__}: {str(e)[:200]}"}


def analyze(series: Series) -> dict:
    _threads()
    tasks = {t.strip() for t in os.environ.get("CHEST_TASKS", "nodules,risk,cac,emphysema").split(",") if t.strip()}
    findings, measurements, evidence, models = [], {}, [], {}

    # lung mask (lobes): emphysema denominator, nodule location; heart slice range for AI-CAC
    mask, lobes, mid_x, heart_z = None, None, None, None
    if tasks & {"emphysema", "nodules", "cac"}:
        method, t0 = _lung_mask_method(), time.monotonic()
        ver = f"TotalSegmentator {_version('TotalSegmentator')} total --fast (lobes)" if method == "totalseg" \
            else "threshold + connected components (airways kept)"
        try:
            note = f"method={method}"
            if method == "totalseg":
                try:
                    lobes, heart_z = lungs_and_heart_totalseg(series)
                    mask = lobes
                    note += f"; heart slices {heart_z[0]}-{heart_z[1]}" if heart_z else "; no heart found"
                except Exception as e:  # noqa: BLE001 - auto mode falls back to the classical mask, and says so
                    if os.environ.get("CHEST_LUNG_MASK", "auto").lower() != "auto":
                        raise
                    log.exception("TotalSegmentator lung mask failed; using the threshold mask")
                    mask, ver = lung_mask_threshold(series), "threshold + connected components (airways kept)"
                    note = f"TotalSegmentator failed ({type(e).__name__}: {str(e)[:120]}); threshold mask used"
            else:
                mask = lung_mask_threshold(series)
            if mask.any():
                xs = np.where(mask.any(axis=(0, 1)))[0]
                mid_x = float((affine_lps(series) @ np.array([(xs.min() + xs.max()) / 2, 0, 0, 1]))[0])
            models[LUNG_MASK_MODEL] = {"version": ver, "seconds": round(time.monotonic() - t0, 2),
                                       "state": "completed", "detail": note}
        except Exception as e:  # noqa: BLE001
            _fail(models, LUNG_MASK_MODEL, ver, t0, e)

    if "nodules" in tasks:
        t0 = time.monotonic()
        try:
            dets = detect_nodules(series, None if lobes is not None else mask)
            f, ev = _nodule_findings(series, dets, lobes, mid_x, mask)
            lung = lobes if lobes is not None else mask
            outside = sum(1 for d in dets if d["score"] >= NODULE_REPORT_FLOOR
                          and not in_lung(series, d["centre_lps"], float(np.mean(d["size_mm"])), lung))
            findings += f
            evidence += ev
            det: _NoduleDetector = _cached("nodules", _NoduleDetector)
            models[NODULE_MODEL] = {"version": det.version, "seconds": round(time.monotonic() - t0, 2),
                                    "state": "completed",
                                    "detail": f"{len(dets)} raw detections (score >= 0.02); operating point "
                                              f"{NODULE_THRESHOLD} (~1 FP/scan on held-out LUNA16 subset0)"
                                              + (f"; {outside} candidate(s) outside the lungs left out" if outside
                                                 else "")}
        except Exception as e:  # noqa: BLE001
            _fail(models, NODULE_MODEL, "lung_nodule_ct_detection", t0, e)

    if "risk" in tasks:
        t0 = time.monotonic()
        try:
            risk, how = sybil_risk(series)
            for year, r in enumerate(risk, 1):
                measurements[f"Lung cancer risk, {year} year{'s' if year > 1 else ''}"] = {
                    "value": round(100.0 * r, 2), "unit": "%", "model": SYBIL_MODEL_ID}
            s: _Sybil = _cached("sybil", _Sybil)
            models[SYBIL_MODEL_ID] = {"version": s.version, "seconds": round(time.monotonic() - t0, 2),
                                      "state": "completed",
                                      "detail": f"Input: {how}. Sybil is validated on low-dose screening chest CT "
                                                "(NLST, MGH, CGMH); risk from diagnostic or contrast CT is outside "
                                                "its validated setting."}
        except Exception as e:  # noqa: BLE001
            _fail(models, SYBIL_MODEL_ID, f"Sybil {SYBIL_COMMIT[:7]}", t0, e)

    if "cac" in tasks:
        t0 = time.monotonic()
        try:
            rng, why = cac_range(series, heart_z, mask)
            c = cac_score(series, rng)
            band = _band(c["agatston"], CAC_BANDS)
            measurements["Coronary artery calcium (Agatston-equivalent)"] = {
                "value": float(c["agatston"]), "unit": "Agatston", "model": CAC_MODEL, "category": band}
            measurements["Coronary artery calcium volume"] = {"value": round(c["volume_mm3"], 1), "unit": "mm3",
                                                              "model": CAC_MODEL}
            if c["best_slice"] is not None and c["agatston"] > 0:
                evidence.append({"slice": c["best_slice"], "kind": "coronary_calcium",
                                 "label": f"Coronary calcium (largest area); total Agatston {c['agatston']} ({band})"})
            m: _AICAC = _cached("cac", _AICAC)
            slabs = (f"slices {c['slices'][0]}-{c['slices'][1]} of {len(series.hu)} ({why}) "
                     + (f"averaged into {c['n_slabs']} slabs of {c['slab_mm']:.2f} mm" if c["k"] > 1
                        else f"at {c['slab_mm']:.2f} mm"))
            models[CAC_MODEL] = {"version": m.version, "seconds": round(time.monotonic() - t0, 2),
                                 "state": "completed",
                                 "detail": f"{slabs}; {c['lesions']} calcified lesion(s); category {band}. Developed "
                                           "on non-gated, non-contrast chest CT; contrast makes the score unreliable."}
        except Exception as e:  # noqa: BLE001
            _fail(models, CAC_MODEL, f"AI-CAC {AICAC_RELEASE}", t0, e)

    if "emphysema" in tasks and mask is not None:
        t0 = time.monotonic()
        try:
            emp = emphysema(series, mask)
            measurements["Emphysema (LAA-950)"] = {"value": round(emp["laa950_pct"], 2), "unit": "% of lung volume",
                                                   "model": EMPHYSEMA_MODEL}
            for side in ("left", "right"):
                if f"laa950_pct_{side}" in emp:
                    measurements[f"Emphysema (LAA-950), {side} lung"] = {
                        "value": round(emp[f"laa950_pct_{side}"], 2), "unit": "% of lung volume",
                        "model": EMPHYSEMA_MODEL}
            measurements["Lung volume"] = {"value": round(emp["lung_ml"], 0), "unit": "ml", "model": EMPHYSEMA_MODEL}
            models[EMPHYSEMA_MODEL] = {"version": "1", "seconds": round(time.monotonic() - t0, 2), "state": "completed",
                                       "detail": f"% of lung voxels < {LAA_HU:.0f} HU in the "
                                                 f"{models[LUNG_MASK_MODEL]['version']} "
                                                 "mask. Kernel-, dose- and thickness-dependent; >= 5-6% is a common "
                                                 "research cut-off for emphysema on inspiratory CT."}
        except Exception as e:  # noqa: BLE001
            _fail(models, EMPHYSEMA_MODEL, "1", t0, e)
    elif "emphysema" in tasks:
        models[EMPHYSEMA_MODEL] = {"version": "1", "seconds": 0.0, "state": "failed", "detail": "no lung mask"}

    return {"findings": findings, "measurements": measurements, "evidence": evidence, "models": models}
