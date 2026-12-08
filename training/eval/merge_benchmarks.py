"""Merge the module benchmarks into the accuracy report the API serves.

Reads training/eval/benchmarks/{cxr14,fracatlas}.json and ct/eval/benchmarks/{cq500,luna16}.json (whichever exist)
and writes into accuracy.json:
  benchmarks.<name>    compact summary for the Accuracy page: headline, per-finding table, comparator, caveats
  engines.<eval_key>   gate_metrics per operating point, read by the registry's performance gates
                       (registry/models.yaml `eval_key`; the task's gate says which metrics must pass)

No per-image data is read or written. Run after any benchmark changes:
    python training/eval/merge_benchmarks.py [--accuracy PATH]
"""
from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

RADAI = Path(__file__).resolve().parents[2]
SOURCES = {
    "cxr14": RADAI / "training/eval/benchmarks/cxr14.json",
    "fracatlas": RADAI / "training/eval/benchmarks/fracatlas.json",
    "cq500": RADAI / "ct/eval/benchmarks/cq500.json",
    "luna16": RADAI / "ct/eval/benchmarks/luna16.json",
}


def fa(auc, ci=None) -> str:
    """AUC with its 95% CI, for display."""
    if auc is None:
        return "–"
    return f"{auc:.3f}" + (f" ({ci[0]:.3f}–{ci[1]:.3f})" if ci else "")


def fp(v) -> str:
    return "–" if v is None else f"{100 * v:.1f}%"


def fp_ci(v, ci) -> str:
    return fp(v) + (f" ({100 * ci[0]:.1f}–{100 * ci[1]:.1f}%)" if v is not None and ci else "")


def ss(sens, spec) -> str:
    return "–" if sens is None or spec is None else f"{fp(sens)} / {fp(spec)}"


def cxr14(b: dict) -> tuple[dict, dict]:
    eng = b["engines"]
    labels = list(b["dataset"]["positives_per_label"])
    rows = []
    for lab in labels:
        row = {"finding": lab.replace("_", " "), "positives": b["dataset"]["positives_per_label"][lab]}
        for k, e in eng.items():
            pf = e["per_finding"].get(lab, {})
            row[k] = {"auc": pf.get("auc"), "auc_ci": pf.get("auc_ci"),
                      "proxy": b["mapping"].get(k, {}).get(lab, {}).get("kind") == "proxy"}
        rows.append(row)
    summary = {
        "module": "chest_xray", "title": "Chest X-ray findings (qXR class)", "benchmark": b["benchmark"],
        "dataset": {"name": "NIH ChestX-ray14 official test split", "n": b["dataset"]["evaluated_images"],
                    "patients": b["dataset"]["evaluated_patients"],
                    "note": b["dataset"]["subset"]["method"].split(";")[0]},
        "engines": {k: {"title": e["title"], "mean_auc": e["mean_auc_14"], "licence": e["licence"],
                        "training_data": e["training_data"],
                        "any_abnormality_auc": (e.get("any_abnormality") or {}).get("max_of_14_label_scores", {}).get("auc"),
                        "seconds_per_image": (e.get("timing") or {}).get("seconds_per_image_per_worker")}
                    for k, e in eng.items()},
        "headline": {"metric": "mean AUC over 14 findings", "careplix": "xraydar",
                     "value": eng["xraydar"]["mean_auc_14"]},
        "table": rows,
        "comparator": {"name": "Qure.ai qXR",
                       "published": "No CXR14 result published by Qure.ai; qXR peer-reviewed studies use private sets."},
        "caveats": b.get("caveats", []),
    }
    order = ["xraydar", "xrv_rn50", "xrv_dn121", "medsiglip"]
    cols = [k for k in order if k in eng] + [k for k in eng if k not in order]
    best = {lab: (b.get("best_engine_per_finding") or {}).get(lab, {}).get("engine") for lab in labels}
    summary["display"] = {
        "columns": ["Finding · positives"] + [eng[k]["title"].split(" (")[0] for k in cols],
        "rows": [[f"{row['finding']} · {row['positives']}"]
                 + [fa(row[k]["auc"]) + ("ᵖ" if row[k]["proxy"] else "") + (" ★" if best[lab] == k else "")
                    for k in cols] for lab, row in zip(labels, rows)]
                + [["Mean of 14"] + [f"{eng[k]['mean_auc_14']:.3f}" for k in cols]],
        "footnote": "AUC per finding; ★ best engine; ᵖ X-Raydar scored with its nearest finding (proxy). "
                    "TorchXRayVision models were trained on NIH data, so their numbers are optimistic; CXR14 is "
                    "external for X-Raydar.",
    }
    engines = {}
    for k, e in eng.items():
        key = {"xraydar": "xraydar_cxr14"}.get(k, f"{k}_cxr14")
        gm = {"test_auc": e["mean_auc_14"], "external_auc": e["mean_auc_14"] if k == "xraydar" else None}
        engines[key] = {"label": e["title"], "benchmark": "cxr14", "n": b["dataset"]["evaluated_images"],
                        "auc": e["mean_auc_14"],
                        "gate_metrics": {"standard": {m: v for m, v in gm.items() if v is not None}}}
    return summary, engines


def fracatlas(b: dict) -> tuple[dict, dict]:
    eng = b["engines"]
    engines, table = {}, []
    for k, e in eng.items():
        ops = e.get("operating_points") or {}
        std = next((v for n, v in ops.items() if n.startswith("standard")), {})
        hi = next((v for n, v in ops.items() if n.startswith("high_sensitivity")), {})
        table.append({"engine": k, "title": e.get("type", k), "auc": e.get("auc"), "auc_ci": e.get("auc_ci"),
                      "n": e.get("n"), "positives": e.get("positives"),
                      "standard": std, "high_sensitivity": hi, "by_body_part": e.get("by_body_part")})
        if not k.startswith("fracture_head_"):
            continue
        gm = {}
        for name, op in (("standard", std), ("high_sensitivity", hi)):
            if op:
                gm[name] = {"test_auc": e["auc"], "test_sensitivity": op["sensitivity"],
                            "test_specificity": op["specificity"]}
        engines[k] = {"label": f"CarePlix fracture head · {e.get('backbone', k)}", "benchmark": "fracatlas",
                      "n": e.get("n"), "positives": e.get("positives"), "auc": e.get("auc"),
                      "auc_ci": e.get("auc_ci"), "gate_metrics": gm}
    # the head the API serves (FRACTURE_HEAD): first by development out-of-fold AUC, so the choice is not made on
    # the test set the numbers are reported on
    ranking = (b.get("selected_for_api") or {}).get("dev_oof_auc_ranking") or []
    sel = f"fracture_head_{ranking[0]}" if ranking else (b.get("selected_for_api") or {}).get("engine")
    summary = {
        "module": "msk_xray", "title": "Bone X-ray fractures (qMSK class)", "benchmark": b["benchmark"],
        "dataset": {"name": b["dataset"]["name"], "n": b["dataset"]["split"]["n_test"],
                    "positives": b["dataset"]["split"]["test_fractured"], "note": "20% held-out test split"},
        "headline": {"metric": "AUC, held-out test", "careplix": sel,
                     "value": (eng.get(sel) or {}).get("auc") if sel else None},
        "table": table, "comparison": b.get("comparison_test"),
        "comparator": {"name": "Qure.ai qMSK",
                       "published": "No peer-reviewed or FDA accuracy figures found; NICE HTG739 (2025): research only.",
                       "detail": (b.get("competitor_published") or {}).get("Qure.ai qMSK")},
        "near_duplicate_check": b.get("near_duplicate_check"), "api_end_to_end": b.get("api_end_to_end"),
        "caveats": b.get("caveats", []),
    }
    summary["display"] = {
        "columns": ["Engine", "AUC (95% CI)", "Sens / spec · standard", "Sens / spec · high-sensitivity"],
        "rows": [[("★ " if t["engine"] == sel else "") + t["engine"].replace("fracture_", "").replace("_", " "),
                  fa(t["auc"], t["auc_ci"]), ss(t["standard"].get("sensitivity"), t["standard"].get("specificity")),
                  ss(t["high_sensitivity"].get("sensitivity"), t["high_sensitivity"].get("specificity"))]
                 for t in table],
        "footnote": f"FracAtlas held-out test split (n={summary['dataset']['n']}, {summary['dataset']['positives']} "
                    "fractured). ★ head the API uses. Qure qMSK has no published accuracy to compare against.",
    }
    return summary, engines


def cq500(b: dict) -> tuple[dict, dict]:
    rows = []
    for key, f in b["findings"].items():
        c, q = f.get("careplix"), f.get("qure_qer") or {}
        row = {"finding": f["finding"], "positives": f.get("positives"), "n": f.get("n"),
               "qure_qer": {k: q.get(k) for k in ("auc", "auc_ci", "sens", "spec", "n")}}
        if isinstance(c, dict):
            t = c.get("test") or {}
            row["careplix"] = {"auc": c.get("auc"), "auc_ci": c.get("auc_ci"), "n": c.get("n"),
                               "test_sens": t.get("sens"), "test_sens_ci": t.get("sens_ci"),
                               "test_spec": t.get("spec"), "test_spec_ci": t.get("spec_ci"),
                               "test_n": t.get("n"), "threshold": t.get("threshold")}
        else:
            row["careplix"] = None
            row["note"] = c
        rows.append(row)
    ich = b["findings"]["ICH"]["careplix"]
    gm = {op: {"external_auc": ich["auc"], "external_sensitivity": o["test_sens"], "external_specificity": o["test_spec"]}
          for op, o in (ich.get("operating_points") or {}).items()}
    engines = {"ich_ianpan_cq500": {
        "label": "CT head haemorrhage detector (ianpan) on CQ500", "benchmark": "cq500", "n": ich["n"],
        "positives": ich.get("positives"), "auc": ich["auc"], "auc_ci": ich.get("auc_ci"), "gate_metrics": gm}}
    summary = {
        "module": "head_ct", "title": "Head CT haemorrhage (qER class)", "benchmark": b["benchmark"],
        "dataset": {"name": "CQ500 (Qure.ai / CARING)", "n": b["dataset"]["studies_evaluated"],
                    "positives": ich.get("positives"), "licence": b["dataset"].get("licence"),
                    "note": f"{b['split']['test_studies']} test studies for sensitivity/specificity; "
                            f"thresholds set on {b['split']['dev_studies']} development studies"},
        "headline": {"metric": "AUC, any intracranial haemorrhage", "careplix": "ich-ianpan", "value": ich["auc"],
                     "comparator_value": b["findings"]["ICH"]["qure_qer"]["auc"]},
        "operating_point": b.get("operating_point"), "operating_points": b.get("operating_points"), "table": rows,
        "comparator": {"name": "Qure.ai qER", "published": b.get("qure_citation")},
        "timing": b.get("timing_per_scan"), "failed": b["dataset"].get("failed"),
        "caveats": b.get("caveats", []),
    }
    disp = []
    for row in rows:
        c, q = row["careplix"], row["qure_qer"]
        disp.append([f"{row['finding']} · {row['positives']}",
                     fa(c["auc"], c["auc_ci"]) if c else "no model yet", fa(q.get("auc"), q.get("auc_ci")),
                     ss(c["test_sens"], c["test_spec"]) if c else "–", ss(q.get("sens"), q.get("spec"))])
    summary["display"] = {
        "columns": ["Finding · positives", "CarePlix AUC", "Qure qER AUC", "CarePlix sens / spec",
                    "Qure qER sens / spec"],
        "rows": disp,
        "footnote": "Same CQ500 studies and 3-radiologist majority reference. CarePlix AUC on all evaluated studies; "
                    "sensitivity/specificity on the held-out two thirds at thresholds set on the other third. Qure's "
                    "figures are as published (Lancet 2018), with operating points chosen on CQ500 itself.",
    }
    return summary, engines


def luna16(b: dict) -> tuple[dict, dict]:
    g, r0 = b["gate"], b["results"]["subset0"]
    op = b.get("operating_point") or {}
    scan = (b.get("scan_level_nodule_present") or {}).get("subset0") or {}
    diam = op.get("diameter_estimate_vs_luna16") or {}
    q = (b.get("qure_published") or {}).get("qCT Lung v1.0") or {}
    sens = dict(zip(r0["fp_rates"], r0["sensitivity"]))
    ci = dict(zip(r0["fp_rates"], r0.get("sensitivity_ci95") or [None] * len(r0["fp_rates"])))
    engines = {"monai_nodule_luna16": {
        "label": "MONAI lung nodule detector on LUNA16 subset0", "benchmark": "luna16", "n": g["n_scans"],
        "positives": g["n_nodules"], "cpm": g["external_cpm"], "cpm_ci": g.get("external_cpm_ci95"),
        "gate_metrics": {"standard": {"external_cpm": g["external_cpm"],
                                      "external_sensitivity_at_1fp": g["external_sensitivity_at_1fp"]}}}}
    rows = [["CPM (mean sensitivity at 1/8-8 FP per scan)", fa(g["external_cpm"], g.get("external_cpm_ci95")), "not published"]]
    for rate in (0.25, 1, 4):
        rows.append([f"Sensitivity at {rate:g} false positive{'s' if rate != 1 else ''} per scan",
                     fp_ci(sens.get(rate), ci.get(rate)), "not published"])
    for band, v in (op.get("sensitivity_by_lung_rads_size_band_at_1fp") or {}).items():
        rows.append([f"Sensitivity at 1 FP/scan, nodules {band} (n={v['nodules']})", fp(v["sensitivity_at_threshold"]), "–"])
    if scan:
        rows.append(["Scan-level AUROC, any nodule", fa(scan.get("auroc"), scan.get("auroc_ci95")),
                     "0.912 (0.892–0.933) on 670 LDCT screening scans (different data)"])
    if diam:
        rows.append(["Diameter vs reference", f"MAE {diam.get('mae_mm')} mm, bias {diam.get('mean_bias_mm')} mm, "
                     f"r {diam.get('pearson_r')}", "bias -0.36 mm (different data)"])
    summary = {
        "module": "chest_ct", "title": "Chest CT lung nodules (qCT class)", "benchmark": b["benchmark"],
        "dataset": {"name": "LUNA16 subset0 (held out from the detector's training)", "n": g["n_scans"],
                    "positives": g["n_nodules"], "note": g.get("what_external_means")},
        "headline": {"metric": "CPM (FROC), held-out subset0", "careplix": "monai-lung-nodule",
                     "value": g["external_cpm"]},
        "operating_point": op.get("score_threshold_1fp"),
        "display": {"columns": ["Measure", "CarePlix", "Qure qCT Lung, as published"], "rows": rows,
                    "footnote": f"{g['n_nodules']} nodules in {g['n_scans']} scans; the flag threshold gives about 1 false "
                                "positive per scan. Qure publishes no LUNA16 or lesion-level FROC result (FDA K261517 "
                                "reports a scan-level AUROC on its own screening set), so the rows are not head-to-head."},
        "comparator": {"name": "Qure.ai qCT Lung", "published": q.get("source"), "detail": q},
        "end_to_end": b.get("end_to_end_sanity"), "timing": b.get("timing_cpu"),
        "caveats": b.get("caveats", []),
    }
    return summary, engines


ADAPTERS = {"cxr14": cxr14, "fracatlas": fracatlas, "cq500": cq500, "luna16": luna16}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--accuracy", type=Path, default=RADAI / "training/eval/accuracy.json")
    a = ap.parse_args()
    acc = json.loads(a.accuracy.read_text())
    acc.setdefault("benchmarks", {})
    for name, path in SOURCES.items():
        if not path.exists():
            print(f"{name}: no benchmark yet ({path.relative_to(RADAI)})")
            continue
        summary, engines = ADAPTERS[name](json.loads(path.read_text()))
        summary["source_file"] = str(path.relative_to(RADAI))
        acc["benchmarks"][name] = summary
        acc["engines"].update(engines)
        print(f"{name}: merged ({', '.join(engines) or 'no gated engines'})")
    acc["benchmarks_merged_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    a.accuracy.write_text(json.dumps(acc, indent=1) + "\n")


if __name__ == "__main__":
    main()
