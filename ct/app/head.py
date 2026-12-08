"""Head CT triage (qER-class): intracranial haemorrhage and its five subtypes, plus bleed volume.

Models
------
* ICH detection - `ianpan/ct-head-hemorrhage-detection` (Hugging Face, MIT licence), pinned to revision
  ICH_MODEL_REVISION. A MaxViT-Tiny slice classifier on 9-channel slabs (3 adjacent slices x brain/subdural/bone
  windows) plus a bidirectional GRU over the slice features. Trained on the RSNA 2019 ICH challenge data.
  Preprocessing, label order and the slice/series logit blends below follow the model card and the repo's
  `inference.py` at that revision (MIT, Ian Pan); the network classes come from the author's `skp` package.
  The series score per finding is the card's "fixed blend": (1-a)*logit(max baseline slice prob) + a*attention
  logit, with a per class from config.json.
* Bleed volume - TotalSegmentator task `cerebral_bleed` (nnU-Net 3d_fullres at 0.34 x 0.34 x 2.8 mm, Apache-2.0,
  free task; no fast mode exists for it) on CPU, run only when "Any intracranial haemorrhage" is flagged and
  HEAD_BLEED_VOLUME=on. It segments intracerebral (intraparenchymal) haemorrhage; extra-axial bleeds
  (subdural/epidural) are not what it was trained for, so the value is reported as intracerebral volume.
  OFF by default: it works on CPU but takes minutes per scan (see ct/eval/benchmarks/cq500.json), which would hold
  back the time-critical ICH flag; run it as a second, asynchronous call if the volume is wanted.

Input handling
--------------
`Series.hu` is ordered feet -> head, rows anterior -> posterior, columns patient right -> left: the DICOM-like
(inferior->superior, A->P, R->L) layout the model card asks for. The RSNA training series were 5 mm class
(<= 60 slices, ~5 mm apart), so a thin series (slice spacing < THIN_SPACING_MM) is averaged in HU into
contiguous ~5 mm slabs first (k = round(5 / spacing) slices per slab) - the same "resample to ~5 mm" step
Qure describe for qER. Evidence slice indices always refer to `Series.hu` (centre slice of a slab).

Operating points
----------------
Two per-finding threshold sets, both chosen on a development split held out from CQ500 (ct/eval/eval_cq500.py: one
third of scans, stratified, seed 2018) and never on the scans used to report sensitivity/specificity (the other two
thirds): standard (>= 90% development sensitivity) and high_sensitivity (>= 95%, the default, matching the
registry's operating point for ich_detect). The model card sets no clinical threshold.

Environment
-----------
ICH_MODEL_DIR        local dir with classifier/ and sequence/ safetensors, a gs:// prefix, or an HF repo id
                     (default: the HF id, downloaded at ICH_MODEL_REVISION)
ICH_MODEL_REVISION   HF revision (default pinned sha)
HEAD_TORCH_THREADS   torch intra-op threads (default: torch's own)
HEAD_BATCH           slabs per forward pass (default 4)
HEAD_OPERATING_POINT high_sensitivity (default) or standard
HEAD_BLEED_VOLUME    "off" (default) or "on" (TotalSegmentator bleed volume for flagged scans)
TOTALSEG_HOME_DIR    TotalSegmentator weights dir (its own variable; bake the Task150 weights into the image)
"""
from __future__ import annotations

import logging
import os
import tempfile
import threading
import time

import numpy as np

from .series import Series

log = logging.getLogger("radai.ct.head")

ICH_REPO = "ianpan/ct-head-hemorrhage-detection"
ICH_MODEL_REVISION = os.environ.get("ICH_MODEL_REVISION", "21d5a897c690ecd5da75fca444cbf0c73646a1dc")
ICH_MODEL_DIR = os.environ.get("ICH_MODEL_DIR", ICH_REPO)
ICH_CODE_REVISION = "914c57d"  # skp source revision named in the model card / config.json
BLEED_MODEL = "totalsegmentator/cerebral_bleed"

LABELS = ["epidural", "intraparenchymal", "intraventricular", "subarachnoid", "subdural", "any"]
NAMES = {"any": "Any intracranial haemorrhage", "epidural": "Epidural haemorrhage",
         "intraparenchymal": "Intraparenchymal haemorrhage", "intraventricular": "Intraventricular haemorrhage",
         "subarachnoid": "Subarachnoid haemorrhage", "subdural": "Subdural haemorrhage"}
REPORT_ORDER = ["any", "intraparenchymal", "intraventricular", "subdural", "epidural", "subarachnoid"]

# From the model card / config.json at the pinned revision.
WINDOWS = np.asarray([[40.0, 80.0], [80.0, 200.0], [600.0, 2800.0]], dtype=np.float32)  # brain, subdural, bone
SLICE_ALPHA = np.asarray([0.75, 0.75, 0.75, 0.75, 0.75, 1.0], dtype=np.float32)
SERIES_ALPHA = np.asarray([0.5, 0.25, 0.5, 1.0, 0.5, 0.5], dtype=np.float32)
IMAGE_SIZE, RESIZE_ABOVE, MAX_SEQ = 512, 640, 64

TARGET_SLAB_MM = 5.0
THIN_SPACING_MM = 2.5

# Series-score thresholds at >= 90% sensitivity on the CQ500 development split (see module docstring).
# Filled from ct/eval/eval_cq500.py; eval reports test-split sensitivity/specificity at exactly these values.
# (target sensitivity on the development split, per-finding thresholds). high_sensitivity is the registry's declared
# operating point for ich_detect (triage: a missed bleed costs more than an extra read). Choose with
# HEAD_OPERATING_POINT=standard|high_sensitivity.
OPERATING_POINTS = {
    "standard": (0.90, {"any": 0.844933, "intraparenchymal": 0.098282, "intraventricular": 0.967274,
                        "subdural": 0.870473, "epidural": 0.043704, "subarachnoid": 0.636958}),
    "high_sensitivity": (0.95, {"any": 0.087127, "intraparenchymal": 0.029885, "intraventricular": 0.927537,
                                "subdural": 0.063775, "epidural": 0.043704, "subarachnoid": 0.395012}),
}
OPERATING_POINT_NAME = os.environ.get("HEAD_OPERATING_POINT", "high_sensitivity")
TARGET_SENS, THRESHOLDS = OPERATING_POINTS[OPERATING_POINT_NAME]
OPERATING_POINT = (f"{OPERATING_POINT_NAME}: sensitivity >= {TARGET_SENS:.2f} on CQ500 development split "
                   "(163 of 488 studies, seed 2018)")

_LOCK = threading.Lock()
_CACHE: dict = {}


# ---------------------------------------------------------------- model loading (once per process)
def _model_files() -> tuple[str, str]:
    src = ICH_MODEL_DIR
    names = ("classifier/model.safetensors", "sequence/model.safetensors")
    if os.path.isdir(src):
        return tuple(os.path.join(src, n) for n in names)  # type: ignore[return-value]
    if src.startswith("gs://"):
        from google.cloud import storage  # optional: only when weights are pulled straight from GCS

        bucket, _, prefix = src[5:].partition("/")
        dest = os.path.join(tempfile.gettempdir(), "ich-model", prefix.strip("/"))
        out = []
        for n in names:
            p = os.path.join(dest, n)
            if not os.path.exists(p):
                os.makedirs(os.path.dirname(p), exist_ok=True)
                storage.Client().bucket(bucket).blob(f"{prefix.strip('/')}/{n}").download_to_filename(p + ".part")
                os.replace(p + ".part", p)
            out.append(p)
        return tuple(out)  # type: ignore[return-value]
    from huggingface_hub import hf_hub_download

    return tuple(hf_hub_download(src, n, revision=ICH_MODEL_REVISION) for n in names)  # type: ignore[return-value]


def _ich_model() -> dict:
    with _LOCK:
        if "ich" in _CACHE:
            return _CACHE["ich"]
        import torch
        from safetensors.torch import load_file
        from skp.configs import Config
        from skp.configs.defaults import classification_2d_defaults
        from skp.models.classification.ich_sequence import Net as SequenceModel
        from skp.models.classification.net2d import Net as Classifier

        if os.environ.get("HEAD_TORCH_THREADS"):
            torch.set_num_threads(int(os.environ["HEAD_TORCH_THREADS"]))
        t0 = time.monotonic()
        cls_path, seq_path = _model_files()

        cfg = Config()  # == inference.py::_classifier_config at the pinned revision
        classification_2d_defaults(cfg)
        cfg.backbone, cfg.pretrained, cfg.num_input_channels, cfg.num_classes = "maxvit_tiny_tf_512.in1k", False, 9, 6
        cfg.pool, cfg.dropout, cfg.normalization = "avg", 0.2, "linear"
        cfg.normalization_params = {"input_min": 0.0, "input_max": 1.0, "output_min": -1.0, "output_max": 1.0}
        cfg.backbone_img_size, cfg.image_height, cfg.image_width = False, IMAGE_SIZE, IMAGE_SIZE
        clf = Classifier(cfg)
        clf.load_state_dict(load_file(cls_path, device="cpu"), strict=True)
        clf.eval()

        scfg = Config()  # == inference.py::_sequence_config
        for k, v in dict(feature_dim=512, num_classes=6, sequence_projection_dim=512, sequence_hidden_dim=256,
                         sequence_num_layers=2, sequence_dropout=0.2, sequence_architecture="gru", attention_dim=128,
                         dropout=0.2, feature_noise_std=0.02, feature_dropout=0.05,
                         slice_feature_dropout=0.02).items():
            setattr(scfg, k, v)
        seq = SequenceModel(scfg)
        seq.load_state_dict(load_file(seq_path, device="cpu"), strict=True)
        seq.eval()
        _CACHE["ich"] = {"clf": clf, "seq": seq, "load_s": round(time.monotonic() - t0, 2)}
        return _CACHE["ich"]


# ---------------------------------------------------------------- preprocessing
def _window(img: np.ndarray) -> np.ndarray:
    """One HU slice -> (3, 512, 512) in [0, 1] (inference.py::window_hu_slice)."""
    import cv2

    img = np.asarray(img, dtype=np.float32)
    h, w = img.shape
    if h > RESIZE_ABOVE or w > RESIZE_ABOVE:
        img = cv2.resize(img, (IMAGE_SIZE, IMAGE_SIZE), interpolation=cv2.INTER_AREA)
        h, w = img.shape
    top, left = max((h - IMAGE_SIZE) // 2, 0), max((w - IMAGE_SIZE) // 2, 0)
    img = img[top:top + IMAGE_SIZE, left:left + IMAGE_SIZE]
    lo = WINDOWS[:, 0] - WINDOWS[:, 1] / 2
    x = (np.clip(img[None], lo[:, None, None], (lo + WINDOWS[:, 1])[:, None, None]) - lo[:, None, None]) \
        / (WINDOWS[:, 1][:, None, None] + 1e-6)
    ph, pw = IMAGE_SIZE - x.shape[1], IMAGE_SIZE - x.shape[2]
    return np.pad(x, ((0, 0), (ph // 2, ph - ph // 2), (pw // 2, pw - pw // 2)))


def _slabs(series: Series) -> tuple[np.ndarray, np.ndarray, int]:
    """HU volume for the model (thin series averaged into ~5 mm slabs) and each slab's centre index in series.hu."""
    hu = np.nan_to_num(series.hu.astype(np.float32), nan=-1024.0)
    dz = float(series.spacing[0])
    k = int(round(TARGET_SLAB_MM / dz)) if 0.05 < dz < THIN_SPACING_MM else 1
    if k <= 1:
        return hu, np.arange(len(hu)), 1
    n = int(np.ceil(len(hu) / k))
    vol = np.stack([hu[i * k:(i + 1) * k].mean(0) for i in range(n)])
    centre = np.minimum(np.arange(n) * k + k // 2, len(hu) - 1)
    return vol, centre, k


def _logit(p: np.ndarray) -> np.ndarray:
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-x))


def predict_ich(series: Series, batch: int | None = None) -> dict:
    """Run the ICH model on a series. Returns series/slice probabilities (label order LABELS)."""
    import torch

    m = _ich_model()
    clf, seq = m["clf"], m["seq"]
    vol, centre, k = _slabs(series)
    win = np.stack([_window(s) for s in vol])  # (D, 3, 512, 512)
    zero = np.zeros_like(win[0])
    batch = batch or int(os.environ.get("HEAD_BATCH", "4"))
    feats, base = [], []
    with torch.inference_mode():
        for s in range(0, len(win), batch):
            idx = range(s, min(s + batch, len(win)))
            x = np.stack([np.concatenate([win[i - 1] if i > 0 else zero, win[i],
                                          win[i + 1] if i + 1 < len(win) else zero]) for i in idx])
            f = clf.extract_features(torch.from_numpy(np.ascontiguousarray(x, dtype=np.float32)), normalize=True)
            feats.append(f)
            base.append(clf.linear(f))
        feats_t, base_logits = torch.cat(feats).float(), torch.cat(base).float().numpy()
        n = len(feats_t)
        sampled = np.arange(n) if n <= MAX_SEQ else np.rint(np.linspace(0, n - 1, MAX_SEQ)).astype(np.int64)
        st = torch.from_numpy(sampled)
        out = seq({"x": feats_t[st].unsqueeze(0), "position": (st.float() / max(n - 1, 1)).unsqueeze(0),
                   "valid_mask": torch.ones((1, len(sampled)), dtype=torch.bool),
                   "length": torch.tensor([len(sampled)], dtype=torch.long)})
        ctx = out["slice_logits"][0].float().numpy()
        series_ctx = out["series_logits"][0].float().numpy()
    # nearest sampled position for every slab (inference.py::_restore_predictions)
    right = np.clip(np.searchsorted(sampled, np.arange(n), side="left"), 0, len(sampled) - 1)
    left = np.clip(right - 1, 0, len(sampled) - 1)
    nearest = np.where(np.abs(np.arange(n) - sampled[left]) <= np.abs(sampled[right] - np.arange(n)), left, right)
    ctx = ctx[nearest]
    slice_p = _sigmoid((1 - SLICE_ALPHA) * base_logits + SLICE_ALPHA * ctx)
    base_series = np.clip(_sigmoid(base_logits).max(0), 1e-6, 1 - 1e-6)
    series_p = _sigmoid((1 - SERIES_ALPHA) * _logit(base_series) + SERIES_ALPHA * series_ctx)
    return {"series": series_p, "slices": slice_p, "centre": centre, "k": k, "n_slabs": n,
            "baseline_series": base_series, "contextual_series": _sigmoid(series_ctx)}


# ---------------------------------------------------------------- bleed volume
def bleed_volume_ml(series: Series) -> tuple[float, dict]:
    """Intracerebral haemorrhage volume (ml) from TotalSegmentator `cerebral_bleed` on CPU."""
    import nibabel as nib
    import SimpleITK as sitk
    from totalsegmentator.config import set_config_key
    from totalsegmentator.python_api import totalsegmentator

    try:
        set_config_key("send_usage_stats", False)  # no outbound usage pings from a clinical service
    except Exception:  # noqa: BLE001 - config file not writable; TotalSegmentator still runs
        pass
    import multiprocessing

    # TotalSegmentator sets torch threads to multiprocessing.cpu_count() on CPU; honour HEAD_TORCH_THREADS instead.
    threads, cpu_count = int(os.environ.get("HEAD_TORCH_THREADS", "0") or 0), multiprocessing.cpu_count
    with tempfile.TemporaryDirectory(prefix="head-bleed-") as d:
        src = os.path.join(d, "ct.nii.gz")
        sitk.WriteImage(series.to_sitk(), src)
        if threads:
            multiprocessing.cpu_count = lambda: threads
        try:
            seg = totalsegmentator(src, None, task="cerebral_bleed", device="cpu", quiet=True, ml=True,
                                   nr_thr_resamp=1, nr_thr_saving=1)
        finally:
            multiprocessing.cpu_count = cpu_count
        img = seg if isinstance(seg, nib.Nifti1Image) else nib.load(seg)
        voxels = int((np.asarray(img.dataobj) > 0).sum())
        vox_ml = float(np.prod(img.header.get_zooms()[:3])) / 1000.0
    return round(voxels * vox_ml, 2), {"voxels": voxels}


# ---------------------------------------------------------------- module entry point
def _version() -> str:
    return f"{ICH_REPO}@{ICH_MODEL_REVISION[:12]} (skp@{ICH_CODE_REVISION})"


def analyze(series: Series) -> dict:
    findings, evidence, measurements, models = [], [], {}, {}
    t0, warm = time.monotonic(), "ich" in _CACHE
    try:
        r = predict_ich(series)
        secs = round(time.monotonic() - t0, 2)
        note = (f"{len(series.hu)} slices at {series.spacing[0]:.2f} mm averaged into {r['n_slabs']} slabs of "
                f"{r['k']} for the 5 mm-trained model" if r["k"] > 1 else f"{r['n_slabs']} slices used as acquired")
        if not warm:
            note += f"; includes {_CACHE['ich']['load_s']} s one-off model load"
        models[ICH_REPO] = {"version": _version(), "seconds": secs, "state": "completed", "detail": note}
    except Exception as e:  # noqa: BLE001 - a failed model is reported, never replaced by a made-up score
        log.exception("ICH model failed")
        models[ICH_REPO] = {"version": _version(), "seconds": round(time.monotonic() - t0, 2), "state": "failed",
                            "detail": f"{type(e).__name__}: {str(e)[:200]}"}
        return {"findings": [], "measurements": {}, "evidence": [], "models": models}

    any_i = LABELS.index("any")
    for lab in REPORT_ORDER:
        i = LABELS.index(lab)
        score, thr = float(r["series"][i]), float(THRESHOLDS[lab])
        f = {"name": NAMES[lab], "score": round(score, 4), "threshold": thr, "flag": bool(score >= thr),
             "model": ICH_REPO, "detail": f"Operating point: {OPERATING_POINT}"}
        if f["flag"]:
            pos = np.where(r["slices"][:, i] >= 0.5)[0]
            if len(pos):
                f["location"] = (f"axial slices {int(r['centre'][pos.min()])}-{int(r['centre'][pos.max()])} "
                                 f"of {len(series.hu)} (feet to head)")
        findings.append(f)

    # evidence: slabs with the highest any-haemorrhage probability, labelled with their leading subtype
    order = np.argsort(-r["slices"][:, any_i])[:5]
    for j in order:
        p = r["slices"][j]
        sub = max(range(5), key=lambda c: p[c])
        evidence.append({"slice": int(r["centre"][j]), "kind": "ich_probability",
                         "label": f"Haemorrhage p={p[any_i]:.2f} (most likely {LABELS[sub]} {p[sub]:.2f})"})

    if findings[0]["flag"] and os.environ.get("HEAD_BLEED_VOLUME", "off").lower() == "on":
        t1 = time.monotonic()
        try:
            ml, info = bleed_volume_ml(series)
            measurements["Intracerebral haemorrhage volume"] = {"value": ml, "unit": "ml", "model": BLEED_MODEL}
            for f in findings:
                if f["name"] == NAMES["intraparenchymal"] and f["flag"]:
                    f["volume_ml"] = ml
            models[BLEED_MODEL] = {"version": _totalseg_version(), "seconds": round(time.monotonic() - t1, 2),
                                   "state": "completed", "detail": "TotalSegmentator cerebral_bleed (Task150), CPU"}
        except ImportError as e:
            models[BLEED_MODEL] = {"version": "not installed", "seconds": 0.0, "state": "failed",
                                   "detail": f"TotalSegmentator unavailable: {e}"}
        except Exception as e:  # noqa: BLE001
            log.exception("bleed volume failed")
            models[BLEED_MODEL] = {"version": _totalseg_version(), "seconds": round(time.monotonic() - t1, 2),
                                   "state": "failed", "detail": f"{type(e).__name__}: {str(e)[:200]}"}
    return {"findings": findings, "measurements": measurements, "evidence": evidence, "models": models}


def _totalseg_version() -> str:
    try:
        from importlib.metadata import version

        return f"TotalSegmentator {version('TotalSegmentator')} task cerebral_bleed"
    except Exception:  # noqa: BLE001
        return "TotalSegmentator task cerebral_bleed"
