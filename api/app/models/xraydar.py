"""X-Raydar CV (XNet38MS): 37 chest X-ray findings from a multi-scale Inception v3 ensemble (299/512/1024 px).

Source: Cid, Macpherson et al., "Development and validation of open-source deep neural networks for comprehensive
chest x-ray reading", Lancet Digital Health 2024;6:e44-e57. Code github.com/x-raydar/x-raydar-cv, weights
huggingface.co/dnamodel/xraydar-cv. Trained on ~2.5 million studies from six UK NHS hospitals.

This software includes Warwick X-Raydar code © 2023, The University of Warwick.
LICENCE: academic research and non-clinical, non-commercial evaluation only. The licence counts "research towards
developing products for sale" as commercial use; any product use needs a licence from Warwick Ventures
(ventures@warwick.ac.uk). The full licence text is reproduced verbatim at the end of this file, as it requires.

What is copied from the official repository (src/utils/dicom_utils.py, src/utils/image_utils.py,
src/model_20210820_XNet38MS/predict.py) is the preprocessing, kept line-for-line so scores match the official
pipeline: min/max intensity normalisation, histogram-based border mask and crop, aspect-preserving resize with
black padding to 1024 x 1024, then a resize to each scale, ToTensor and Normalize(0.491, 0.271). The network is
torchvision's Inception3 with a 1-channel stem, which has the same layers and parameter names as the official
wt_inception.Inception3; the official transform_input step (x * 0.5 for single-channel input) is applied in
forward(). Per-scale sigmoid probabilities are averaged, as in the official predict.main.

Inputs: the official pipeline starts from DICOM (VOI LUT applied, MONOCHROME1 inverted). Pass a PIL image that is
already in display orientation (white bones). 8-bit and 16-bit greyscale are both handled.

Speed (CPU, Intel Xeon 2.8 GHz, all three scales, measured): ~1.1 s/image with 6 threads at batch 1; 4.5-6 s/image on
one thread. External check on NIH ChestX-ray14 (official test split, 6,000-image stratified subset): mean AUC 0.79 over
the 14 CXR14 labels (training/eval/benchmarks/cxr14.json).

Scores are the model's sigmoid probabilities for its UK training population. They are not calibrated for other
populations. Not for clinical use.
"""
from __future__ import annotations

import itertools
import operator
import os
from functools import lru_cache

import numpy as np
from PIL import Image

from . import device, local_model_dir

SOURCE = "X-Raydar"
DEFAULT_ID = "dnamodel/xraydar-cv"
SCALES = (299, 512, 1024)

# Output index -> label, from the official report_utils.load_list_radiologicalfindings(num_labels=38).
LABELS = [
    "abnormal_non_clinically_important", "aortic_calcification", "apical_changes", "atelectasis",
    "axillary_abnormality", "bronchial_changes", "bulla", "cardiomegaly", "cavity", "clavicle_fracture",
    "consolidation", "cardiac_calcification", "dextrocardia", "dilated_bowel", "emphysema",
    "ground_glass_opacification", "hemidiaphragm_elevated", "hernia", "hyperexpanded_lungs",
    "interstitial_shadowing", "mediastinum_displaced", "mediastinum_widened", "object", "paraspinal_mass",
    "paratracheal_hilar_enlargement", "parenchymal_lesion", "pleural_abnormality", "pleural_effusion",
    "pneumomediastinum", "pneumoperitoneum", "pneumothorax", "rib_fracture", "rib_lesion", "scoliosis",
    "subcutaneous_emphysema", "tortuosity_aorta", "Pulmonary_bloodflow_redis.", "volume_loss",
]
# Display names for outputs 1..37 (the 37 radiological findings). Output 0 is a meta-class
# ("abnormal, not clinically important") and is reported separately by analyze().
FINDINGS = [
    "Aortic calcification", "Apical changes", "Atelectasis", "Axillary abnormality", "Bronchial changes",
    "Bulla", "Cardiomegaly", "Cavity", "Clavicle fracture", "Consolidation", "Cardiac calcification",
    "Dextrocardia", "Dilated bowel", "Emphysema", "Ground-glass opacification", "Hemidiaphragm elevated",
    "Hernia", "Hyperexpanded lungs", "Interstitial shadowing", "Mediastinum displaced", "Mediastinum widened",
    "Object", "Paraspinal mass", "Paratracheal/hilar enlargement", "Parenchymal lesion", "Pleural abnormality",
    "Pleural effusion", "Pneumomediastinum", "Pneumoperitoneum", "Pneumothorax", "Rib fracture", "Rib lesion",
    "Scoliosis", "Subcutaneous emphysema", "Tortuosity of aorta", "Pulmonary blood flow redistribution",
    "Volume loss",
]
META = "Abnormal (not clinically important)"
# Official triage rule (predict.main): urgency = max over findings with probability > 0.5 of this per-output level.
URGENCY_LEVEL = [1, 1, 1, 1, 2, 1, 1, 1, 2, 2, 2, 1, 1, 2, 1, 2, 1, 1, 1, 2, 2, 3, 1, 2, 2, 2, 2, 2, 3, 3, 3, 2, 2,
                 1, 3, 1, 2, 1]
URGENCY_TEXT = ["normal", "non-urgent", "urgent", "critical"]
THRESHOLD = 0.5  # the official predict.main cut-off for a positive finding
MEAN, STD = 0.491, 0.271


def _weights_dir() -> str:
    """Folder holding cv/is{299,512,1024}/model_best.pth.tar: XRAYDAR_ID as a local folder, else a Hub download."""
    mid = local_model_dir(os.getenv("XRAYDAR_ID", DEFAULT_ID))
    if os.path.isdir(mid):
        return mid
    from huggingface_hub import snapshot_download

    return snapshot_download(mid, allow_patterns=["cv/*/model_best.pth.tar", "README.md", "config.json"])


def _load_state(path: str) -> dict:
    """The checkpoints also carry the optimiser and a numpy scalar; allow just that so weights_only stays on."""
    import torch
    from torch.serialization import safe_globals

    core = getattr(np, "_core", None) or np.core  # numpy 2 moved numpy.core to numpy._core
    allowed = [(core.multiarray.scalar, "numpy.core.multiarray.scalar"), np.dtype, np.dtypes.Float64DType]
    with safe_globals(allowed):
        ck = torch.load(path, map_location="cpu", weights_only=True)
    return ck["state_dict"]


def _build_net(state: dict):
    import torch
    from torchvision.models.inception import BasicConv2d, Inception3

    class XNet38(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.net = Inception3(num_classes=38, aux_logits=True, transform_input=False, init_weights=False)
            self.net.Conv2d_1a_3x3 = BasicConv2d(1, 32, kernel_size=3, stride=2)  # single-channel stem

        def forward(self, x):
            return self.net(x * 0.5)  # official _transform_input: x*(0.25/0.5) + (0.5-0.5)/0.5

    m = XNet38()
    m.net.load_state_dict(state, strict=True)
    return m.eval()


@lru_cache
def model() -> dict:
    """{scale: network} for the three scales, on device()."""
    root = _weights_dir()
    dev = device()
    return {s: _build_net(_load_state(os.path.join(root, "cv", f"is{s}", "model_best.pth.tar"))).to(dev)
            for s in SCALES}


# --- Official preprocessing (dicom_utils / image_utils), kept as in the source -------------------------------------

def _idxs_longest_sequence_of_zeros(A):
    if not len(A):
        return -1, -1
    thr = 0.01 * sum(A) / len(A)  # 1% of the uniformly distributed data
    A[A < thr] = 0
    if np.argmax(A == 0):
        lz = (list(y) for (x, y) in itertools.groupby((enumerate(A)), operator.itemgetter(1)) if x == 0)
        i = max(lz, key=len)
        return i[0][0], i[-1][0]
    return -1, -1


def _hist_min_max(img):
    """Min and max of the informative image, discarding artificial low/high plateaus (borders, burnt-in text)."""
    vals = img.ravel()
    minImg = vals.min()
    maxImg = vals.max()
    minZeros = (0.005 * (maxImg - minImg)).astype(int)
    if minZeros > 0:
        h, b = np.histogram(vals, bins=maxImg - minImg, range=(minImg, maxImg))
        p50 = np.percentile(vals, 50)
        i_p50 = np.argmax(b > p50)
        h_inf = h[:i_p50]
        b_inf = b[:i_p50]
        h_sup = h[i_p50:]
        b_sup = b[i_p50:-1]
        hi_min_idx, hi_max_idx = _idxs_longest_sequence_of_zeros(h_inf)
        hs_min_idx, hs_max_idx = _idxs_longest_sequence_of_zeros(h_sup)
        if (hi_max_idx - hi_min_idx) >= minZeros:
            minImg = b_inf[hi_max_idx]
        if (hs_max_idx - hs_min_idx) >= minZeros:
            maxImg = b_sup[hs_min_idx]
    return minImg, maxImg


def _mask_img(raw):
    minImg, maxImg = _hist_min_max(raw)
    m = np.zeros(raw.shape, dtype=np.int8)  # mask_bgfg: background -1, foreground +1, image 0
    m[raw <= minImg] = -1
    m[raw >= maxImg] = 1
    m[m == 0] = 2
    m[m < 2] = 0
    m[m == 2] = 1
    if m.max() == 0:
        m[m == 0] = 1
    return m.astype(np.uint8)


def _img_norm(img, ymin=0, ymax=255):
    c = (img.min() + img.max()) / 2
    w = max(img.max() - img.min(), 2)  # guard: the official code divides by (w - 1); a flat image would be 0/0
    out = ((img - (c - 0.5)) / (w - 1) + 0.5) * (ymax - ymin) + ymin
    out[out > ymax] = ymax
    out[out < ymin] = ymin
    return out.astype(int)


def _img_cropped_to_mask(img, mask, prctThr=0.0):
    sumCols = np.sum(mask, axis=0)
    sumRows = np.sum(mask, axis=1)
    thrCols = prctThr * max(sumCols)
    thrRows = prctThr * max(sumRows)
    c = np.where(sumCols > thrCols)[0]
    r = np.where(sumRows > thrRows)[0]
    return img[min(r):max(r) + 1, min(c):max(c) + 1]


def _img_resize_padding(img, size=1024):
    div = max(img.shape[0] / size, img.shape[1] / size)
    im = Image.fromarray(img.astype(np.uint8)).resize((int(img.shape[1] / div), int(img.shape[0] / div)),
                                                      resample=Image.Resampling.BILINEAR)
    out = Image.new("L", (size, size))
    out.paste(im, ((size - im.size[0]) // 2, (size - im.size[1]) // 2))
    return np.array(out)


def _pixels(im: Image.Image) -> np.ndarray:
    """Integer pixel array (the official pipeline works on integer DICOM values)."""
    if im.mode in ("I;16", "I;16B", "I;16L", "I"):
        return np.asarray(im).astype(np.int64)
    if im.mode == "F":
        a = np.asarray(im, dtype=np.float64)
        return np.round((a - a.min()) / max(float(a.max() - a.min()), 1e-6) * 65535).astype(np.int64)
    return np.asarray(im.convert("L")).astype(np.int64)


def clean(im: Image.Image) -> np.ndarray:
    """dicom_utils.img_clean for an image: normalise to 0-255, crop to the histogram mask (prctThr=0.1)."""
    raw = _pixels(im)
    return _img_cropped_to_mask(_img_norm(raw), _mask_img(raw), prctThr=0.1)


def preprocess(im: Image.Image) -> dict:
    """predict.prepare_data: {scale: 1x1xSxS tensor}."""
    from torchvision import transforms

    padded = Image.fromarray(_img_resize_padding(clean(im), 1024).astype(np.uint8))
    out = {}
    for s in SCALES:
        t = transforms.Compose([transforms.Resize(s), transforms.ToTensor(),
                                transforms.Normalize(mean=[MEAN], std=[STD])])
        out[s] = t(padded).unsqueeze(0)
    return out


def probs_batch(images: list[Image.Image]) -> np.ndarray:
    """N x 38 averaged sigmoid probabilities (column order = LABELS). Used by the benchmark."""
    import torch

    nets = model()
    dev = device()
    pre = [preprocess(im) for im in images]
    acc = None
    with torch.inference_mode():
        for s in SCALES:
            x = torch.cat([p[s] for p in pre]).to(dev)
            p = torch.sigmoid(nets[s](x).float()).cpu().numpy()
            acc = p if acc is None else acc + p
    return acc / len(SCALES)


def analyze(im: Image.Image) -> dict:
    """All outputs: the 37 findings (sorted), the meta-class score and the official urgency level."""
    p = probs_batch([im])[0]
    rows = [{"name": n, "score": float(s), "source": SOURCE} for n, s in zip(FINDINGS, p[1:])]
    rows.sort(key=lambda r: r["score"], reverse=True)
    urg = URGENCY_TEXT[int(np.max((p > THRESHOLD) * np.array(URGENCY_LEVEL)))]
    return {"findings": rows, "abnormal_not_clinically_important": float(p[0]), "urgency": urg,
            "probs": p}


def run(im: Image.Image) -> list[dict]:
    """The 37 findings as {"name", "score", "source"}, highest score first."""
    return analyze(im)["findings"]


# ---------------------------------------------------------------------------------------------------------------
# Warwick X-Raydar licence, reproduced verbatim as its redistribution terms require:
#
# Warwick X-Raydar © 2023, The University of Warwick (the "Software")
#
# Definition of Software. For the purposes of this License, "Software" refers to several distinct components:
#
# a. The X-Raydar portal, which provides access to real-time evaluation of DICOM files
#
# b. The programmable Application Programming Interfaces (APIs) for X-Raydar and X-Raydar-NLP
#
# c. The neural network weights and code implementing X-Raydar and X-Raydar-NLP functionalities
#
# These components are collectively referred to as "Software" throughout this agreement.
#
# Ownership and Property Rights. The Software remains the property of the University of Warwick ("the University").
#
# Distribution and Purpose of the License. The Software is distributed "AS IS" under this License solely for academic research and non-clinical, non-commercial evaluation. The University, as a charitable foundation, aims to protect its assets for educational and research purposes and therefore makes no warranty as to the Software's accuracy or suitability for any particular purpose or use under specific conditions.
#
# Disclaimer and Responsibility. The University disclaims all responsibility for the use made of the Software and any outcomes arising from such use. It further disclaims any liability for the outcomes arising from using the Software.
#
# Liability and Indemnification. The Licensee agrees to indemnify the University and hold it harmless from and against any and all claims, damages, and liabilities asserted by third parties (including claims for negligence) which arise directly or indirectly from the use of the Software.
#
# Prohibition of Commercial and Clinical Use. Commercial or clinical use of the Software is strictly prohibited. "Commercial use" is defined as any use that results in financial return, including integration into products for sale, research towards developing products for sale, or providing services to external organizations for payment. If you are interested in using the Software commercially, please contact Warwick Ventures, the technology transfer company of the University, to negotiate a license. In cases where academic researchers would like to collaborate with commercial entities for research purposes, the academic partner should contact Warwick Ventures to establish an agreement allowing such collaborative use under this License. This will ensure clarity on intellectual property and publication rights.
#
# Redistribution restrictions. Redistribution of the original or modified software is permitted solely for academic research or non-commercial, non-clinical evaluation under the following conditions:
#
# a. Redistributions must include this full license document verbatim without modification.
#
# b. All redistributions must also conspicuously include the following copyright notice: “This software includes Warwick X-Raydar code © 2023, The University of Warwick”
#
# c. Original or modified redistributed versions should retain existing copyright notices and cannot be sublicensed or conveyed under any other license terms.
#
# Commercial reproduction, distribution, sublicense or transfer remains strictly prohibited without express written permission from the University. Contact Details For queries or clarifications regarding permissible use, contact Warwick Ventures (ventures@warwick.ac.uk)
