# CarePlix Lung: product definition

Working name. "RadAI" collides with Rad AI Inc. (US radiology reporting, $525M valuation), so the product needs a
cleared name before anything goes outside CarePlix. Code keeps the `radai` package name until then.

As of 2026-12-08. Research prototype; not a medical device.

> **Scope decision, 10 December 2026.** Phase 1 is a reading tool for radiologists: AI triage of chest X-ray,
> head CT, chest CT and bone X-ray, then read, report, sign, communicate and follow up. The community screen
> (a phone check of symptoms and coughs, step 1 below) confused early users, so it is **parked for Phase 2**. Its
> code stays and is switched off: the API answers 404 on `/api/screenings` unless `FEATURES=screening`, and the
> web app hides it unless built with `NEXT_PUBLIC_FEATURE_SCREENING=1`. The radiologist journeys are in `docs/UX.md`.

## One line

**Phase 1: radiologists read the most urgent studies first, with AI triage, a draft written from verified findings
only, and their signature on every result.**

Phase 2 vision: find TB in the community without a radiologist: phone first, X-ray when needed, a clinician signs
every result.

## Why this wins

X-ray AI is a solved, crowded, price-capped market. Qure.ai (qXR), Lunit and CAD4TB sit on the Global Fund list,
and the July 2026 Unitaid/CHAI deal fixed X-ray AI at about $2,500–2,850 per X-ray unit per year. In community
screening with sputum-test reference, all of them land at AUC 0.77–0.82. Beating them on X-ray AUC alone is a
multi-year fight with no price upside.

The money and the missed patients are elsewhere:

1. **Before the X-ray (Phase 2).** Most screening points have no X-ray machine. A 60-second phone check (symptoms, risk
   factors, five coughs analysed by Google HeAR) decides who needs one. WHO's 2026 guideline group is reviewing
   AI cough analysers for the first time.
2. **After the X-ray.** X-ray AI flags old, healed TB as positive, wasting a sputum test each time. Separating
   active from old TB raises specificity, the number programmes pay for.
3. **Around the result.** A clinician-signed report (MedGemma drafts from verified findings), a referral that
   closes when the sputum result comes back, and a programme dashboard measured in cost per TB case found.

Qure covers the middle step very well and the steps around it only in hospitals (qTrack). We cover the whole
funnel, in the community, and are judged on cases found, not AUC.

## Who it serves

| Person | Where | Job to be done | Phase |
|---|---|---|---|
| Reporting radiologist | Reading room or remote | Read urgent studies first, judge each AI output, sign, pass on critical results | 1 |
| Emergency or referring physician | ED, ward, clinic | Hear about a critical result within minutes; get a signed report | 1 |
| Radiographer / X-ray technician | Scanner room, PHC, handheld X-ray | Get studies in (PACS or upload) and see they arrived | 1 |
| Clinical quality lead | Office | Trust the models: accuracy on unseen data, reader agreement, audit | 1 |
| Community health worker (ASHA) | Doorstep, village camp | Decide in a minute who should get an X-ray | 2 |
| Programme manager | District, state | See yield, tests per case, cost per case and drift by site | 2 |

## The product: four steps, one record

| Step | Input | Models | Output |
|---|---|---|---|
| **1. Screen** (phone, 60 s) **Phase 2, parked** | Consent, age/sex, WHO four symptoms, risk factors, five solicited coughs; or the patient answers aloud in their language | Gemini (speech to symptom form), HeAR + CarePlix cough head, WHO symptom rule | X-ray recommended / not needed now / retake cough |
| **2. Read** (X-ray, under 30 s warm) | Chest X-ray from any DR, CR or handheld unit | Quality gate, CarePlix TB heads on RAD-DINO / MedSigLIP, TorchXRayVision findings, Gemini second read | Sputum test recommended / TB unlikely / clinician review; evidence map |
| **3. Review** (radiologist) | Image, evidence map, earlier studies of the patient | MedGemma 2 drafts from verified findings only; unsupported-statement check; the reader agrees or disagrees with each AI output | Signed report (final; addenda after), critical result communicated, follow-up recommended |
| **4. Track** (programme) | Sputum (Xpert/TrueNat) result, treatment start | CarePlix Engine monitoring | Referral closed; yield, cost per case, per-site calibration, drift |

The **CarePlix Engine** sits under all four: every model passes a licence gate and a performance gate before it
may influence a decision, thresholds are calibrated per site, disagreements escalate to a clinician, and every
output is traceable to model versions and input hashes.

## World-class bar (definition of done)

| Dimension | Bar | How it is measured |
|---|---|---|
| Accuracy | Whole funnel ≥ 90% sensitivity, ≥ 70% specificity vs sputum test (WHO triage TPP); stretch 95/80 | Pre-registered prospective study, independent site, head-to-head with qXR on the same people |
| Programme value | Lower cost per TB case found than X-ray-only screening | Sputum tests per case found, X-rays avoided, cost per case |
| Speed | Phone screen ≤ 60 s; X-ray read ≤ 30 s warm | Product telemetry |
| Reach | Low-cost Android, intermittent network; Hindi, Bengali, English first | Field pilot |
| Safety | No automated decisions; clinician signs every result; every model gated | Engine gates, audit trail |
| Trust | Calibrated per site; drift alarms; published accuracy with CIs | Engine monitoring, accuracy report |

## Model portfolio

| Model | Role | Status today |
|---|---|---|
| CarePlix TB head on RAD-DINO | Primary X-ray TB score | Passes performance gate (test AUC 0.977, new hospital 0.955); licence conflicting, testing only |
| CarePlix TB head on MedSigLIP | Licence-clean X-ray TB score | AUC 0.983; misses held-out sensitivity by one case |
| Google HeAR | Cough embeddings | Weights gated: CarePlix must accept HAI-DEF terms on Hugging Face |
| CarePlix cough head on HeAR | Cough TB score | Needs the CODA TB cough data (Synapse) |
| Gemini 3.8 Flash | Speech to symptom form; independent X-ray read; image quality | Live |
| MedGemma 2 (26B, E4B) | Report drafting from verified findings | Live; cannot screen for TB (AUC ~0.50) |
| TorchXRayVision | 18 findings, saliency fallback | Live; licence unverified |
| X-Raydar | 37 chest X-ray findings + urgency (qXR class) | Live, escalate-only; CXR14 mean AUC 0.791; academic licence |
| CT head haemorrhage detector (ianpan) | Head CT bleeds (qER class) | Live; CQ500 AUC 0.982 vs qER 0.942; passes performance gate |
| MONAI nodules, Sybil, AI-CAC, LAA-950 | Chest CT (qCT class) | Live in radai-ct; LUNA16 CPM 0.920, 92.9% sensitivity at 1 FP/scan; passes gate |
| CarePlix fracture head on MedSigLIP + YOLOv8 boxes | Bone X-ray (qMSK class) | Live, escalate-only; FracAtlas AUC 0.927, specificity below gate |

## Expansion (after TB is proven)

1. Lung nodules on the same X-ray (lung cancer early warning).
2. COPD and asthma from cough and breath sounds (HeAR).
3. Childhood pneumonia and TB (no WHO-endorsed X-ray AI exists for under-15s).

Update 2026-12-08: at the product owner's direction, head CT, fractures and chest CT (nodules, risk, coronary
calcium, emphysema) were built as well, for non-profit testing, so CarePlix matches Qure's whole catalogue. Each is
benchmarked against Qure's published numbers where they exist (Accuracy page). Lung screening stays the wedge;
the new modules widen the hospital offer and feed the same Track follow-ups.

## Evidence and regulatory path

1. Data partnerships with 3–5 TB programmes and NGOs: X-ray + cough + sputum result per person, commercial rights.
2. Fine-tune licence-clean backbones (MedSigLIP, HeAR) on partner data; learn the fused triage score.
3. Pre-registered prospective study with qXR running on the same people.
4. CDSCO (India) SaMD, then CE, then WHO and Global Fund listing. FDA last.
