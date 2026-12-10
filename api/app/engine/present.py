"""How a result's priority reads to a radiologist.

The engine writes one list of reasons that mixes what the AI saw ("Subdural haemorrhage flagged (1.00 >= 0.06)")
with governance ("licence not cleared for commercial use"). A reader needs the first kind to decide what to open
next; the second belongs beside it, said once. `view` splits them and adds `critical`: a model that passed its
performance gate flagged a time-critical finding, so the study goes to the top of the worklist.

It is applied when a study is served, so earlier analyses read the same way without being re-run. It never
changes a priority, a score or a flag: it only says them more plainly and orders them.
"""
from __future__ import annotations

import re

# A governance line: about a model's gates or licence, not about the patient.
GOVERNANCE = re.compile(r"licen[cs]e|gate|research only|research mode|non-commercial|awaiting", re.IGNORECASE)
# "Pneumothorax (critical, 0.99) (research only, findings model not gate-cleared)": the finding, then its status.
RESEARCH_SUFFIX = re.compile(r"\s*\(research only[^)]*\)\s*$", re.IGNORECASE)
RESEARCH_NOTE = "Some findings come from a research-only model that has not passed every CarePlix gate."
# Time-critical when a gate-cleared model flags it: the findings a radiologist phones about.
CRITICAL = re.compile(r"intracranial haemorrhage|subdural|epidural|pneumothorax|pneumomediastinum", re.IGNORECASE)


def is_critical(result: dict) -> bool:
    return any(f.get("flag") and f.get("validated") and (f.get("urgency") == "critical" or CRITICAL.search(f["name"]))
               for f in result.get("findings") or [] if f.get("name"))


def view(result: dict | None) -> dict | None:
    """The triage of a stored result as served: {priority, reasons, notes, critical}."""
    tri = (result or {}).get("triage")
    if not tri:
        return tri
    reasons: list[str] = []
    notes: list[str] = []
    for r in tri.get("reasons") or []:
        if RESEARCH_SUFFIX.search(r):
            reasons.append(RESEARCH_SUFFIX.sub("", r))
            notes.append(RESEARCH_NOTE)
        elif GOVERNANCE.search(r) and "≥" not in r:
            notes.append(r)
        else:
            reasons.append(r)
    return {**tri, "reasons": reasons, "notes": list(dict.fromkeys(notes + list(tri.get("notes") or []))),
            "critical": is_critical(result or {})}
