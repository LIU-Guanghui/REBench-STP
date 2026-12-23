"""L1 numerical and parametric scorer: mesh I/O, manifold3d G0/2c, 2b/3a/3b, total score."""

from __future__ import annotations

import math
import struct
from collections import Counter
from pathlib import Path
from typing import Any

import manifold3d
import numpy as np
import point_cloud_utils as pcu

from schema import (
    FailureClass, FeatureTreeInfo, GateResult, ParametricScoreResult, ResidualRegion,
    SketchInfo, SurfaceScoreResult, VolumeResult,
)

def read_mesh_binary(path: str | Path) -> tuple[np.ndarray, np.ndarray]:
    """Read a raw little-endian mesh binary into (float64 vertices, int64 faces)."""
    raw = Path(path).read_bytes()
    if len(raw) < 16:
        raise ValueError(f"invalid mesh binary header: {path}")
    n_verts, n_faces = struct.unpack_from("<QQ", raw)
    if len(raw) != 16 + 24 * n_verts + 12 * n_faces:
        raise ValueError(f"truncated mesh binary: {path}")
    verts = np.frombuffer(raw, "<f8", count=3 * n_verts, offset=16).reshape(n_verts, 3).astype(np.float64)
    faces = np.frombuffer(raw, "<u4", count=3 * n_faces, offset=16 + 24 * n_verts).reshape(n_faces, 3).astype(np.int64)
    return verts, faces

def weld_mesh_vertices(verts: np.ndarray, faces: np.ndarray, decimals: int = 7) -> tuple[np.ndarray, np.ndarray]:
    """Weld rounded duplicate vertices and drop degenerate triangles."""
    vertices, triangles = np.asarray(verts, dtype=np.float64).reshape(-1, 3), np.asarray(faces, dtype=np.int64).reshape(-1, 3)
    if len(vertices) == 0:
        return np.empty((0, 3), dtype=np.float64), np.empty((0, 3), dtype=np.int64)
    welded, inverse = np.unique(np.round(vertices, decimals) + 0.0, axis=0, return_inverse=True)
    remapped = inverse.reshape(-1)[triangles]
    a, b, c = remapped[:, 0], remapped[:, 1], remapped[:, 2]
    return welded.astype(np.float64), remapped[(a != b) & (b != c) & (c != a)].astype(np.int64)

def build_manifold(verts: np.ndarray, faces: np.ndarray) -> tuple[manifold3d.Manifold | None, str]:
    """Construct a manifold3d solid and enforce G0 manifold/positive-volume checks."""
    vertices, triangles = np.asarray(verts, dtype=np.float64), np.asarray(faces, dtype=np.int64)
    if len(vertices) < 4 or len(triangles) < 4:
        return None, "fewer than 4 vertices or faces"
    tri = vertices[triangles]
    cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    if np.any(np.linalg.norm(cross, axis=1) <= 1e-15):
        return None, "degenerate zero-area triangle"
    try:
        solid = manifold3d.Manifold(manifold3d.Mesh(
            vert_properties=np.ascontiguousarray(vertices, dtype=np.float64),
            tri_verts=np.ascontiguousarray(triangles, dtype=np.uint32)))
    except manifold3d.ManifoldError as exc:
        return None, f"manifold construction failed: {exc}"
    if solid.status() != manifold3d.Error.NoError or float(solid.volume()) <= 0.0:
        return None, f"manifold status={solid.status()} volume={solid.volume():.6g}"
    return solid, ""

def _manifold_centroid(solid: manifold3d.Manifold) -> tuple[float, float, float]:
    mesh = solid.to_mesh64()
    vertices, faces = np.asarray(mesh.vert_properties, dtype=np.float64)[:, :3], np.asarray(mesh.tri_verts, dtype=np.int64)
    if len(vertices) == 0 or len(faces) == 0:
        return (0.0, 0.0, 0.0)
    tri = vertices[faces]
    determinants = np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2]))
    det_sum = float(determinants.sum())
    center = (0.5 * (vertices.min(axis=0) + vertices.max(axis=0)) if abs(det_sum) <= 1e-12
              else (determinants[:, None] * tri.sum(axis=1)).sum(axis=0) / (4.0 * det_sum))
    return float(center[0]), float(center[1]), float(center[2])

def _extract_regions(residual: manifold3d.Manifold, kind: str, min_volume: float, top_k: int) -> list[ResidualRegion]:
    components = [(v, c) for c in residual.decompose() if (v := float(c.volume())) > min_volume]
    components.sort(key=lambda item: item[0], reverse=True)
    return [ResidualRegion(kind=kind, volume_mm3=v, centroid_mm=_manifold_centroid(c)) for v, c in components[:top_k]]

def score_volume(
    m_src: manifold3d.Manifold, m_tgt: manifold3d.Manifold, top_k: int = 5,
) -> tuple[VolumeResult | None, str]:
    """Compute 2c volume IoU, residual volume ratios, and Top-k residual regions."""
    v_src, v_tgt = float(m_src.volume()), float(m_tgt.volume())
    try:
        missing, extra = m_src - m_tgt, m_tgt - m_src
    except manifold3d.ManifoldError as exc:
        return None, f"manifold boolean failed: {exc}"
    if missing.status() != manifold3d.Error.NoError or extra.status() != manifold3d.Error.NoError:
        return None, f"manifold boolean error: missing={missing.status()} extra={extra.status()}"
    v_missing, v_extra = float(missing.volume()), float(extra.volume())
    tau = max(1e-4, 0.001 * max(v_src, v_tgt))
    v_inter_s, v_inter_t = v_src - v_missing, v_tgt - v_extra
    if not all(math.isfinite(v) for v in (v_src, v_tgt, v_missing, v_extra, v_inter_s, v_inter_t)):
        return None, "non-finite boolean volume"
    if min(v_missing, v_extra, v_inter_s, v_inter_t) < -tau:
        return None, "negative boolean volume beyond tolerance"
    v_inter = min(max(0.5 * (v_inter_s + v_inter_t), 0.0), min(v_src, v_tgt))
    union = v_src + v_tgt - v_inter
    vol_iou = v_inter / union if union > 0.0 else 0.0
    r_miss, r_extra = max(0.0, v_missing) / max(v_src, 1e-12), max(0.0, v_extra) / max(v_tgt, 1e-12)
    min_noise = max(1e-3, 1e-4 * v_src)
    try:
        missing_regions = _extract_regions(missing, "MISSING", min_noise, top_k)
        extra_regions = _extract_regions(extra, "EXTRA", min_noise, top_k)
    except manifold3d.ManifoldError as exc:
        return None, f"manifold decompose failed: {exc}"
    return VolumeResult(
        vol_iou=float(vol_iou), r_miss=float(r_miss), r_extra=float(r_extra),
        missing_volume_mm3=max(0.0, v_missing), extra_volume_mm3=max(0.0, v_extra),
        missing_regions=missing_regions, extra_regions=extra_regions), ""

def log_ramp_score(error: float, t_match: float, t_far: float) -> float:
    """Piecewise logarithmic ramp from 1.0 at t_match to 0.0 at t_far."""
    if error <= t_match:
        return 1.0
    if error >= t_far:
        return 0.0
    return 1.0 - math.log10(error / t_match) / math.log10(t_far / t_match)

def _face_unit_normals(verts: np.ndarray, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return per-face unit normals and triangle areas for a mesh."""
    triangles = np.asarray(verts, dtype=np.float64)[np.asarray(faces, dtype=np.int64)]
    cross = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    lengths = np.linalg.norm(cross, axis=1)
    unit = cross / np.where(lengths > 0.0, lengths, 1.0)[:, None]
    return unit, 0.5 * lengths

def _sample_mesh_surface(
    verts: np.ndarray, faces: np.ndarray, unit_normals: np.ndarray, areas: np.ndarray,
    n_samples: int, seed: int,
) -> tuple[np.ndarray, np.ndarray]:
    triangles = np.asarray(verts, dtype=np.float64)[np.asarray(faces, dtype=np.int64)]
    total_area = float(areas.sum())
    if total_area <= 0.0:
        return np.empty((0, 3), dtype=np.float64), np.empty((0, 3), dtype=np.float64)
    rng = np.random.default_rng(seed)
    face_indices = rng.choice(len(triangles), size=n_samples, p=areas / total_area)
    u, v = rng.random(n_samples), rng.random(n_samples)
    reflect = u + v > 1.0
    u[reflect], v[reflect] = 1.0 - u[reflect], 1.0 - v[reflect]
    chosen = triangles[face_indices]
    points = chosen[:, 0] + u[:, None] * (chosen[:, 1] - chosen[:, 0]) + v[:, None] * (chosen[:, 2] - chosen[:, 0])
    return points, unit_normals[face_indices]

def sample_mesh_surface(verts: np.ndarray, faces: np.ndarray, n_samples: int = 50000, seed: int = 20261218) -> tuple[np.ndarray, np.ndarray]:
    """Uniformly sample points and unit outward normals over triangle areas."""
    unit_normals, areas = _face_unit_normals(verts, faces)
    return _sample_mesh_surface(verts, faces, unit_normals, areas, n_samples, seed)

def _nearest_mesh(
    points: np.ndarray, vertices: np.ndarray, faces: np.ndarray, unit_normals: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    query = np.asarray(points, dtype=np.float64)
    n_points = len(query)
    if n_points == 0:
        return np.empty(0, dtype=np.float64), np.empty((0, 3), dtype=np.float64)
    if len(faces) == 0 or len(vertices) == 0:
        return np.full(n_points, np.inf), np.zeros((n_points, 3))
    batch = np.ascontiguousarray(query, dtype=np.float64)
    if n_points == 1:
        batch = np.vstack((batch, batch))  # pcu misreads a single-row query; duplicate and slice below
    dists, fid, _ = pcu.closest_points_on_mesh(
        batch, np.ascontiguousarray(vertices, dtype=np.float64), np.ascontiguousarray(faces, dtype=np.int64))
    dists = np.atleast_1d(dists).astype(np.float64)[:n_points]
    fid = np.atleast_1d(fid).astype(np.int64)[:n_points]
    return dists, unit_normals[fid]

def point_to_mesh_distance(points: np.ndarray, target_verts: np.ndarray, target_faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Exact point-to-nearest-triangle distance and that triangle's unit outward normal."""
    vertices, faces = np.asarray(target_verts, dtype=np.float64), np.asarray(target_faces, dtype=np.int64)
    unit_normals, _ = _face_unit_normals(vertices, faces)
    return _nearest_mesh(points, vertices, faces, unit_normals)

def _f1_at_tau(d_s2t: np.ndarray, cos_s2t: np.ndarray, d_t2s: np.ndarray, cos_t2s: np.ndarray, tau: float, cos_threshold: float) -> float:
    if d_s2t.size == 0 or d_t2s.size == 0:
        return 0.0
    recall = np.count_nonzero((d_s2t <= tau) & (cos_s2t >= cos_threshold)) / d_s2t.size
    precision = np.count_nonzero((d_t2s <= tau) & (cos_t2s >= cos_threshold)) / d_t2s.size
    denominator = precision + recall
    return float(2.0 * precision * recall / denominator) if denominator > 0.0 else 0.0

def score_surface(
    src_verts: np.ndarray, src_faces: np.ndarray, tgt_verts: np.ndarray, tgt_faces: np.ndarray,
    ref_diagonal_mm: float | None = None, *, n_samples: int = 50000, seed: int = 20261218,
) -> SurfaceScoreResult:
    """Score 2b surface similarity using normal-constrained F1 and strict max HD."""
    src_v, src_f = np.asarray(src_verts, dtype=np.float64), np.asarray(src_faces, dtype=np.int64)
    tgt_v, tgt_f = np.asarray(tgt_verts, dtype=np.float64), np.asarray(tgt_faces, dtype=np.int64)
    diagonal = (float(np.linalg.norm(src_v.max(axis=0) - src_v.min(axis=0)))
                if ref_diagonal_mm is None else float(ref_diagonal_mm))
    src_unit, src_areas = _face_unit_normals(src_v, src_f)
    tgt_unit, tgt_areas = _face_unit_normals(tgt_v, tgt_f)
    src_points, src_normals = _sample_mesh_surface(src_v, src_f, src_unit, src_areas, n_samples, seed)
    tgt_points, tgt_normals = _sample_mesh_surface(tgt_v, tgt_f, tgt_unit, tgt_areas, n_samples, seed + 1)
    d_s2t, matched_tgt_normals = _nearest_mesh(src_points, tgt_v, tgt_f, tgt_unit)
    d_t2s, matched_src_normals = _nearest_mesh(tgt_points, src_v, src_f, src_unit)
    cos_s2t = np.einsum("ij,ij->i", src_normals, matched_tgt_normals)
    cos_t2s = np.einsum("ij,ij->i", tgt_normals, matched_src_normals)
    taus = (
        min(max(0.001 * diagonal, 0.05), 0.20),
        min(max(0.005 * diagonal, 0.20), 0.60),
        min(max(0.020 * diagonal, 0.80), 2.00),
    )
    cos_threshold = math.cos(math.radians(20.0))
    f1_fine, f1_mid, f1_coarse = (
        _f1_at_tau(d_s2t, cos_s2t, d_t2s, cos_t2s, tau, cos_threshold) for tau in taus
    )
    s_f1 = (f1_fine + f1_mid + f1_coarse) / 3.0
    if d_s2t.size and d_t2s.size:
        hd_mm = float(max(float(d_s2t.max()), float(d_t2s.max())))
        cd_mm = float(0.5 * (float(d_s2t.mean()) + float(d_t2s.mean())))
        p95_mm = float(np.percentile(np.concatenate((d_s2t, d_t2s)), 95.0))
        nc = float(0.5 * (float(cos_s2t.mean()) + float(cos_t2s.mean())))
    else:
        hd_mm = cd_mm = p95_mm = nc = 0.0
    s_hd = log_ramp_score(
        hd_mm,
        min(max(0.001 * diagonal, 0.05), 0.25),
        min(max(0.030 * diagonal, 1.0), 5.0),
    )
    return SurfaceScoreResult(
        score=0.70 * s_f1 + 0.30 * s_hd, s_f1=s_f1, s_hd=s_hd, f1_fine=f1_fine, f1_mid=f1_mid,
        f1_coarse=f1_coarse, hd_mm=hd_mm, cd_mm=cd_mm, p95_mm=p95_mm, nc=nc,
    )

def score_sketch(sketch: SketchInfo) -> float:
    """Score one sketch: red cards zero, completeness, and Block penalty."""
    if sketch.has_error or sketch.num_constraints == 0:
        return 0.0
    c_k = 1.0 / (1.0 + max(sketch.dof, 0) / max(1.0, 0.25 * sketch.num_geometries))
    p_block = min(1.0, sketch.num_block_constraints / max(sketch.num_geometries, 1))
    return c_k * max(0.0, 1.0 - p_block)

def score_parametric(tree: FeatureTreeInfo) -> ParametricScoreResult:
    """Score layer-3 sketch quality and feature-tree cleanliness."""
    sketch_scores = [score_sketch(sketch) for sketch in tree.sketches]
    s_sketch = sum(sketch_scores) / len(sketch_scores) if sketch_scores else None
    clean_total = tree.n_valid_features + tree.n_empty_bodies + tree.n_orphan_objects
    s_clean = tree.n_valid_features / clean_total if clean_total > 0 else 0.0
    s_param = s_clean if s_sketch is None else 0.50 * s_sketch + 0.50 * s_clean
    return ParametricScoreResult(
        score=s_param, s_sketch=s_sketch, s_clean=s_clean, sketch_scores=sketch_scores,
        feature_type_counts=dict(Counter(tree.feature_types)),
    )

def compute_geom_score(s_surf: float, s_vol: float) -> float:
    return 0.50 * s_surf + 0.50 * s_vol

def compute_total_score(gate_passed: bool, s_geom: float, s_param: float) -> float:
    return s_geom * (0.80 + 0.20 * s_param) if gate_passed else 0.0

def score_case(
    work_dir: Path, raw_tree: dict[str, Any], *, n_samples: int = 50000,
) -> tuple[dict[str, Any] | None, GateResult | None]:
    """Score a worker output directory end to end, returning details or a failure gate."""
    src_verts, src_faces = weld_mesh_vertices(*read_mesh_binary(work_dir / "src_mesh.bin"))
    tgt_verts, tgt_faces = weld_mesh_vertices(*read_mesh_binary(work_dir / "tgt_mesh.bin"))
    m_tgt, reason = build_manifold(tgt_verts, tgt_faces)
    if m_tgt is None:
        return None, GateResult.fail(FailureClass.NON_MANIFOLD_MESH, reason, p0_passed=True)
    m_src, reason = build_manifold(src_verts, src_faces)
    if m_src is None:
        return None, GateResult.fail(FailureClass.SOURCE_ERROR, f"source mesh non-manifold: {reason}")
    surface_detail = score_surface(src_verts, src_faces, tgt_verts, tgt_faces, n_samples=n_samples)
    volume_detail, vol_err = score_volume(m_src, m_tgt)
    if volume_detail is None:
        return None, GateResult.fail(FailureClass.WORKER_CRASH, f"manifold3d: {vol_err}")
    feature_tree = FeatureTreeInfo(
        sketches=[SketchInfo(**s) for s in raw_tree["sketches"]],
        feature_types=list(raw_tree["feature_types"]),
        n_valid_features=int(raw_tree["n_valid_features"]),
        n_empty_bodies=int(raw_tree["n_empty_bodies"]),
        n_orphan_objects=int(raw_tree["n_orphan_objects"]),
    )
    parametric_detail = score_parametric(feature_tree)
    s_geom = compute_geom_score(surface_detail.score, volume_detail.vol_iou)
    s_total = compute_total_score(True, s_geom, parametric_detail.score)
    return {
        "s_vol": volume_detail.vol_iou,
        "s_surf": surface_detail.score,
        "s_geom": s_geom,
        "s_param": parametric_detail.score,
        "s_total": s_total,
        "volume_detail": volume_detail,
        "surface_detail": surface_detail,
        "parametric_detail": parametric_detail,
    }, None

__all__ = [
    "read_mesh_binary", "weld_mesh_vertices", "build_manifold", "score_volume",
    "log_ramp_score", "sample_mesh_surface", "point_to_mesh_distance", "score_surface",
    "score_sketch", "score_parametric", "compute_geom_score", "compute_total_score",
    "score_case",
]
