"""L0 pure-stdlib data contracts for REBench-STP."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

__version__ = "0.0.1"


class FailureClass(str, Enum):
    NONE = "none"
    MISSING_FILE = "missing_file"
    OPEN_FAILED = "open_failed"
    NO_SOLID = "no_solid"
    MULTI_SOLID = "multi_solid"
    NON_POSITIVE_VOLUME = "non_positive_volume"
    BREP_INVALID = "brep_invalid"
    NON_WATERTIGHT = "non_watertight"
    NON_MANIFOLD_MESH = "non_manifold_mesh"
    NO_BODY = "no_body"
    MULTI_BODY = "multi_body"
    STRAY_SOLID = "stray_solid"
    DOCUMENT_ERROR = "document_error"
    TIP_MISMATCH = "tip_mismatch"
    DEAD_SOLID = "dead_solid"
    EMPTY_FEATURE_CHAIN = "empty_feature_chain"
    TIMEOUT = "timeout"
    WORKER_CRASH = "worker_crash"
    SOURCE_ERROR = "source_error"

@dataclass
class ResidualRegion:
    kind: str
    volume_mm3: float
    centroid_mm: tuple[float, float, float]

@dataclass
class VolumeResult:
    vol_iou: float
    r_miss: float
    r_extra: float
    missing_volume_mm3: float
    extra_volume_mm3: float
    missing_regions: list[ResidualRegion] = field(default_factory=list)
    extra_regions: list[ResidualRegion] = field(default_factory=list)

@dataclass
class SurfaceScoreResult:
    score: float
    s_f1: float
    s_hd: float
    f1_fine: float
    f1_mid: float
    f1_coarse: float
    hd_mm: float
    cd_mm: float
    p95_mm: float
    nc: float

@dataclass
class SketchInfo:
    dof: int
    has_error: bool
    num_geometries: int
    num_constraints: int
    num_block_constraints: int

@dataclass
class FeatureTreeInfo:
    sketches: list[SketchInfo]
    feature_types: list[str]
    n_valid_features: int
    n_empty_bodies: int
    n_orphan_objects: int

@dataclass
class ParametricScoreResult:
    score: float
    s_sketch: float | None
    s_clean: float
    sketch_scores: list[float]
    feature_type_counts: dict[str, int]

@dataclass
class GateResult:
    g0_passed: bool
    p0_passed: bool
    passed: bool
    failure_class: FailureClass = FailureClass.NONE
    failure_reason: str = ""

    @classmethod
    def fail(
        cls, failure_class: FailureClass, reason: str, *,
        g0_passed: bool = False, p0_passed: bool = False,
    ) -> GateResult:
        return cls(
            g0_passed=g0_passed, p0_passed=p0_passed, passed=False,
            failure_class=failure_class, failure_reason=reason,
        )

@dataclass
class CaseResult:
    case_id: str
    tier: str
    step_path: str
    fcstd_path: str
    gate: GateResult
    s_vol: float = 0.0
    s_surf: float = 0.0
    s_geom: float = 0.0
    s_param: float = 0.0
    s_total: float = 0.0
    volume_detail: VolumeResult | None = None
    surface_detail: SurfaceScoreResult | None = None
    parametric_detail: ParametricScoreResult | None = None
    runtime_sec: float = 0.0
    freecad_version: str = ""
    occt_version: str = ""
    scorer_version: str = ""
