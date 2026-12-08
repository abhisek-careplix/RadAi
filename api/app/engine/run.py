"""CarePlix Engine: one study in, one traceable decision out.

1. Backbones run once (MedSigLIP, RAD-DINO, TorchXRayVision) - shared by every head that needs them.
2. Each task is routed to the best gate-passing model (registry); other capable models run as shadows.
3. Independent reader (Gemini) checks image quality and gives a second opinion.
4. Decision layer: quality gate, uncertainty band, disagreement escalation, triage.
5. MedGemma drafts the report from the verified findings only; unsupported statements are flagged.
6. Every step is recorded in an audit trace (model, version, gate status, timing, input hash).
"""
from __future__ import annotations

import hashlib
import time
import traceback
from datetime import UTC, datetime
from typing import Any, Callable

import numpy as np
from PIL import Image

from ..config import get_settings
from ..models import GPU_LOCK
from . import decide, registry

HEADS = {"tb-head-medsiglip": "medsiglip", "tb-head-raddino": "raddino", "tb-head-xrv": "xrv"}
BACKBONE_IDS = {"medsiglip": "medsiglip", "raddino": "rad-dino", "xrv": "torchxrayvision"}


def _err(e: Exception) -> str:
    msg = str(e).splitlines()[0][:240] if str(e) else ""
    if any(k in msg.lower() for k in ("gated", "401", "403", "restricted")):
        msg = "Model access denied: accept the model terms on Hugging Face and run `hf auth login`"
    return f"{type(e).__name__}: {msg}" if msg else type(e).__name__


def available_models() -> set[str]:
    s = get_settings()
    on = s.enabled
    out = {BACKBONE_IDS[k] for k in BACKBONE_IDS if k in on}
    if "tb" in on:
        for mid, bb in HEADS.items():
            p = registry.artifact_path(mid)
            if bb in on and p is not None and p.exists():
                out.add(mid)
    if "xraydar" in on:
        out.add("x-raydar")
    if "gemini" in on:
        out.add("gemini")
    if "medgemma" in on:
        out.add("medgemma-2-26b" if "26b" in s.medgemma_model.lower() else "medgemma-2-e4b")
    return out


def analyze(im: Image.Image) -> tuple[dict, dict[str, Image.Image]]:
    s = get_settings()
    reg = registry.registry()
    avail = available_models()
    started = time.monotonic()
    trace: dict[str, Any] = {
        "engine_version": reg["engine"]["version"], "mode": s.engine_mode,
        "registry_digest": registry.registry_digest(),
        "image_sha256": hashlib.sha256(im.tobytes()).hexdigest(),
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"), "steps": [],
    }
    engines: dict[str, dict] = {}
    images: dict[str, Image.Image] = {}
    out: dict[str, Any] = {}

    def step(model: str, task: str, role: str, fn: Callable[[], Any]) -> Any:
        t = time.monotonic()
        try:
            val = fn()
            st = {"state": "completed", "seconds": round(time.monotonic() - t, 2)}
        except Exception as e:  # noqa: BLE001 - recorded, never replaced by a fake result
            traceback.print_exc()
            val, st = None, {"state": "failed", "detail": _err(e), "seconds": round(time.monotonic() - t, 2)}
        engines[model] = {**engines.get(model, {}), **st, "role": role, "task": task}
        trace["steps"].append({"model": model, "task": task, "role": role, **st})
        return val

    # 1. Backbones ---------------------------------------------------------------------------------------
    feats: dict[str, Any] = {}
    with GPU_LOCK:
        if "medsiglip" in avail:
            from ..models import medsiglip

            r = step("medsiglip", "embedding", "backbone", lambda: medsiglip.analyze(im))
            if r is not None:
                feats["medsiglip"], out["zero_shot"] = r
        if "rad-dino" in avail:
            from ..models import raddino

            r = step("rad-dino", "embedding", "backbone", lambda: raddino.embed(im))
            if r is not None:
                feats["raddino"] = r
        if "torchxrayvision" in avail:
            from ..models import tb, xrv

            r = step("torchxrayvision", "findings", "backbone", lambda: xrv.run(im, cam_for=1))
            if r is not None:
                feats["xrv"] = np.concatenate([r["features"], tb.xrv_score_vector(r["findings"])])
                out["xrv"] = r
        if "x-raydar" in avail:
            from ..models import xraydar

            r = step("x-raydar", "findings", "primary", lambda: xraydar.analyze(im))
            if r is not None:
                out["xraydar"] = r

        # 2. TB heads ------------------------------------------------------------------------------------
        from ..models import tb

        op = reg["tasks"]["tb_screen"].get("operating_point", "standard")
        tb_out: dict[str, dict] = {}
        for mid, bb in HEADS.items():
            if mid in avail and bb in feats:
                r = step(mid, "tb_screen", "candidate",
                         lambda mid=mid, bb=bb: tb.predict(registry.artifact_path(mid), feats[bb], op))
                if r is not None:
                    tb_out[mid] = r
        primary, shadows = registry.route("tb_screen", set(tb_out))
        tb_primary = None
        if primary:
            tb_primary = {**tb_out[primary.model], "model": primary.model, "name": primary.name,
                          "validated": primary.status == "production",
                          "gates": primary.as_dict()}
            engines[primary.model]["role"] = "primary"
        shadow_tb = []
        for a in shadows:
            engines[a.model]["role"] = "shadow"
            shadow_tb.append({**tb_out[a.model], "model": a.model, "name": a.name, "status": a.status,
                              "gates": a.as_dict()})

        # 3. Localisation from the primary TB head (TB-specific evidence map) --------------------------
        from ..models import saliency

        regions: list[dict] = []
        if tb_primary and HEADS[tb_primary["model"]] in ("raddino", "medsiglip"):
            r = step("localize:" + tb_primary["model"], "localize", "primary",
                     lambda: tb.saliency(registry.artifact_path(tb_primary["model"]), HEADS[tb_primary["model"]], im))
            if r is not None:
                cam, crop = r
                images["heatmap"] = saliency.heatmap_png(cam, crop, im.size)
                images["overlay"] = saliency.overlay(im, cam, crop)
                regions = saliency.regions(cam, crop, im.size, "TB model evidence")
                out["heatmap_source"] = f"{tb_primary['name']} (token Grad-CAM)"
        elif "xrv" in out and out["xrv"]["cams"]:
            c = out["xrv"]["cams"][0]
            x0, y0, side, _ = out["xrv"]["crop"]
            images["heatmap"] = saliency.heatmap_png(c["cam"], (x0, y0, side, side), im.size)
            images["overlay"] = saliency.overlay(im, c["cam"], (x0, y0, side, side))
            regions = saliency.regions(c["cam"], (x0, y0, side, side), im.size, f"XRV attention · {c['finding']}")
            out["heatmap_source"] = f"TorchXRayVision Grad-CAM for {c['finding']} (shadow, unvalidated)"

    # 4. Independent reader: quality + second opinion ------------------------------------------------------
    second = None
    if "gemini" in avail:
        from ..models import gemini

        second = step("gemini", "quality+second_opinion", "independent", lambda: gemini.independent_read(im))

    # 5. Decisions --------------------------------------------------------------------------------------------
    band = float(reg["tasks"]["tb_screen"].get("indeterminate_band", 0.0))
    quality = decide.quality_gate(second)
    tb_call = decide.tb_decision(tb_primary, band)
    disagree = decide.disagreements(tb_call, second, shadow_tb)
    gate_note = ""
    if tb_primary and not tb_primary["validated"]:
        g = tb_primary["gates"]
        gate_note = ("Non-commercial testing: TB model passed the performance gate; licence not cleared for "
                     "commercial use" if g["performance_gate"]["passed"]
                     else "Non-commercial testing: TB model has not passed the performance gate")
    tri = decide.triage(quality, tb_call, disagree, bool(tb_primary and tb_primary["validated"]), gate_note)
    findings = xraydar_findings(out.get("xraydar"))
    if quality["status"] != "reject":
        tri = decide.escalate_for_findings(tri, findings)

    observations = []
    for f in (out.get("zero_shot") or []):
        observations.append({**f, "validated": False, "model": "medsiglip"})
    for f in (out.get("xrv", {}).get("findings") or [])[:10]:
        observations.append({"name": f["name"].replace("_", " "), "score": f["score"], "source": "TorchXRayVision",
                             "validated": False, "model": "torchxrayvision"})

    # 6. Report from verified findings only -------------------------------------------------------------------
    zones = sorted({r["zone"] for r in regions}) if tb_call["call"] in ("positive", "indeterminate") else []
    verified = {
        "image": {"projection": (second or {}).get("projection", "not checked"),
                  "quality": (second or {}).get("image_quality", "not checked"),
                  "quality_notes": (second or {}).get("quality_notes", ""),
                  "quality_source": "independent reader (advisory)" if second else "none"},
        "tb_screening": {"result": tb_call["call"],
                         "model": tb_primary["name"] if tb_primary else None,
                         "validated_for_clinical_use": bool(tb_primary and tb_primary["validated"]),
                         "evidence_location": zones},
        "other_findings": ([{"name": f["name"], "score": round(f["score"], 2), "model": "X-Raydar",
                             "validated_for_clinical_use": f["validated"]} for f in findings if f["flag"]]
                           or ("none flagged by X-Raydar (37 findings checked)" if findings else
                               "none verified (no findings model ran)")),
    }
    verified_concepts = {"tuberculosis", "opacity"} if tb_call["call"] in ("positive", "indeterminate") else set()
    verified_concepts |= decide.concepts_of([f["name"] for f in findings if f["flag"]])
    report_parts, unsupported = None, []
    mg = next((m for m in ("medgemma-2-26b", "medgemma-2-e4b") if m in avail), None)
    if mg and quality["status"] != "reject":
        from ..models import medgemma

        report_parts = step(mg, "report", "primary", lambda: medgemma.draft_from_verified(im, verified))
        if report_parts:
            unsupported = decide.unsupported_statements(
                " ".join([report_parts["findings"], report_parts["impression"], report_parts["patient_summary"]]),
                verified_concepts)

    report = compose(verified, tb_call, quality, report_parts, unsupported, tb_primary, trace)
    trace["finished_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    trace["seconds"] = round(time.monotonic() - started, 2)
    trace["models"] = {m: {"name": reg["models"].get(m, {}).get("name", m),
                           "checkpoint": reg["models"].get(m, {}).get("checkpoint", ""),
                           "version": (tb_out.get(m) or {}).get("version", "")} for m in engines if ":" not in m}

    result = {
        # HAI-DEF conditions (MedSigLIP / MedGemma): decision support only, a clinician makes every decision.
        "decision_support_only": True, "clinician_review_required": True,
        "validated_for_clinical_use": bool(tb_primary and tb_primary["validated"]),
        "mode": s.engine_mode, "engine_version": reg["engine"]["version"],
        "image": {"width": im.width, "height": im.height},
        "quality": quality, "second_opinion": second,
        "tb": tb_primary and {**tb_primary, **tb_call, "flag": tb_call["call"] == "positive"},
        "tb_shadow": shadow_tb, "disagreements": disagree, "triage": tri,
        "regions": regions, "heatmap_source": out.get("heatmap_source"),
        "observations": observations, "findings": findings,
        "xraydar_urgency": (out.get("xraydar") or {}).get("urgency"), "verified": verified,
        "report_parts": report_parts, "unsupported": unsupported, "report": report,
        "engines": engines, "audit": trace,
    }
    return result, images


def xraydar_findings(r: dict | None) -> list[dict]:
    """X-Raydar's 37 findings with the official 0.5 threshold and urgency level, labelled with the findings gate."""
    if not r:
        return []
    from ..models import xraydar
    from .multi import gate_status

    g = gate_status("x-raydar", "findings")
    out = []
    for f in r["findings"]:
        level = xraydar.URGENCY_LEVEL[xraydar.FINDINGS.index(f["name"]) + 1]
        out.append({"name": f["name"], "score": f["score"], "threshold": xraydar.THRESHOLD,
                    "flag": f["score"] > xraydar.THRESHOLD, "urgency": xraydar.URGENCY_TEXT[level],
                    "model": "x-raydar", "validated": g["validated"], "gates": g})
    return out


def compose(verified, tb_call, quality, parts, unsupported, tb_primary, trace) -> str:
    img = verified["image"]
    if img["quality_source"] == "none":
        technique = "TECHNIQUE: Frontal chest radiograph assumed; projection and image quality not checked by AI."
    else:
        technique = (f"TECHNIQUE: {img['projection']} chest radiograph; quality {img['quality']}"
                     + (f" ({img['quality_notes']})" if img["quality_notes"] else "") + ".")
    lines = ["CAREPLIX RADAI · AI-ASSISTED DRAFT · REQUIRES RADIOLOGIST REVIEW", "", technique, ""]
    if parts:
        lines += ["FINDINGS:", parts["findings"], "", "IMPRESSION:", parts["impression"]]
    else:
        lines += ["FINDINGS:", "[Report model unavailable; radiologist to dictate.]", "",
                  "IMPRESSION:", f"TB screening: {tb_call['call']}."]
    if quality["status"] == "reject":
        lines += ["", f"IMAGE NOT SUITABLE FOR AI TRIAGE: {quality['reason']}"]
    if unsupported:
        lines += ["", "ENGINE CHECK: the draft contains statements not backed by verified findings:"]
        lines += [f"  - [{u['concept']}] {u['sentence']}" for u in unsupported]
    if tb_primary:
        g = tb_primary.get("gates") or {}
        perf = (g.get("performance_gate") or {}).get("passed")
        lic = (g.get("licence_gate") or {}).get("passed")
        gates = ("passed CarePlix licence and performance gates" if tb_primary["validated"] else
                 f"performance gate {'passed' if perf else 'NOT passed'}; licence gate "
                 f"{'passed' if lic else 'NOT passed (non-commercial testing only)'}")
        lines += ["", f"TB model: {tb_primary['name']} ({tb_primary['version']}), score {tb_call.get('score', 0):.2f}, "
                      f"threshold {tb_call.get('threshold', 0):.2f} ({tb_call.get('operating_point')}); {gates}."]
    lines += [f"Engine {trace['engine_version']} · mode {trace['mode']} · registry {trace['registry_digest']}"]
    return "\n".join(lines)
