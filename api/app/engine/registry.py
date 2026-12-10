"""Model registry + gates + task router.

`registry/models.yaml` says which model may do which task and records licences. Held-out metrics come from
`training/eval/accuracy.json`. A (model, task) pair is:
  production - licence gate AND performance gate pass  (usable in clinical mode)
  shadow     - anything else that can run                (logged; shown only in research mode, labelled)
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

from ..config import RADAI_ROOT, get_settings

REGISTRY = RADAI_ROOT / "registry" / "models.yaml"


@dataclass
class Gate:
    passed: bool
    reasons: list[str] = field(default_factory=list)


@dataclass
class Assignment:
    model: str
    task: str
    status: str  # production | shadow
    licence: Gate
    performance: Gate
    metrics: dict
    name: str
    tier: str

    def as_dict(self) -> dict:
        return {"model": self.model, "name": self.name, "task": self.task, "status": self.status, "tier": self.tier,
                "licence_gate": {"passed": self.licence.passed, "reasons": self.licence.reasons},
                "performance_gate": {"passed": self.performance.passed, "reasons": self.performance.reasons},
                "metrics": self.metrics}


@lru_cache
def _load() -> tuple[dict, dict, str]:
    raw = REGISTRY.read_bytes()
    reg = yaml.safe_load(raw)
    acc_p = get_settings().accuracy_path
    acc_raw = acc_p.read_bytes() if acc_p.exists() else b""
    acc = json.loads(acc_raw) if acc_raw else {"engines": {}}
    digest = hashlib.sha256(raw + acc_raw).hexdigest()[:16]
    return reg, acc, digest


def reload() -> None:
    """Re-read the registry and accuracy report (and trained heads) after a training run updates them."""
    _load.cache_clear()
    from ..models import cough, tb

    tb.artifact.cache_clear()
    cough.artifact.cache_clear()


def registry() -> dict:
    return _load()[0]


def registry_digest() -> str:
    return _load()[2]


COMMERCIAL_OK = {"allowed", "allowed_with_conditions"}


def _licence_ok(entry: dict) -> tuple[bool, str]:
    lic = entry.get("licence", {})
    c = lic.get("commercial", "unknown")
    if c not in COMMERCIAL_OK:
        return False, f"commercial use {c.replace('_', ' ')}"
    if not lic.get("verified"):
        return False, f"{c.replace('_', ' ')}; awaiting CarePlix legal sign-off"
    return True, ""


def licence_gate(model_id: str) -> Gate:
    reg = registry()
    reasons = []
    seen = set()

    def check(mid: str) -> None:
        if mid in seen:
            return
        seen.add(mid)
        m = reg["models"].get(mid)
        if m is None:
            reasons.append(f"{mid}: not in registry")
            return
        ok, why = _licence_ok(m)
        if not ok:
            reasons.append(f"{m.get('name', mid)}: {why}")
        for d in m.get("depends_on", []):
            check(d)
        for ds in m.get("training_data", []):
            dd = reg.get("datasets", {}).get(ds, {})
            c = dd.get("commercial", "unknown")
            if c not in COMMERCIAL_OK:
                reasons.append(f"training data {dd.get('name', ds)}: commercial use {c.replace('_', ' ')}")
            elif not dd.get("verified"):
                reasons.append(f"training data {dd.get('name', ds)}: awaiting CarePlix legal sign-off")

    check(model_id)
    return Gate(not reasons, reasons)


def gate_metrics(model_id: str, task: str) -> dict:
    reg, acc, _ = _load()
    key = reg["models"][model_id].get("eval_key")
    e = acc.get("engines", {}).get(key or "", {})
    op = reg["tasks"].get(task, {}).get("operating_point", "standard")
    return (e.get("gate_metrics") or {}).get(op, {})


def performance_gate(model_id: str, task: str) -> Gate:
    reg = registry()
    gate = reg["tasks"][task].get("gate", {})
    if gate.get("kind") != "metrics":
        return Gate(False, ["no validated test set for this task yet (advisory output only)"])
    m = gate_metrics(model_id, task)
    if not m:
        return Gate(False, ["not evaluated on the held-out and external test sets"])
    reasons = []
    for k, lo in gate.get("min", {}).items():
        v = m.get(k)
        if v is None:
            reasons.append(f"{k}: not measured")
        elif v < lo:
            reasons.append(f"{k} {v:.3f} < {lo}")
    return Gate(not reasons, reasons)


def assignments(task: str) -> list[Assignment]:
    reg = registry()
    out = []
    for mid, m in reg["models"].items():
        if task not in m.get("tasks", []) or m.get("integrated") is False:
            continue
        lic = licence_gate(mid)
        perf = performance_gate(mid, task)
        status = "production" if lic.passed and perf.passed else "shadow"
        out.append(Assignment(mid, task, status, lic, perf, gate_metrics(mid, task), m.get("name", mid),
                              m.get("tier", "candidate")))
    return out


def route(task: str, available: set[str]) -> tuple[Assignment | None, list[Assignment]]:
    """(primary, shadows). Clinical mode: primary must pass both gates. Research mode (non-commercial testing):
    the best MEASURED model - both gates first, then the performance gate alone, then the best external-site
    and held-out AUC. An unmeasured model never outranks a measured one, whatever its tier."""
    mode = get_settings().engine_mode
    cands = [a for a in assignments(task) if a.model in available]
    rank = lambda a: (a.status == "production", a.performance.passed,  # noqa: E731
                      a.metrics.get("external_auc", 0), a.metrics.get("test_auc", 0), a.tier == "core")
    cands.sort(key=rank, reverse=True)
    if not cands:
        return None, []
    primary = cands[0]
    if mode == "clinical" and primary.status != "production":
        return None, cands
    return primary, cands[1:]


def snapshot() -> dict:
    """Everything the UI's registry view and the audit trail need."""
    reg = registry()
    tasks = {t: [a.as_dict() for a in assignments(t)] for t in reg["tasks"]}
    return {"engine_version": reg["engine"]["version"], "mode": get_settings().engine_mode,
            "registry_digest": registry_digest(), "tasks": tasks,
            "task_definitions": reg["tasks"],
            "models": {k: {"name": v.get("name", k), "tier": v.get("tier"), "licence": v.get("licence", {}),
                           "checkpoint": v.get("checkpoint", ""), "integrated": v.get("integrated", True),
                           "phase": v.get("phase", 1)}
                       for k, v in reg["models"].items()},
            "datasets": reg.get("datasets", {})}


def artifact_path(model_id: str) -> Path | None:
    a = registry()["models"][model_id].get("artifact")
    return get_settings().artifacts_dir / Path(a).name if a else None
