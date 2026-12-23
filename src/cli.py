"""L3 minimal command-line interface for REBench-STP scoring."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from evaluator import evaluate_case, evaluate_dataset

def _parse_csv(value: str | None) -> list[str] | None:
    items = [item.strip() for item in (value or "").split(",") if item.strip()]
    return items or None

def _run_case(args: argparse.Namespace) -> int:
    result = evaluate_case(
        args.step, args.fcstd, timeout_sec=args.timeout, freecad_python=args.freecad_python)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(asdict(result), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    status = "PASS" if result.gate.passed else "FAIL"
    print(
        f"{result.case_id} gate={status} S_total={result.s_total:.4f} "
        f"S_geom={result.s_geom:.4f} S_param={result.s_param:.4f}")
    return 0

def _run_batch(args: argparse.Namespace) -> int:
    _, summary = evaluate_dataset(
        args.dataset, args.submission, args.out,
        tiers=_parse_csv(args.tier), cases=_parse_csv(args.cases),
        workers=args.workers, freecad_python=args.freecad_python, timeout_sec=args.timeout)
    macro, micro = summary["macro_tier"], summary["micro_all"]
    print(f"Macro-Tier: S_total={macro['s_total']:.4f} "
          f"S_geom={macro['s_geom']:.4f} S_param={macro['s_param']:.4f}")
    print(f"Micro-All: S_total={micro['s_total']:.4f} "
          f"S_geom={micro['s_geom']:.4f} S_param={micro['s_param']:.4f}")
    print(f"Gate Pass: {summary['gate_pass_count']}/{summary['total_cases']} "
          f"({summary['gate_pass_rate']:.4f})")
    return 0

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rebench-stp", description="REBench-STP deterministic offline scoring CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)
    case = subparsers.add_parser("case", help="Score one FCStd against its source STEP")
    case.add_argument("--step", required=True, help="Source STEP path")
    case.add_argument("--fcstd", required=True, help="Candidate FCStd path")
    case.add_argument("--out", required=True, help="Output result JSON path")
    case.add_argument("--timeout", type=float, default=120.0,
                      help="Per-case worker timeout in seconds")
    case.add_argument("--freecad-python", help="Explicit FreeCAD Python interpreter path")
    batch = subparsers.add_parser("batch", help="Score a manifest dataset batch")
    batch.add_argument("--dataset", required=True, help="Dataset directory")
    batch.add_argument("--submission", required=True, help="Submission directory")
    batch.add_argument("--out", required=True, help="Output directory")
    batch.add_argument("--tier", help="Comma-separated tier filter")
    batch.add_argument("--cases", help="Comma-separated case id filter")
    batch.add_argument("--workers", type=int, default=1, help="Batch worker count")
    batch.add_argument("--timeout", type=float, default=120.0,
                       help="Per-case worker timeout in seconds")
    batch.add_argument("--freecad-python", help="Explicit FreeCAD Python interpreter path")
    return parser

def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return _run_case(args) if args.command == "case" else _run_batch(args)

if __name__ == "__main__":
    sys.exit(main())
