# CarePlix RadAI: experience design

Design system: [Astryx](https://github.com/meta/astryx) 0.7.17 (Meta, MIT), CarePlix theme built from `neutral`
with the CarePlix blue accent (`web/themes/careplix`). Every page starts from an Astryx page template.

## Principles

1. **The image first.** A study is never a row of text: every list shows the image, and every upload shows it the
   moment it lands.
2. **Priority is a suggestion, decided by a person.** AI can move a study up, never down; every AI output says which
   model made it and whether that model passed its gate.
3. **One next action per screen.** The primary button is always the step that moves the case forward (read,
   sign, accept, refer).
4. **Nothing silent.** Uploading, analysing, failed and "needs the whole series" are visible states with a reason
   and a way forward, never a blank.
5. **Named accountability.** The signed-in CarePlix account signs reports and owns follow-ups; there is no
   anonymous action.

## Scope

RadAI is a reading tool for radiologists. Community screening (symptoms and coughs on a phone) confused early users
and is **parked for Phase 2** (10 December 2026): it is hidden from the navigation, its pages say it is coming in
Phase 2, the API answers 404 on `/api/screenings`, and the cough models and data are left out of the model registry.
It comes back with `FEATURES=screening` on the API and `NEXT_PUBLIC_FEATURE_SCREENING=1` when building the web app.

## People and their jobs

| Person | Where they work | Job to be done |
| --- | --- | --- |
| Reporting radiologist | Reading room or remote, desktop | Read the most urgent studies first, judge every AI output, sign a report, pass on critical results |
| Emergency or referring physician | ED, ward, clinic | Hear about a critical result within minutes; read the signed report |
| Radiographer / technician | Scanner room | Get studies into the system (PACS send or upload) and see they arrived |
| Clinical quality lead | Office | Trust the models: accuracy on unseen data, agreement in use, gate status, audit |
| Phase 2: community health worker, programme coordinator | Field, office | Screen people on a phone; close the loop on every referral |

## Information architecture

| Area | Page | Astryx template |
| --- | --- | --- |
| Read | Worklist: priority-grouped queue with thumbnails, who has each report, and an inspector preview | `incident-console` |
| Read | Study: viewer (or side by side with an earlier study) beside Summary, Findings, Models, Report and Activity | `detail-page` frame |
| Read | Printed report (no app frame; print or save as PDF) | document |
| Follow up | Track: lanes To accept, In progress, Done | `kanban` |
| Quality | Accuracy: scorecard of every module against its target, and reader agreement in use | `dashboard-scorecard` |
| Quality | Model registry: models by task with gate status (Phase 2 entries hidden) | `table` |
| Phase 2 | Screen and Screenings (parked) | `form-wizard`, `table` |

App frame: `AppShell` with a grouped `SideNav` (Read, Follow up, Quality), a `TopNav` with the signed-in account and
sign-out, and a non-dismissable research banner. The printed report sits outside the frame.

## The radiologist's day, end to end

Worklist → open the top study → read the image (compare with the last study if there is one) → agree or disagree
with each AI output → tell the care team if it is critical → edit the draft or start from a normal template → sign →
add an addendum if something changes → recommend a follow-up → print or save the PDF → next study.

## Journeys and acceptance checks

Each check is walked in the browser before release.

### R1 Get studies in (radiographer)
1. Import from the worklist header or by dropping files anywhere on the worklist, or send from PACS.
2. Any of: DICOM with or without `.dcm`, a CT series (zip or many files), PNG/JPEG/TIFF/BMP/WebP.
3. **Check:** progress shows; after the upload the new study is selected, its image is in the inspector, and its
   status reads "Analysing". A single CT slice says "Upload the whole series" with an "Import series" action.

### R2 Triage the worklist
1. Groups: Review first, Analysing, Needs attention, Routine, Signed. Each row: thumbnail, study name, exam, the
   one-line AI reason, who has the report (draft by, signed by), age.
2. **Check:** selecting a row shows the image, patient line (sex, age, study date, description), clinical history,
   priority and reasons, top findings with gate status, earlier studies, and Open study.
3. **Check:** filter by exam (a dropdown on phones), search; J/↓, K/↑ and Enter work; on a phone the inspector is
   a bottom sheet.

### R3 Read the study
1. Header: name, priority, exam, report state, "Result passed on"; the patient line and clinical history from the
   DICOM header; previous and next in reading order; Open in OHIF; an Actions menu.
2. The image on black with the evidence map and regions; zoom, pan, contrast, brightness, invert.
3. **Check:** earlier studies of the same patient are listed in Summary; Compare shows them side by side with the
   same zoom and contrast (C toggles it); `?` opens the keyboard shortcuts.

### R4 Judge the AI
1. Every AI output the reader acts on has "Your read: Agree / Disagree": the suggested priority, each flagged
   finding, the tuberculosis call.
2. **Check:** a verdict saves at once against the signed-in account, can be changed or cleared, and disagreeing
   asks (optionally) what the AI got wrong. Other readers' verdicts are shown beside yours. Activity logs each one.

### R5 Report and sign
1. Draft: MedGemma's text from verified findings only, or start from a normal template for the exam (asks before
   replacing text); unsupported statements are flagged.
2. **Check:** Sign asks for confirmation and records the account. A signed report is read-only; changes are
   signed, dated addenda below it. The API refuses edits to a signed report.
3. **Check:** Print or save PDF opens the printed report: study and patient header, text, addenda, signature,
   critical-result record and the AI disclosure, with no app frame on paper.

### R6 Pass on a critical result
1. On a "Review first" study the Summary asks "Is this a critical result?"; Actions has "Record a critical result"
   on any study.
2. **Check:** the dialog records who was told, their role, how and a note; the study then shows "Result passed
   on" in the header, Summary, worklist inspector and the printed report.

### R7 Follow up
1. "Recommend a follow-up" (Summary or Actions): what, urgency, when, why. It lands in Track as In progress, owned by
   the reader, with "Recommended by"; engine suggestions land in To accept.
2. **Check:** accepting, completing (with a result) and dismissing work in Track and record the account.

### R8 Trust the models (quality lead)
1. Accuracy: each module's result on unseen data against its target, with Qure.ai where published; then reader
   agreement in use (agree % by exam, the outputs readers disagree with most).
2. Model registry: every model, its task, licence and gate status.
3. **Check:** numbers match `training/eval/accuracy.json`; agreement matches the verdicts given.

### Phase 2 (parked): screen in the field
Consent and person → symptoms (voice or tap) → risk groups → five coughs → decision. Hidden until switched on.

## Accessibility and quality bar

- Keyboard: every control reachable; the worklist supports up/down to move and Enter to open.
- Contrast 4.5:1 for text; status never carried by colour alone (dot + word).
- Works at 390 px (phone), 1024 px (tablet) and 1440 px (desktop).
- Loading: skeletons, never empty white; errors say what happened and what to do.

## Verification, 10 December 2026

Walked on the local bench (Next.js dev server against the deployed API, screening off) at 1440, 1024 and 390 px.
To test earlier studies, one de-identified test X-ray was imported as an earlier visit (2 June 2026) of the patient
on our test chest X-ray `eb4609c2bfa1`.

- **R1:** a DICOM with no file extension was imported through the dialog and by dropping it on the page; the image
  showed in the inspector at once, with "Upload the whole series" for a single CT slice. The earlier-visit X-ray
  went in the same way.
- **R2:** groups, counts, exam filter, search and keys work; rows say "draft by" or "signed by"; the inspector shows
  the patient line, history, "Result passed on" and the number of earlier studies. On a phone it is a bottom sheet.
- **R3:** the chest X-ray lists "Other studies of this patient"; Compare shows the earlier X-ray beside it with the
  same zoom and contrast, and C closes it. Compare is offered only on wide screens. `?` opens the shortcuts.
- **R4:** agree on the priority and disagree on the TB call (with a note) both saved, came back pressed after a
  reload, and were cleared again; Activity reads "Agreed with the suggested priority", "Disagreed with the TB
  call" with the note.
- **R5:** the template menu offers the AI draft and "Normal report: Head CT", and asks before replacing text
  (cancelled). The test X-ray report was signed through the confirmation and became read-only; a signed addendum
  appeared under it. The printed report shows the header, text, signature, addendum, the critical-result record
  and the AI disclosure, with no app frame.
- **R6:** "Record who I told" saved the recipient, role and method; the header, Summary, worklist and printout all
  show it.
- **R7:** "Recommend a follow-up" (urgency Soon, due in a week) landed in Track as In progress with "Recommended by";
  it was then dismissed, moved back and dismissed again, with a toast each time.
- **R8:** Accuracy shows "Reader agreement in use" (50%, one agree and one disagree, while the test verdicts stood);
  the Model registry and its tab counts no longer show any cough model or dataset.
- **Phase 2:** `/screen`, `/screenings` and any screening record say screening is coming in Phase 2; the API answers
  404 for every screening route; the nav has no Screen section.
- No page scrolls sideways at 390 or 1024 px; dialogs fit a phone. The console is clear of app errors.

Test records left on our test studies: the signed report, its addendum and the critical-result record on
`eb4609c2bfa1` (signed records cannot be undone, by design), a dismissed test follow-up, and the earlier-visit test
X-ray `a478c060d51b`. The verdicts were cleared so they do not count in reader agreement.

Checks: API tests 56 passed; `npx tsc --noEmit` and eslint clean; `npx next build` clean; `npx astryx doctor --built .`
with no failures (pass 24, warn 3: the theme-import check and Astryx purity findings in icons and styling).
