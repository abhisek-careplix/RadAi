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

## People and their jobs

| Person | Where they work | Job to be done |
| --- | --- | --- |
| Reporting radiologist | Reading room, desktop | Read the most urgent studies first, confirm or reject AI findings, sign a report |
| Emergency physician | ED, desktop or tablet | Know within minutes whether a head CT shows a bleed |
| Radiographer / technician | Scanner room | Get studies into the system (PACS send or upload) and see they arrived |
| Community health worker | Field, Android phone | Screen a person in under 2 minutes and send the right people for an X-ray |
| Programme coordinator | Office | Make sure every positive result gets its follow-up (sputum test, CT, review) on time |
| Clinical quality lead | Office | Trust the models: accuracy on unseen data, gate status, audit |

## Information architecture

| Area | Page | Astryx template |
| --- | --- | --- |
| Read | Worklist: priority-grouped queue with thumbnails and an inspector preview | `incident-console` |
| Read | Study: viewer beside findings, report and models | `detail-page` frame |
| Screen | New screening: four-step phone wizard | `form-wizard` |
| Screen | Screenings: list and record | `table`, `detail-page` |
| Follow up | Track: lanes To accept, In progress, Done | `kanban` |
| Quality | Accuracy: scorecard of every module against its target | `dashboard-scorecard` |
| Quality | Model registry: models by task with gate status | `table` |

App frame: `AppShell` with a grouped `SideNav`, a `TopNav` with the signed-in account and sign-out, and a
non-dismissable research banner.

## Journeys and acceptance checks

Each check is walked in the browser before release.

### J1 Import a study and see it (radiographer)
1. Import from the worklist header or by dropping files anywhere on the worklist.
2. Any of: DICOM with or without `.dcm`, a CT series (zip or many files), PNG/JPEG/TIFF/BMP/WebP.
3. **Check:** the dialog shows progress (in parts for large CTs); after the upload a toast confirms it, the new
   study is selected and scrolled into view, its image is in the inspector, and its status reads "Analysing".
4. **Check:** a single CT slice says "Upload the whole series" in the inspector, not only in a note.

### J2 Triage the worklist (radiologist)
1. Studies are grouped: Review first, Analysing, Needs attention, Routine. Each row: thumbnail, study name, exam,
   the one-line AI reason, age.
2. **Check:** selecting a row shows the image, priority and reasons, top findings with gate status, and Open study.
3. **Check:** the groups are the priority view; filter by exam type (a dropdown on phones); search by name, exam
   or finding; the header counts match the groups.
4. **Check:** J or ↓ and K or ↑ move the selection, Enter or a double-click opens the study.
5. **Check:** on a phone width the inspector becomes a bottom sheet.

### J3 Read and sign (radiologist)
1. Study page: the image on black with the evidence map and regions drawn over it, zoom, drag to pan, contrast,
   brightness and invert; tabs Summary, Findings, Models (chest X-ray), Report, Activity.
2. **Check:** the thumbnail shows at once and the full image replaces it; a file with no viewable image says why
   and offers OHIF; a lone CT slice offers "Import series" in place.
3. **Check:** the report draft is editable; "Sign report" asks for confirmation, records the signed-in account,
   and Activity shows it; leaving with unsaved edits asks first.
4. **Check:** after signing, "Next study" opens the next study in reading order; J and K step through studies;
   H, R and I toggle the evidence map, regions and invert; + − and 0 zoom and reset.

### J4 Screen in the field (health worker)
1. Consent and person → symptoms (voice or tap) → risk groups → five coughs → decision.
2. **Check:** every step fits a phone; the decision says what to do next (X-ray or not) and why.

### J5 Close the loop (coordinator)
1. Track shows lanes To accept, In progress, Done; urgent and overdue are marked.
2. **Check:** accepting, completing (with a result) and dismissing work; each records the signed-in account.

### J6 Trust the models (quality lead)
1. Accuracy: each module's result on unseen data against its target, with Qure.ai where published.
2. Model registry: every model, its task, licence and gate status.
3. **Check:** numbers match `training/eval/accuracy.json`.

## Accessibility and quality bar

- Keyboard: every control reachable; the worklist supports up/down to move and Enter to open.
- Contrast 4.5:1 for text; status never carried by colour alone (dot + word).
- Works at 390 px (phone), 1024 px (tablet) and 1440 px (desktop).
- Loading: skeletons, never empty white; errors say what happened and what to do.

## Verification, 10 December 2026

Walked on the local bench (Next.js dev server against the cloud API) at 1440, 1024 and 390 px:

- **J1:** a DICOM with no file extension (pydicom's de-identified CT test slice) was imported through the dialog
  and by dropping it on the page. The image showed in the inspector at once, with "Upload the whole series".
  The worklist shows a thumbnail on every row.
- **J2:** the groups, counts, exam filter, search and keyboard all work, and on a phone the preview opens in a
  bottom sheet.
- **J3:** chest X-ray, chest CT, head CT and bone X-ray study pages were checked. The evidence map and regions
  line up with the image. One of our test studies was signed through the confirmation; it moved to Signed and the
  sign-off appears in Activity.
- **J4:** all four wizard steps were walked at 390 px with network calls stubbed. Recording and saving were not
  exercised against the live API.
- **J5:** on our test chest CT, a follow-up was accepted and then dismissed through the board. Both were saved
  against the signed-in account, and the follow-up was then put back to "suggested". The Complete dialog was
  opened and cancelled. Dragging cards was tested with saves blocked.
- **J6:** the Accuracy scorecard matches `training/eval/accuracy.json`: CQ500 AUC 0.982 against Qure.ai qER
  0.942, LUNA16 CPM 0.920, ChestX-ray14 mean AUC 0.791, FracAtlas AUC 0.927, and TB engine rule 91.1% / 92.6%.
  The Model registry lists every model with its licence and performance gates.
- No page scrolls sideways at 390 or 1024 px, and the console stays clear of errors while moving through every page.

Checks: `npx tsc --noEmit` clean, eslint clean, `npx astryx doctor --built .` with no failures. The remaining
warnings are a hidden file input opened by an Astryx button, the live microphone meter, and inline token-based
layout in the image viewer.
