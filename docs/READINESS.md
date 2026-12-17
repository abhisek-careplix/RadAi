# Market and demo readiness review, 10 December 2026

A head-of-product review of RadAI as a radiologist reading tool. It covers the market, every flow, and whether
the results on screen are right. Community screening is parked for Phase 2 and is out of scope.

## Verdict

**Ready to demo to pilot and research partners. Not yet ready to sell against cleared products.**

- **What holds up:** the whole reading loop works end to end in one tool. It runs triage, reading, judging the
  AI, drafting, signing and addenda, the critical-result log, follow-up tracking and reader agreement. The
  headline numbers hold up in a room:
  - head CT bleed AUC 0.982 on CQ500, against 0.942 published for Qure.ai qER;
  - TB AUC 0.977 on held-out images and 0.955 at an unseen site (RAD-DINO head);
  - lung nodule CPM 0.920 on LUNA16.
- **What a buyer will still miss:**
  - AI flags in their own PACS or RIS worklist;
  - push alerts for a bleed;
  - nodule growth against the prior study;
  - a cleared chest X-ray findings model;
  - any regulatory clearance.

  Those are roadmap items, not demo bugs. Say them plainly in a demo.

## The market in one table

Table stakes come from the leaders' current products: Qure.ai, Lunit, Harrison.ai/Annalise, Aidoc,
Gleamer/DeepHealth, Oxipit/Sectra, Rad AI and PowerScribe. Sources are in the product notes.

| A buyer expects | Leaders | RadAI today |
|---|---|---|
| AI flags in their own PACS/RIS worklist | All; Annalise's AI-priority column never lowers a priority | **Partial.** Own worklist; studies arrive by DICOM into Orthanc and the evidence map is written back as a series. No RIS/HL7 feed, no DICOM SR. |
| Boxes or heatmaps with a confidence level, in about 20 s | All | **Have.** Chest X-ray: evidence map, regions and scores in about 30 s. CT: nodule boxes on their slices. |
| Broad chest X-ray coverage plus TB | 11 to 124 findings | **Partial.** TB passed its performance gate. X-Raydar's 37 findings are research-only. |
| A "normal" flag with a known NPV, and a normal report | Lunit, Oxipit (autonomous normals) | **Partial.** "Routine" group and normal templates. No validated normal triage or NPV. |
| Bleed triage with a mobile alert | Aidoc, Qure | **Partial.** Bleeds go to the top of the worklist as time-critical, and the critical-result log works. No push alert. |
| Nodule size, growth against the prior, doubling time, Brock, Lung-RADS | Qure qCT | **Partial.** Diameter, lobe, size band, slice, Sybil 1–6 year risk, prior studies side by side. No volume, growth or Lung-RADS category. |
| Fracture boxes, definite or doubtful | Gleamer | **Partial.** Fracture score and evidence map; the model is research-only. |
| Editable draft report from the AI findings | Gleamer, Oxipit, Rad AI, PowerScribe | **Have.** MedGemma draft from verified findings, normal templates, sign, addenda, PDF. |
| Accept or reject each AI output; analytics | Annalise, Gleamer | **Have.** Agree or disagree with a note; reader agreement on Accuracy. No "add a missed finding" yet. |
| Clearance per indication; on-prem gateway; DICOM SC/SR, HL7/FHIR | All cleared vendors | **Gap.** Research prototype; licences await legal sign-off. |

**What we can say that the leaders cannot:**
- **One tool for the whole loop.** Leaders stitch it across products, for example Aidoc plus PowerScribe
  Critical Results plus Rad AI Continuity. RadAI does triage, reading, judging the AI, reporting, the
  critical-result log and follow-up together.
- **Open evidence.**
  - Every module is measured on data it never saw, with confidence intervals, beside the competitor's
    published figure.
  - Every model's licence and gate status is visible.
  - An independent reader can only raise a priority, never lower it.
- **TB for low- and middle-income settings.** The leaders' TB pitch rests on WHO's 2021 recommendation;
  our TB model passed its performance gate, with AUC 0.955 at a site it never saw.
- **Price anchors to beat:** about $6 per scan per algorithm (Aidoc on AWS) and about £1 per scan (NICE's
  fracture model).

## Every flow, checked

**R1 Get studies in**
- Before: worked.
- Found in review:
  - A nuclear medicine bone scan was read as a chest X-ray.
  - Bone X-rays imported as images were tagged CHEST.
- Fixed today:
  - Studies no module reads (NM, MR, US, PET, mammography, abdominal CT…) are refused with the reason. From
    PACS they are stored but not analysed.
  - Imported images are tagged with the right body part.
- Found while re-running old studies: eight queued analyses took every request slot on the API, and the worklist
  answered "429 no instance available" for about ten minutes. A batch import mid-demo would have locked readers out.
- Fixed today: at most two queued analyses hold a request slot at once; they still run one after another, so
  throughput is unchanged and readers always have slots.

**R2 Triage the worklist**
- Found in review: priority was binary. A brain bleed, a TB flag and a 4 mm nodule were all just "Review
  first", 9 of 12 unread studies.
- Fixed today: a gate-cleared, time-critical finding (bleed, pneumothorax) puts the study at the top with a
  "Time-critical" label, and "Next study" follows the same order. Research-only models can raise a priority,
  never make a study time-critical.

**R3 Read the study**
- Found in review: the CT viewer showed one fixed slice; nodules and bleeds could not be shown on the image.
- Fixed today:
  - CT is a stack: wheel or ↑/↓ moves through slices, and a slider works too.
  - Windows: lung, soft tissue and bone for chest; brain, subdural and bone for head.
  - "Show on slice n" on each finding, and the slices worth seeing are clickable.
  - Each nodule is boxed on its slices.
  - A CT opens on the slice the AI ranked first, not on an arbitrary one.

- Found after review (12 December): "Open in OHIF" did nothing on the hosted site. Two faults: every app link went
  through the Next.js router, which fetched the viewer as an app page (`?_rsc=`) instead of opening it; and OHIF's
  router expected `/ohif/` while readers reach it at `/orthanc/ohif/`, so it never asked for the images.
- Fixed: only the app's own pages use the router (the viewer, API files and other sites are plain links), and
  Orthanc runs with `OHIF.RouterBasename` = `/orthanc/ohif/` (in deploy.sh).

**R4 Judge the AI**
- Before: worked.
- Found in review: the reasons mixed findings with licence and gate notes.
- Fixed today: reasons now list only what the AI saw; model status is one line under them.

**R5 Report and sign**
- Before: worked.
- Found in review:
  - The chest X-ray draft stated research-only findings as fact ("There is evidence of pneumothorax…").
  - The head CT draft named 4 bleed types on one scan (epidural at 0.15).
  - CT slice numbers in findings counted from 0, and the viewer counts from 1.
  - Chest CT: the largest "lung nodule" (12.4 mm, the one that set the study's size band) was a skin lesion
    outside the ribs. The nodule detector was never checked against the lung mask.
- Fixed today:
  - The chest X-ray draft now says "flagged by the findings model (research-only)".
  - Bleed types are named only at even odds or above, and only when a bleed is flagged. Triage keeps the
    high-sensitivity any-bleed threshold. On the demo head CT the draft now names subdural, intraparenchymal and
    subarachnoid, and not epidural.
  - Slice numbers count from 1 everywhere.
  - A nodule candidate with no lung within its radius plus 5 mm is left out and counted in the model detail.
    Juxtapleural nodules stay.
  - The eight unsigned studies with stale or overstated drafts were re-run on engine 0.6.0. The two signed
    reports were left as they are: they are the audit record.

**R6 Critical result**
- Before: worked.
- Found in review: nothing new.

**R7 Follow up**
- Before: worked.
- Found in review: nothing new.

**R8 Trust the models**
- Before: worked.
- Found in review: X-Raydar's "Object" finding meant nothing to a reader.
- Fixed today: it is shown as "Foreign object or device".

## Customer view and model information (17 December)

- **One switch, two audiences.** `AUDIENCE=customer|internal` per deployment (the hosted demo defaults to customer).
  A CarePlix account can flip the "Customer view" switch in the top bar; any other account always reads as a customer.
- **Customers** see clinical wording only, from models that passed the performance gate:
  - research outputs never set the priority or feed the draft;
  - no model, dataset, vendor, gate or operating point appears on any screen, in any API response, in the
    activity log or in the report;
  - Accuracy and Model registry are replaced by "About the AI": intended use, measured performance and limits for
    each product.
- **The CarePlix team** gets every model detail in one place:
  - the AI details tab on every study (model, version, operating point, gates and why, shadow models, unvalidated
    observations, the independent reader, the model panel, CT model notes, the engine trace);
  - the AI models menu (Accuracy, Model registry).
- **Report drafts are clinical text only** in both views. The model and engine provenance stays in the analysis and
  the audit trail, and the print footer mentions AI only when the signed text started from the AI draft.
- **Tests:** `api/tests/test_audience.py` checks every exam type against a denylist of model, dataset and vendor
  names; a browser scan of every screen in the customer view found none.

## Still weak: say it, or avoid it, in a demo

1. **Demo worklist content (being fixed).** The test studies (near-identical imports, a duplicate, single CT
   slices, a bone scan) are now removed from the worklist. "Remove from worklist" is a product feature: a reason is
   required, nothing is deleted, and the study can be restored. They are replaced by a curated set from held-out
   test data with reference reads: 10 NLM TB chest X-rays (real age, sex and clinical notes, including one patient
   with two real priors) and 3 CQ500 head CTs from the threshold test split (subdural only, intraparenchymal only,
   normal), plus the LUNA16 chest CT. The presenter's case sheet maps each case to its reference read. It stays
   in the organisation because the NLM terms require it.
2. **Chest X-ray findings are research-only, and they over-call.** On the portable AP test image X-Raydar flags
   eight findings at once, including pneumothorax and pneumomediastinum, which the independent reader does not
   see. The draft now labels them research flags. Don't demo that image; use a clean PA film.
3. **Bleed-type accuracy at 0.5, and the nodule lung filter, are not yet re-measured.** The 0.982 AUC is for "any bleed". Measure the types
   on CQ500, and re-run LUNA16 with the lung filter (it can only remove candidates outside the lungs), before
   quoting either.
4. **Nothing is cleared or licensed for commercial use.** Every screen says "research prototype". Keep it that
   way until legal signs off.
5. **OHIF needs the CarePlix sign-in.** Open it once before the demo so the session is warm.
6. **The fracture model's most confident test cases are post-treatment films** (casts, plates, nails), and
   FracAtlas images are only 373×454. Metal hardware is not the driver (AUC 0.919 without it against 0.927
   overall), but casts are not labelled, so a cast shortcut can't be ruled out. Bone X-ray stays research-only
   and out of the demo until it is tested on acute, uncast films.
7. **One CT analysis used to hold up every X-ray behind it.** A colleague's X-ray took 23 minutes because a
   chest CT was running. CT and X-ray analyses now run in separate lanes.
8. **People are already uploading to the hosted platform.** One file name looks like a person's full name. The
   platform is for de-identified data only: remind users, and consider stripping or refusing names in
   uploaded file names.

## Demo script (15 minutes)

| Step | Show | Say |
|---|---|---|
| 1 | The worklist: the head CT bleed sits at the top, marked "Time-critical" | AI sorts the list by clinical urgency, not by arrival. |
| 2 | Open the head CT: the bleed score, the slices to look at, then "Show on slice"; switch to the subdural window | Every flag shows its score, its threshold and where it is. |
| 3 | "Record who I told" | The critical-result log is the audit trail regulators ask for. |
| 4 | Chest CT: the nodules list, then "Show on slice" for the largest nodule with its box; then Sybil risk | Size, lobe and risk in one place, at the slice. |
| 5 | Chest X-ray with TB: evidence map, regions, the independent reader | Disagreement only ever raises the priority. |
| 6 | Agree or disagree, then Report: template, edit, sign, addendum, PDF | The AI drafts; the radiologist signs. Nothing is final without them. |
| 7 | Recommend a follow-up, then Track | The loop closes after the read. |
| 8 | Accuracy, then Model registry | Measured on data the models never saw, beside Qure's published figures. |

## Roadmap to compete, in order

| Priority | What | Why |
|---|---|---|
| Now | Measure bleed-type accuracy; licences signed off; test fractures on acute, uncast films | A clean, honest demo |
| Pilot | DICOM SR and secondary capture into the buyer's PACS; HL7 ORU for reports; worklist feed | Table stakes 1 and 10 |
| Pilot | Push alert to the on-call reader for a time-critical study | Aidoc's and Qure's core pitch |
| Pilot | Nodule volume and growth against the prior; Lung-RADS category; Brock | Qure qCT's pitch |
| Sale | Gate-clear a chest X-ray findings model and a normal triage with a measured NPV | Lunit's and Oxipit's pitch |
| Sale | Regulatory pathway (CE IIa/IIb, then FDA 510(k)) per indication; on-prem gateway | No sale without it |
