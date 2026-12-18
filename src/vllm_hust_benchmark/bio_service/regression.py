"""Append-only attempts for CI checks, device jobs, rotations and release gates."""

import fcntl
import importlib.metadata as md
import os
import platform
from pathlib import Path
import subprocess
import sys
import time
from ..bio import BENCHMARK_ROOT, configure_scientist
from ..bio_acquire import require, sample, save as publish
from ..bio_catalog import digest
from .common import identity, load, save, seal, revision, sources
from .policy import validate, inputs, DEVICE
from .jobs import run_job


def previously_accepted(path, rec):
    """Only reuse bytes referenced by an immutable old attempt receipt."""
    root = path.parent.parent
    checksum = digest(path / "result.json")
    for name in sorted(root.glob("receipt-*.json")):
        receipt = load(name)
        if receipt["plan"] != rec["plan"]:
            continue
        if any(
            job["name"] == rec["job"]
            and job.get("attempt") == path.name
            and job.get("result_sha256") == checksum
            and job["status"] == "passed"
            for job in receipt["jobs"]
        ):
            return True
    return False


def environment(tier):
    packages = ["numpy", "jsonschema", "safetensors", "pytest"]
    if tier != "pr":
        configure_scientist(Path(os.environ["BENCHMARK_SCIENTIST_ROOT"]))
        source = sources()
        packages.extend(
            ["vllm", "vllm-ascend", "torch", "torch-npu", "fastapi", "uvicorn"]
        )
    else:
        source = dict(benchmark=revision(BENCHMARK_ROOT))
    return dict(
        source=source,
        packages={k: md.version(k) for k in packages},
        python=sys.executable,
        version=platform.python_version(),
    )


def inspect_attempt(folder):
    require(not folder.is_symlink(), "Unexpected attempt link")
    record = load(folder / "result.json")
    require(
        record["evidence"] == seal(folder / "artifacts"), "Damaged regression evidence"
    )
    return record


def reusable(paths, pinned, expected):
    for path in reversed(paths):
        if not (path / "result.json").is_file():
            continue
        try:
            rec = inspect_attempt(path)
            if (
                rec["plan"] == pinned
                and rec["input"] == expected
                and rec["status"] == "passed"
                and previously_accepted(path, rec)
            ):
                return path
        except (ValueError, KeyError, OSError, TypeError):
            continue
    return None


def attempt(job, root, base, plan, rotation, allow_device):
    d = root / job["name"]
    d.mkdir(exist_ok=True)
    require(not d.is_symlink(), "Unexpected job link")
    paths = sorted(d.glob("attempt-*"))
    source = None
    when = time.time_ns()
    kind = job["kind"]
    work = None
    path = d / f"attempt-{len(paths) + 1:04d}"
    status = "failed"
    details = {}
    try:
        if not allow_device and kind in DEVICE:
            status = "blocked"
            raise ValueError("Earlier device job did not release its resources")
        source = inputs(job, base)
        old = reusable(paths, plan, source)
        if old:
            return old, True
        work = path / "artifacts"
        work.mkdir(parents=True)
        if kind in DEVICE:
            require(sample()["state"] == "idle", "Device already occupied")
        result, details = run_job(work, job, base, rotation)
        require(inputs(job, base) == source, "Dependencies changed during execution")
        status = result
    except FileNotFoundError as error:
        status = "missing"
        details = dict(reason=str(error))
    except subprocess.TimeoutExpired as error:
        status = "timeout"
        details = dict(reason=str(error))
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        RuntimeError,
        ImportError,
        subprocess.CalledProcessError,
    ) as error:
        details = dict(reason=str(error))
    if work is None:
        work = path / "artifacts"
        work.mkdir(parents=True)
    rec = dict(
        job=job["name"],
        kind=kind,
        status=status,
        details=details,
        input=source,
        plan=plan,
        started=when,
        finished=time.time_ns(),
        evidence=seal(work),
    )
    save(path / "result.json", rec)
    return path, False


def summarize(root, frozen, number, results):
    states = []
    for job in frozen["spec"]["jobs"]:
        name = job["name"]
        if name not in results:
            states.append(
                dict(name=name, status="not_run", required=job.get("required", True))
            )
            continue
        path, reused = results[name]
        r = inspect_attempt(path)
        require(
            r["job"] == name and r["plan"] == identity(frozen),
            "Inconsistent attempt identity",
        )
        states.append(
            dict(
                name=name,
                status=r["status"],
                required=job.get("required", True),
                reason=job["reason"],
                reused=reused,
                attempt=path.name,
                result_sha256=digest(path / "result.json"),
                details=r["details"],
            )
        )
    return dict(
        schema="bio.regression.receipt.v1",
        tier=frozen["spec"]["tier"],
        sequence=number,
        plan=identity(frozen),
        jobs=states,
        passed=all(s["status"] == "passed" for s in states if s["required"]),
    )


def run(spec, root, base, rotation, resume):
    root = root.resolve()
    validate(spec)
    require(rotation >= 0, "Negative rotation")
    frozen = dict(
        spec=spec,
        rotation=rotation,
        input_root=str(base.resolve()),
        environment=environment(spec["tier"]),
    )
    root.mkdir(parents=True, exist_ok=resume)
    with (root / "lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        planfile = root / "plan.json"
        if resume:
            require(load(planfile) == frozen, "Plan, environment or input root changed")
        else:
            save(planfile, frozen)
        number = len(list(root.glob("receipt-*.json"))) + 1
        results = {}
        allow = True
        publish(root / "latest.json", summarize(root, frozen, number, results))
        for job in spec["jobs"]:
            path, reused = attempt(job, root, base, identity(frozen), rotation, allow)
            results[job["name"]] = (path, reused)
            if job["kind"] in DEVICE:
                try:
                    allow = sample()["state"] == "idle"
                except (OSError, ValueError, subprocess.SubprocessError):
                    allow = False
            current = summarize(root, frozen, number, results)
            publish(root / "latest.json", current | {"passed": False, "pending": True})
        require(
            environment(spec["tier"]) == frozen["environment"],
            "Source changed during regression",
        )
        require(allow, "Device not released")
        receipt = summarize(root, frozen, number, results)
        save(root / f"receipt-{number:04d}.json", receipt)
        publish(root / "latest.json", receipt)
        return receipt
