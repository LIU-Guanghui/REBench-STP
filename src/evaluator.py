"""L2 single-case and manifest-driven batch evaluation orchestration."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from typing import Any, Iterable, Sequence

from schema import CaseResult, FailureClass, GateResult, __version__
from scorer import score_case

_WORKER_SCRIPT = Path(__file__).resolve().with_name("worker.py")
_STDERR_SUMMARY_LIMIT = 2000
_TIER_ORDER = ("L1", "L2", "L3", "L4")
_SCORE_KEYS = ("s_total", "s_geom", "s_param", "s_vol", "s_surf")
_METRIC_KEYS = ("gate_pass_rate", *_SCORE_KEYS)

def find_freecad_python(explicit_path: str | Path | None = None) -> Path:
    """Locate a FreeCAD Python interpreter in documented priority order."""
    candidates: list[str | Path | None] = [explicit_path, os.environ.get("FREECAD_PYTHON")]
    if sys.platform.startswith("win"):
        candidates.append(Path(r"C:\Program Files\FreeCAD 1.1\bin\python.exe"))
        if local_app_data := os.environ.get("LOCALAPPDATA"):
            candidates.append(Path(local_app_data) / "Programs" / "FreeCAD 1.1" / "bin" / "python.exe")
    elif sys.platform == "darwin":
        candidates.append(Path("/Applications/FreeCAD.app/Contents/Resources/bin/python"))
    if which := shutil.which("freecad-python"):
        candidates.append(Path(which))
    for value in candidates:
        if value and (path := Path(value).expanduser()).is_file():
            return path
    raise FileNotFoundError(
        "FreeCAD Python interpreter not found; pass an explicit path, set "
        "FREECAD_PYTHON, or install FreeCAD 1.1")

def _truncate(text: str, limit: int = _STDERR_SUMMARY_LIMIT) -> str:
    stripped = text.strip()
    return stripped if len(stripped) <= limit else "..." + stripped[-(limit - 3):]

def run_fc_worker(freecad_python: Path, step_path: Path, fcstd_path: Path, out_dir: Path,
                  timeout_sec: float = 120.0) -> tuple[dict[str, Any] | None, GateResult | None]:
    """Run the isolated FreeCAD worker and return (payload, failure_gate)."""
    command = [str(freecad_python), str(_WORKER_SCRIPT), "--step", str(step_path), "--fcstd", str(fcstd_path), "--out-dir", str(out_dir)]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=timeout_sec)
    except subprocess.TimeoutExpired as exc:
        raw = exc.stderr
        text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw or ""
        return None, GateResult.fail(FailureClass.TIMEOUT,
                                     _truncate(text or f"worker timed out after {timeout_sec} s"))
    except (OSError, subprocess.SubprocessError) as exc:
        return None, GateResult.fail(FailureClass.WORKER_CRASH, _truncate(str(exc)))
    if completed.returncode != 0:
        reason = completed.stderr or f"worker exited with code {completed.returncode}"
        return None, GateResult.fail(FailureClass.WORKER_CRASH, _truncate(reason))
    output_path = out_dir / "worker_result.json"
    try:
        payload = json.loads(output_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, GateResult.fail(FailureClass.WORKER_CRASH,
            _truncate(f"missing output JSON: {output_path}\n{completed.stderr or ''}"))
    except (OSError, ValueError) as exc:
        return None, GateResult.fail(FailureClass.WORKER_CRASH,
            _truncate(f"invalid output JSON: {exc}\n{completed.stderr or ''}"))
    if not isinstance(payload, dict):
        return None, GateResult.fail(FailureClass.WORKER_CRASH,
            _truncate(f"output JSON is not an object\n{completed.stderr or ''}"))
    return payload, None

def load_manifest(dataset_dir: str | Path) -> tuple[list[tuple[str, str, str]], str, str]:
    """Read manifest.json and return (cases, manifest sha256, dataset name)."""
    manifest_path = Path(dataset_dir) / "manifest.json"
    raw = manifest_path.read_bytes()
    payload = json.loads(raw.decode("utf-8"))
    dataset_name = str(payload.get("name") or "REBench-STP")
    cases = [(str(item["case_id"]), str(item.get("tier", "")), str(item["step_rel"]))
             for item in payload.get("cases", [])]
    return cases, hashlib.sha256(raw).hexdigest(), dataset_name

def resolve_submission_fcstd(submission_dir: str | Path, case_id: str) -> Path | None:
    """Locate a case's FCStd submission across the three supported layouts."""
    root = Path(submission_dir)
    candidates = (root / case_id / "output.FCStd", root / "cases" / case_id / "output.FCStd",
                  root / f"{case_id}.FCStd")
    return next((candidate for candidate in candidates if candidate.is_file()), None)

def evaluate_case(step_path: str | Path, fcstd_path: str | Path | None, *, case_id: str = "",
                  tier: str = "", freecad_python: str | Path | None = None,
                  timeout_sec: float = 120.0, n_samples: int = 50000,
                  _resolved_python: Path | None = None) -> CaseResult:
    """Evaluate a single candidate FCStd against its source STEP."""
    start, step = time.perf_counter(), Path(step_path)
    fcstd = None if fcstd_path is None else Path(fcstd_path)
    resolved_case_id, fcstd_text = case_id or step.stem, "" if fcstd is None else str(fcstd)

    def make_result(gate: GateResult, **fields: Any) -> CaseResult:
        base = dict(case_id=resolved_case_id, tier=tier, step_path=str(step), fcstd_path=fcstd_text,
                    gate=gate, runtime_sec=time.perf_counter() - start, scorer_version=__version__)
        return CaseResult(**base, **fields)

    if fcstd is None or not fcstd.is_file():
        reason = "candidate FCStd not found" if fcstd is None else f"candidate FCStd not found: {fcstd}"
        return make_result(GateResult.fail(FailureClass.MISSING_FILE, reason))
    if not step.is_file():
        return make_result(GateResult.fail(FailureClass.SOURCE_ERROR, f"source STEP not found: {step}"))

    resolved_python = _resolved_python if _resolved_python is not None else find_freecad_python(freecad_python)
    with tempfile.TemporaryDirectory(prefix="rebench-stp-") as tmp_dir:
        work_dir = Path(tmp_dir)
        payload, worker_gate = run_fc_worker(
            resolved_python, step, fcstd, work_dir, timeout_sec=timeout_sec)
        if worker_gate is not None or payload is None:
            return make_result(worker_gate or GateResult.fail(FailureClass.WORKER_CRASH, "worker returned no payload"))
        raw_gate = payload["gate"]
        gate = GateResult(
            g0_passed=bool(raw_gate["g0_passed"]), p0_passed=bool(raw_gate["p0_passed"]),
            passed=bool(raw_gate["passed"]),
            failure_class=FailureClass(raw_gate.get("failure_class") or FailureClass.NONE.value),
            failure_reason=str(raw_gate.get("failure_reason", "")))
        meta = {"freecad_version": str(payload.get("freecad_version") or ""),
                "occt_version": str(payload.get("occt_version") or "")}
        if not gate.passed:
            return make_result(gate, **meta)
        details, scoring_failure = score_case(
            work_dir, payload["feature_tree"], n_samples=n_samples)
        if scoring_failure is not None:
            return make_result(scoring_failure, **meta)
        return make_result(gate, **meta, **details)

def evaluate_dataset(dataset_dir: str | Path, submission_dir: str | Path, out_dir: str | Path, *,
                     tiers: Sequence[str] | None = None, cases: Sequence[str] | None = None,
                     workers: int = 1, freecad_python: str | Path | None = None,
                     timeout_sec: float = 120.0, n_samples: int = 50000) -> tuple[list[CaseResult], dict[str, Any]]:
    """Evaluate a filtered manifest batch and write summary artifacts."""
    dataset_path = Path(dataset_dir)
    manifest_cases, manifest_sha256, dataset_name = load_manifest(dataset_path)
    tier_filter, case_filter = set(tiers) if tiers else None, set(cases) if cases else None
    selected = [case for case in manifest_cases if (tier_filter is None or case[1] in tier_filter)
                and (case_filter is None or case[0] in case_filter)]
    resolved = [(case_id, tier, dataset_path / step_rel,
                 resolve_submission_fcstd(Path(submission_dir), case_id))
                for case_id, tier, step_rel in selected]
    fc_python = find_freecad_python(freecad_python) if any(fcstd is not None for _, _, _, fcstd in resolved) else None

    def run_one(item: tuple[str, str, Path, Path | None]) -> CaseResult:
        case_id, tier, step_path, fcstd = item
        return evaluate_case(
            step_path, fcstd, case_id=case_id, tier=tier, timeout_sec=timeout_sec,
            n_samples=n_samples, _resolved_python=fc_python)

    if workers > 1:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            results = list(executor.map(run_one, resolved))
    else:
        results = [run_one(item) for item in resolved]
    summary = build_summary(results, dataset_name=dataset_name, manifest_sha256=manifest_sha256)
    write_summary_files(Path(out_dir), results, summary)
    return results, summary

def _aggregate(cases: list[CaseResult]) -> dict[str, float]:
    count = len(cases)
    if count == 0:
        return {key: 0.0 for key in _METRIC_KEYS}
    passed = sum(1 for case in cases if case.gate.passed)
    scores = {key: sum(float(getattr(case, key)) for case in cases) / count for key in _SCORE_KEYS}
    return {"gate_pass_rate": passed / count, **scores}

def _first_non_empty(results: list[CaseResult], attr: str) -> str:
    return next((str(value) for case in results if (value := getattr(case, attr))), "")

def _ordered_tiers(tier_names: set[str]) -> list[str]:
    return sorted(tier_names, key=lambda tier: (tier not in _TIER_ORDER, tier))

def build_summary(
    results: list[CaseResult], *, dataset_name: str = "REBench-STP", manifest_sha256: str = "",
    freecad_version: str = "", occt_version: str = "", scorer_version: str = "",
) -> dict[str, Any]:
    """Build anti-survivor-bias summary with full-set denominators."""
    freecad_version = freecad_version or _first_non_empty(results, "freecad_version")
    occt_version = occt_version or _first_non_empty(results, "occt_version")
    scorer_version = scorer_version or _first_non_empty(results, "scorer_version")
    total_cases = len(results)
    gate_pass_count = sum(1 for case in results if case.gate.passed)
    micro_all = _aggregate(results)
    grouped: dict[str, list[CaseResult]] = {}
    for case in results:
        if tier := (case.tier or "").strip():
            grouped.setdefault(tier, []).append(case)
    tiers: dict[str, dict[str, Any]] = {}
    for tier in _ordered_tiers(set(grouped)):
        tier_cases = grouped[tier]
        tiers[tier] = {"count": len(tier_cases),
                       "gate_pass_count": sum(1 for case in tier_cases if case.gate.passed),
                       **_aggregate(tier_cases)}
    macro_tier = ({key: sum(float(data[key]) for data in tiers.values()) / len(tiers)
                   for key in _METRIC_KEYS} if tiers else dict(micro_all))
    return {
        "dataset_name": dataset_name, "manifest_sha256": manifest_sha256,
        "freecad_version": freecad_version, "occt_version": occt_version,
        "scorer_version": scorer_version, "total_cases": total_cases,
        "gate_pass_count": gate_pass_count,
        "gate_pass_rate": gate_pass_count / total_cases if total_cases else 0.0,
        "micro_all": micro_all, "tiers": tiers, "macro_tier": macro_tier,
        "failure_class_counts": dict(Counter(case.gate.failure_class.value for case in results)),
    }

def _md_table(
    headers: Sequence[str], rows: Iterable[Sequence[Any]], *, align_right: bool = True,
    empty_row: Sequence[Any] | None = None,
) -> list[str]:
    body = [list(row) for row in rows]
    if not body and empty_row is not None:
        body = [list(empty_row)]
    separators = ["---"] + ["---:"] * (len(headers) - 1) if align_right else ["---"] * len(headers)
    lines = [f"| {' | '.join(headers)} |", f"| {' | '.join(separators)} |"]
    lines.extend(f"| {' | '.join(str(cell) for cell in row)} |" for row in body)
    return lines

def render_summary_markdown(summary: dict[str, Any]) -> str:
    """Render a concise Markdown report for a batch summary."""
    metadata_keys = ("dataset_name", "manifest_sha256", "freecad_version", "occt_version",
                     "scorer_version", "total_cases", "gate_pass_count", "gate_pass_rate")
    metadata_rows = [
        (key, f"{float(summary.get(key, '')):.4f}" if key == "gate_pass_rate" else summary.get(key, ""))
        for key in metadata_keys]
    macro, micro = summary.get("macro_tier", {}), summary.get("micro_all", {})
    overall_rows = [(key, f"{float(macro.get(key, 0.0)):.4f}", f"{float(micro.get(key, 0.0)):.4f}")
                    for key in _METRIC_KEYS]
    tier_rows = [
        (tier, tier_data.get("count", 0), tier_data.get("gate_pass_count", 0),
         *(f"{float(tier_data.get(key, 0.0)):.4f}" for key in _METRIC_KEYS))
        for tier, tier_data in summary.get("tiers", {}).items()]
    lines: list[str] = [
        f"# {summary.get('dataset_name', '')} Summary", "",
        "## Metadata", "",
        *_md_table(["Field", "Value"], metadata_rows, align_right=False), "",
        "## Overall (Macro-Tier vs Micro-All)", "",
        *_md_table(["Metric", "Macro-Tier", "Micro-All"], overall_rows), "",
        "## Tier Details", "",
        *_md_table(
            ["Tier", "Count", "Gate Pass Count", "Gate Pass Rate", "S_total",
             "S_geom", "S_param", "S_vol", "S_surf"],
            tier_rows), "",
        "## failure_class Distribution", "",
        *_md_table(
            ["failure_class", "count"], summary.get("failure_class_counts", {}).items(),
            empty_row=("(none)", 0)), "",
    ]
    return "\n".join(lines)

def write_summary_files(out_dir: Path, results: list[CaseResult], summary: dict[str, Any]) -> None:
    """Write results.jsonl, summary.json, and summary.md as UTF-8."""
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    result_lines = [json.dumps(asdict(case), ensure_ascii=False) for case in results]
    (directory / "results.jsonl").write_text(
        "\n".join(result_lines) + ("\n" if result_lines else ""), encoding="utf-8")
    (directory / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (directory / "summary.md").write_text(render_summary_markdown(summary), encoding="utf-8")

__all__ = ["find_freecad_python", "run_fc_worker", "load_manifest",
           "resolve_submission_fcstd", "evaluate_case", "evaluate_dataset",
           "build_summary", "render_summary_markdown", "write_summary_files"]
