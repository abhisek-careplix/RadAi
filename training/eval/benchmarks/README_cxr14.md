# NIH ChestX-ray14 benchmark (`cxr14.json`)

Per-finding ROC AUC of every chest X-ray multi-finding engine on the **official NIH ChestX-ray14 test split**,
produced by `training/eval/eval_cxr14.py`. Research benchmark only, not for clinical use.

## What is in `cxr14.json`

- `engines.<engine>.per_finding.<label>`: `auc`, `auc_ci` (95% stratified bootstrap, 2,000 resamples,
  `training/metrics.auc_ci`), `n`, `positives`; `mean_auc_14`; `any_abnormality`; `timing`; source, licence and
  training data of the model.
- `mapping.<engine>`: which engine output(s) score each CXR14 label (`direct` or `proxy`; MedSigLIP: the prompt
  pair and whether the product uses it).
- `best_engine_per_finding`, `dataset` (citation, subset method and seed, positives per label), `metric`,
  `environment`, `caveats`.

Per-image scores are not in the repo: `gs://careplix-labs-radai-models/artifacts/benchmarks/cxr14_predictions.csv`.

## Results (6,000-image stratified subset, seed 0; AUC with 95% CI)

Mean AUC over the 14 labels: X-Raydar 0.791, XRV resnet50-res512-all 0.818, XRV densenet121-res224-all 0.728.
"Any abnormality" AUC: 0.729, 0.737, 0.705. Per-label AUCs, CIs, sensitivity/specificity at 0.5 and timing are in
`cxr14.json`. MedSigLIP was still running when this file was written (`engines_not_scored`); to add it once its
cache is complete, rerun with `--report-only --engines xraydar,xrv_dn121,xrv_rn50,medsiglip`.

## Read before quoting a number

- **TorchXRayVision models were trained on NIH ChestX-ray14** with XRV's own random split, not the official one,
  so official test images may have been training images. Their AUCs here are optimistic.
- **X-Raydar was trained only on UK NHS data**: CXR14 is external for it. Seven CXR14 labels have no X-Raydar
  equivalent and are scored with the nearest X-Raydar finding (`proxy` in `mapping`), which disadvantages it there.
- **MedSigLIP is zero-shot**; 8 of the 14 prompt pairs are benchmark-only (the product has 8 prompts in total).
- **CXR14 labels were mined from reports with NLP** and are noisy, especially Infiltration, Pneumonia and
  Pleural_Thickening. AUC here is agreement with those labels.
- A **stratified 6,000-image subset** of the 25,596 test images was used (CPU-only VM); Hernia has few positives in
  it, so its CI is wide. Overlapping CIs mean a ranking is not established.

## Re-running (on the `radai-dev` VM)

```sh
# data: Data_Entry_2017_v2020.csv + test_list.txt (NIH Box folder) and the test PNGs from the 12 NIH tarballs
. ~/work/cxr/.venv/bin/activate
export DEVICE=cpu HF_HUB_OFFLINE=1 XRAYDAR_ID=~/work/cxr/models/xraydar-cv MEDSIGLIP_ID=~/work/cxr/models/medsiglip-448
python training/eval/eval_cxr14.py --nih-dir ~/work/cxr/data/nih --images-dir ~/work/cxr/data/nih/extract/images \
    --engines xrv_dn121,xrv_rn50,xraydar,medsiglip --subset 6000 --seed 0 --cache-dir ~/work/cxr/cache \
    --out training/eval/benchmarks/cxr14.json --predictions ~/work/cxr/out/cxr14_predictions.csv
```

Model outputs are cached per engine, so a stopped run resumes; `--report-only` rebuilds the JSON from the cache.
Weights: X-Raydar in `gs://careplix-labs-radai-models/plain/xraydar-cv/` (with its licence), MedSigLIP in
`.../plain/medsiglip-448/`, XRV downloaded by `torchxrayvision`.

Dataset: Wang X, Peng Y, Lu L, Lu Z, Bagheri M, Summers RM. ChestX-ray8: Hospital-scale Chest X-ray Database and
Benchmarks on Weakly-Supervised Classification and Localization of Common Thorax Diseases. IEEE CVPR 2017.
