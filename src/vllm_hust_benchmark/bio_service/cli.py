"""Local service evaluation with traceable client and engine timings."""

import argparse
import json
from pathlib import Path
import os
import subprocess
from .audit import verify
from .common import save, load, identity
from .run import execute
from .oracle import prepare


def parser():
    p = argparse.ArgumentParser(prog="bio-benchmark service", description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    oracle = sub.add_parser(
        "fixture", help="Import an accepted deterministic reference"
    )
    oracle.add_argument("--reference", required=True, type=Path)
    oracle.add_argument("--case", required=True, action="append")
    oracle.add_argument("--model", required=True, type=Path)
    oracle.add_argument("--output", required=True, type=Path)
    render = sub.add_parser("render", help="Verify evidence and build a dashboard")
    render.add_argument("--run", required=True, type=Path)
    render.add_argument("--output", required=True, type=Path)
    replay = sub.add_parser("verify", help="Replay a sealed service run on CPU")
    replay.add_argument("--run", required=True, type=Path)
    replay.add_argument("--sha256")
    for mode in ("probe", "capacity", "stability"):
        cmd = sub.add_parser(mode)
        cmd.add_argument("--output", required=True, type=Path)
        cmd.add_argument("--model", required=True, type=Path)
        cmd.add_argument("--fixture", required=True, type=Path)
        cmd.add_argument("--limit", type=int, default=8)
        if mode == "stability":
            cmd.add_argument("--pairs", type=int, default=2)
            cmd.add_argument("--seed", type=int, default=20261218)
            cmd.add_argument("--seconds", type=int, default=300)
            cmd.add_argument("--rate", type=int, required=True)
            cmd.add_argument("--slo-ms", type=int, required=True)
        else:
            cmd.add_argument("--cpus")
        if mode == "capacity":
            cmd.add_argument("--concurrency", type=int, nargs="+", default=[1, 2, 4, 8])
            cmd.add_argument(
                "--rates", type=int, nargs="+", default=[1, 2, 3, 4, 6, 10]
            )
            cmd.add_argument("--seconds", type=int, default=12)
            cmd.add_argument("--calls", type=int, default=6)
            cmd.add_argument("--repeats", type=int, default=2)
            cmd.add_argument("--slo-ms", required=True, type=int)
            cmd.add_argument("--confirm", type=int, nargs=2, metavar=("RPS", "SECONDS"))
    return p


def dispatch(args):
    if args.action == "fixture":
        data = prepare(args.reference, args.model, args.case)
        save(args.output, data)
        return dict(oracle=identity(data), cases=list(data["cases"]))
    if args.action == "render":
        from .render import render

        return render(args.run, args.output)
    if args.action == "verify":
        return verify(args.run, args.sha256)
    from ..bio import configure_scientist

    configure_scientist(Path(os.environ["BENCHMARK_SCIENTIST_ROOT"]))
    if args.action == "stability":
        from .stability import run

        return run(
            args.output,
            args.model,
            load(args.fixture),
            args.limit,
            args.pairs,
            args.seed,
            args.seconds,
            args.rate,
            args.slo_ms,
        )
    settings = None
    if args.action == "capacity":
        from .load import capacity_plan

        settings = capacity_plan(
            args.concurrency,
            args.rates,
            args.seconds,
            args.repeats,
            args.calls,
            args.slo_ms,
            args.confirm,
        )
    return execute(
        args.output,
        args.action,
        args.model,
        load(args.fixture),
        args.cpus,
        args.limit,
        settings,
    )


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        print(json.dumps(dispatch(args), allow_nan=False, indent=2))
    except (
        ValueError,
        RuntimeError,
        OSError,
        KeyError,
        TypeError,
        IndexError,
        ImportError,
        subprocess.SubprocessError,
    ) as exc:
        raise SystemExit(f"bio-benchmark service: {exc}") from exc
