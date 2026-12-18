"""Declarative regression tasks. Plans select built-in actions, never shell commands."""

from pathlib import Path
import re
from ..bio_acquire import require, sample
from ..bio_catalog import digest
from .common import load, inventory, verify_seal

ACTIONS = {"cpu", "service", "archive", "measure", "core"}
TIERS = ("pr", "device", "periodic", "candidate")
DEVICE = {"measure", "core"}


def validate(plan):
    require(
        plan["schema"] == "bio.regression.v1" and plan["tier"] in TIERS,
        "Unknown regression plan",
    )
    names = set()
    kinds = set()
    for job in plan["jobs"]:
        key = job["name"]
        kind = job["kind"]
        require(
            re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", key) and key not in names,
            "Invalid or repeated job name",
        )
        require(
            kind in ACTIONS
            and job["reason"].strip()
            and type(job.get("required", True)) is bool,
            "Invalid regression job",
        )
        names.add(key)
        kinds.add(kind)
        if kind in {"archive", "service"}:
            require(
                re.fullmatch("[a-f0-9]{64}", job["sha256"]), "Pin each replay by digest"
            )
            require(isinstance(job["input"], str) and job["input"], "Missing input")
        if kind in {"service", "measure"}:
            require(
                job["mode"] in {"probe", "capacity", "stability"},
                "Unsupported service mode",
            )
        if kind == "measure":
            require(
                re.fullmatch("[a-f0-9]{64}", job["fixture_sha256"]), "Pin fixture bytes"
            )
        if kind == "core":
            require(
                job["groups"]
                and all(re.fullmatch("[a-zA-Z0-9_-]+", v) for v in job["groups"]),
                "Specify rotating core groups",
            )
        if job.get("min_rate") is not None:
            require(
                job.get("mode") in ("capacity", "stability") and job["min_rate"] > 0,
                "Invalid capacity floor",
            )
    require(any(j.get("required", True) for j in plan["jobs"]), "No required jobs")
    if plan["tier"] == "pr":
        require(
            kinds == {"cpu"}, "PR checks may not access a device or an evidence store"
        )
    if plan["tier"] == "device":
        require(kinds & DEVICE, "Device tier requires a fresh measurement")
    return plan


def resolve(base, value):
    return (base / Path(value)).resolve()


def inputs(job, base):
    kind = job["kind"]
    if kind == "service":
        root = resolve(base, job["input"])
        return dict(seal=verify_seal(root, job["sha256"]))
    if kind == "archive":
        checksum = digest(resolve(base, job["input"]))
        require(checksum == job["sha256"], "Archive digest mismatch")
        return dict(archive=checksum)
    if kind in DEVICE:
        device = sample()["device"]
        if kind == "measure":
            fixture = resolve(base, job["fixture"])
            require(digest(fixture) == job["fixture_sha256"], "Changed fixture")
            model = inventory(resolve(base, job["model"]))
            require(model == load(fixture)["assets"], "Changed assets")
            return dict(model=model, device=device, fixture=digest(fixture))
        return dict(device=device)
    return {}


def assess(job, report):
    """Return a workload verdict separately from the validity of the measurement."""
    require(report["mode"] == job["mode"] and report["passed"], "Wrong workload")
    mode = job["mode"]
    result = dict(
        source=report["source"],
        oracle=report["oracle"],
        device=report["device"],
        mode=mode,
        totals=report["totals"],
    )
    if job.get("oracle") and job["oracle"] != report["oracle"]:
        return "insufficient", result
    if report["totals"]["failed"]:
        return "failed", result
    rate = job.get("min_rate")
    if mode == "capacity":
        result.update(
            highest_contiguous_rps=report["highest_contiguous_rps"],
            slo_ms=report["slo_ms"],
        )
        if rate is not None:
            matched = [w for w in report["curve"] if w.get("rate") == rate]
            if not matched or report["slo_ms"] > job["slo_ms"]:
                return "insufficient", result
            if rate not in report["qualified_grid_rps"]:
                return "regression", result
    if mode == "stability":
        row = report["soak"]
        result.update(
            rate=row["rate"],
            seconds=row["seconds"],
            p95_ms=row["latency_ms"]["95"],
            goodput=row["goodput_s"],
            late_over_early=report["late_over_early"],
        )
        if rate is not None and (row["rate"] < rate or row["seconds"] < job["seconds"]):
            return "insufficient", result
        if not row["qualifies"] or row["latency_ms"]["95"] > job.get(
            "slo_ms", float("inf")
        ):
            return "regression", result
    return "passed", result
