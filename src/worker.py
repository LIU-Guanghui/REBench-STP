"""Zero-third-party isolated FreeCAD 1.1 worker for single-case evaluation."""

from __future__ import annotations

import argparse
import array
import dataclasses
import json
import math
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

_SRC_DIR = Path(__file__).resolve().parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from schema import FailureClass, FeatureTreeInfo, GateResult, SketchInfo

MODELING_FEATURE_TYPES: set[str] = {
    "PartDesign::Pad", "PartDesign::Pocket", "PartDesign::Revolution", "PartDesign::Groove",
    "PartDesign::Hole", "PartDesign::AdditiveBox", "PartDesign::AdditiveCylinder", "PartDesign::AdditiveSphere",
    "PartDesign::AdditiveCone", "PartDesign::AdditiveEllipsoid", "PartDesign::AdditiveTorus", "PartDesign::AdditivePrism",
    "PartDesign::SubtractiveBox", "PartDesign::SubtractiveCylinder", "PartDesign::AdditiveWedge", "PartDesign::Loft",
    "PartDesign::SubtractiveSphere", "PartDesign::SubtractiveCone", "PartDesign::SubtractiveEllipsoid", "PartDesign::Pipe",
    "PartDesign::SubtractiveTorus", "PartDesign::SubtractivePrism", "PartDesign::SubtractiveWedge", "PartDesign::Fillet",
    "PartDesign::AdditiveLoft", "PartDesign::SubtractiveLoft", "PartDesign::AdditivePipe", "PartDesign::SubtractivePipe",
    "PartDesign::AdditiveHelix", "PartDesign::SubtractiveHelix", "PartDesign::Helix", "PartDesign::Chamfer",
    "PartDesign::Draft", "PartDesign::Thickness", "PartDesign::LinearPattern", "PartDesign::PolarPattern",
    "PartDesign::Mirrored", "PartDesign::Scaled", "PartDesign::MultiTransform", "PartDesign::Boolean",
}
ALLOWED_FACE_LEAF_TYPES: set[str] = MODELING_FEATURE_TYPES | {"Sketcher::SketchObject"}
PASSTHROUGH_REF_TYPES: set[str] = {"PartDesign::FeatureBase", "PartDesign::ShapeBinder", "PartDesign::SubShapeBinder"}
DATUM_REF_TYPES: set[str] = {
    "App::Origin", "App::Plane", "App::Line", "App::Point", "App::LocalCoordinateSystem",
    "PartDesign::Origin", "PartDesign::Plane", "PartDesign::Line", "PartDesign::Point", "PartDesign::CoordinateSystem",
    "Part::Datum", "Part::DatumPlane", "Part::DatumLine", "Part::DatumPoint", "Part::LocalCoordinateSystem",
}

_EXCLUDED_ORPHAN_TYPES = DATUM_REF_TYPES | {
    "App::VarSet", "Spreadsheet::Sheet", "PartDesign::Body",
}

@dataclass
class DocObjectNode:
    name: str
    type_id: str
    has_solids: bool = False
    out_list_names: tuple[str, ...] = ()
    group_names: tuple[str, ...] = ()
    is_error: bool = False
    body_tip_name: str | None = None
    face_count: int = 0
    volume_mm3: float = 0.0

def closure(node: DocObjectNode, by_name: dict[str, DocObjectNode]) -> list[DocObjectNode]:
    seen, stack, result = set(), [node.name], []
    while stack:
        name = stack.pop()
        if name in seen or (current := by_name.get(name)) is None:
            continue
        seen.add(name)
        result.append(current)
        stack.extend(current.out_list_names)
        stack.extend(current.group_names)
    return result

def _has_valid_leaf(node: DocObjectNode, by_name: dict[str, DocObjectNode]) -> bool:
    seen, stack = {node.name}, list(node.out_list_names)
    while stack:
        dep = by_name.get(stack.pop())
        if dep is None or dep.name in seen:
            continue
        seen.add(dep.name)
        if dep.face_count > 0 and dep.type_id in ALLOWED_FACE_LEAF_TYPES:
            return True
        stack.extend(dep.out_list_names)
    return False

def evaluate_p0_gate(nodes: list[DocObjectNode]) -> tuple[GateResult, str | None]:
    """Apply the five ordered P0 structure gates and return the active Body name."""
    by_name = {node.name: node for node in nodes}
    body_nodes = [node for node in nodes if node.type_id == "PartDesign::Body"]
    nonempty = [node for node in body_nodes if node.has_solids or node.face_count > 0]
    if not nonempty:
        return GateResult.fail(FailureClass.NO_BODY, "no non-empty PartDesign::Body"), None
    if len(nonempty) > 1:
        return GateResult.fail(FailureClass.MULTI_BODY,
                               f"multiple non-empty PartDesign::Body objects: {', '.join(n.name for n in nonempty)}"), None
    active = nonempty[0]

    active_closure = closure(active, by_name)
    body_closure_names = {node.name for node in active_closure}
    for body in body_nodes:
        if body.name != active.name:
            body_closure_names.update(node.name for node in closure(body, by_name))
    for node in nodes:
        if node.type_id != "PartDesign::Body" and node.has_solids and node.name not in body_closure_names:
            return GateResult.fail(FailureClass.STRAY_SOLID, f"stray solid object '{node.name}' outside any Body"), None
    for node in nodes:
        if node.is_error:
            return GateResult.fail(FailureClass.DOCUMENT_ERROR, f"document object '{node.name}' is in Error/Invalid state"), None

    tip_name = active.body_tip_name
    if not tip_name:
        return GateResult.fail(FailureClass.TIP_MISMATCH, "active Body has no Tip"), None
    tip = by_name.get(tip_name)
    if tip is None:
        return GateResult.fail(FailureClass.TIP_MISMATCH, f"active Body Tip '{tip_name}' does not exist"), None
    if active.face_count != tip.face_count:
        return GateResult.fail(FailureClass.TIP_MISMATCH,
                               f"Body face_count {active.face_count} != Tip face_count {tip.face_count}"), None
    volume_tol = 1e-6 * max(abs(active.volume_mm3), abs(tip.volume_mm3), 1.0)
    if abs(active.volume_mm3 - tip.volume_mm3) > volume_tol:
        return GateResult.fail(FailureClass.TIP_MISMATCH,
                               f"Body volume {active.volume_mm3} != Tip volume {tip.volume_mm3}"), None

    for node in active_closure:
        if node.name == active.name or node.face_count <= 0 or node.type_id in DATUM_REF_TYPES:
            continue
        if node.type_id in PASSTHROUGH_REF_TYPES:
            if not _has_valid_leaf(node, by_name):
                reason = f"pass-through object '{node.name}' ({node.type_id}) has no valid native upstream face dependency"
                return GateResult.fail(FailureClass.DEAD_SOLID, reason), None
        elif node.type_id not in ALLOWED_FACE_LEAF_TYPES:
            reason = f"face-carrying object '{node.name}' of type '{node.type_id}' is not whitelisted"
            return GateResult.fail(FailureClass.DEAD_SOLID, reason), None
    direct_names = list(active.group_names) + list(active.out_list_names)
    if not any(name in by_name and by_name[name].type_id in MODELING_FEATURE_TYPES for name in direct_names):
        return GateResult.fail(FailureClass.EMPTY_FEATURE_CHAIN, "active Body contains no valid modeling feature"), None
    return GateResult(g0_passed=True, p0_passed=True, passed=True), active.name

def write_mesh_binary(path: str | Path, verts: Sequence[Sequence[float]], faces: Sequence[Sequence[int]]) -> None:
    """Write a raw little-endian binary mesh: header, float64 vertices, uint32 faces."""
    vert_array = array.array("d", (float(coord) for vert in verts for coord in vert))
    face_array = array.array("I", (int(index) for face in faces for index in face))
    if sys.byteorder != "little":
        vert_array.byteswap()
        face_array.byteswap()
    with open(path, "wb") as handle:
        handle.write(struct.pack("<QQ", len(verts), len(faces)))
        vert_array.tofile(handle)
        face_array.tofile(handle)

def _build_payload(
    freecad_version: str, occt_version: str, gate: GateResult, *,
    feature_tree: FeatureTreeInfo | None = None) -> dict:
    return {
        "freecad_version": freecad_version,
        "occt_version": occt_version,
        "gate": dataclasses.asdict(gate),
        "feature_tree": None if feature_tree is None else dataclasses.asdict(feature_tree),
    }

def _load_source_shape(step_path: Path, part_module) -> tuple[object | None, str]:
    shape = part_module.Shape()
    try:
        shape.read(str(step_path))
    except Exception as exc:
        return None, f"failed to read source STEP: {exc}"
    if shape.isNull():
        return None, "source STEP produced a null shape"
    solids = shape.Solids
    if len(solids) != 1:
        return None, f"source STEP must contain exactly 1 solid (got {len(solids)})"
    if not shape.isValid():
        return None, "source STEP shape failed isValid()"
    try:
        volume = float(shape.Volume)
    except Exception as exc:
        return None, f"failed to evaluate source STEP volume: {exc}"
    if not math.isfinite(volume) or volume <= 0.0:
        return None, f"source STEP volume must be positive (got {volume})"
    return shape, ""

def _safe_shape(obj):
    try:
        shape = None if obj is None else obj.Shape
    except Exception:
        return None
    return None if shape is None or shape.isNull() else shape

def _linked_names(linked) -> tuple[str, ...]:
    try:
        items = linked or ()
    except Exception:
        return ()
    return tuple(str(item.Name) for item in items if getattr(item, "Name", None))

def _collect_doc_nodes(doc) -> list[DocObjectNode]:
    nodes: list[DocObjectNode] = []
    for obj in doc.Objects:
        type_id = str(getattr(obj, "TypeId", ""))
        shape = _safe_shape(obj)
        face_count = len(shape.Faces) if shape is not None else 0
        has_solids = shape is not None and len(shape.Solids) > 0
        volume_mm3 = 0.0
        if has_solids:
            try:
                volume_mm3 = float(shape.Volume)
            except Exception:
                pass
        tip = getattr(obj, "Tip", None) if type_id == "PartDesign::Body" else None
        state = getattr(obj, "State", ()) or ()
        nodes.append(DocObjectNode(
            name=str(obj.Name), type_id=type_id, has_solids=has_solids,
            out_list_names=_linked_names(getattr(obj, "OutList", ())),
            group_names=_linked_names(getattr(obj, "Group", ())),
            is_error=any(str(t) in ("Error", "Invalid") for t in state),
            body_tip_name=getattr(tip, "Name", None) if tip is not None else None,
            face_count=face_count, volume_mm3=volume_mm3,
        ))
    return nodes

def _target_g0_failure(shape) -> tuple[FailureClass, str] | None:
    if shape is None:
        return FailureClass.NO_SOLID, "active Body has no shape"
    solids = shape.Solids
    if len(solids) == 0:
        return FailureClass.NO_SOLID, "active Body contains no solid"
    if len(solids) > 1:
        return FailureClass.MULTI_SOLID, f"active Body contains {len(solids)} solids"
    try:
        volume = float(shape.Volume)
    except Exception as exc:
        return FailureClass.NON_POSITIVE_VOLUME, f"failed to evaluate active Body volume: {exc}"
    if not math.isfinite(volume) or volume <= 0.0:
        return FailureClass.NON_POSITIVE_VOLUME, f"active Body volume must be positive (got {volume})"
    if not shape.isValid():
        return FailureClass.BREP_INVALID, "active Body shape failed isValid()"
    if (open_shell_count := sum(1 for shell in shape.Shells if not shell.isClosed())):
        return FailureClass.NON_WATERTIGHT, f"open_shell_count={open_shell_count}"
    return None

def _extract_sketch_info(sketch) -> SketchInfo:
    constraints = list(sketch.Constraints or ())
    geometry = list(sketch.Geometry or ())
    states = [str(token).lower() for token in (sketch.State or ())]
    solve_status = int(sketch.solve())
    fully_constrained = bool(sketch.FullyConstrained)
    has_error = (
        solve_status != 0 or bool(sketch.ConflictingConstraints or ())
        or bool(sketch.RedundantConstraints or ())
        or any("conflict" in s or "redundant" in s or s in ("error", "invalid") for s in states)
    )
    dof = int(sketch.DoF)
    if not fully_constrained and not has_error and dof <= 0:
        dof = 1
    return SketchInfo(
        dof=dof, has_error=has_error, num_geometries=len(geometry),
        num_constraints=len(constraints),
        num_block_constraints=sum(
            1 for c in constraints if bool(c.IsActive) and str(c.Type) == "Block"),
    )

def _extract_feature_tree(doc, nodes: list[DocObjectNode], active_body_name: str) -> FeatureTreeInfo:
    objects = list(doc.Objects)
    obj_by_name = {str(getattr(obj, "Name", "")): obj for obj in objects}
    node_by_name = {node.name: node for node in nodes}
    active_names = {node.name for node in closure(node_by_name[active_body_name], node_by_name)}
    active_features = [node for node in nodes if node.name in active_names
                       and node.type_id in MODELING_FEATURE_TYPES]
    referenced_sketches = {
        dep.name for feature in active_features for dep in closure(feature, node_by_name)
        if dep.type_id == "Sketcher::SketchObject"}
    sketch_nodes = [
        node for node in nodes if node.name in active_names
        and node.name in referenced_sketches and node.type_id == "Sketcher::SketchObject"
    ]
    modeling_sketches = [obj_by_name[node.name] for node in sketch_nodes]
    feature_names = {node.name for node in active_features}
    sketch_names = {node.name for node in sketch_nodes}
    referenced_names = {
        dep for node in nodes if node.type_id != "PartDesign::Body" for dep in node.out_list_names
    }
    n_empty_bodies = sum(
        1 for node in nodes if node.type_id == "PartDesign::Body"
        and node.name != active_body_name and not (node.has_solids or node.face_count > 0)
    )
    n_orphan_objects = sum(
        1 for node in nodes
        if node.type_id not in _EXCLUDED_ORPHAN_TYPES
        and (node.type_id == "Sketcher::SketchObject"
             or node.type_id.startswith(("PartDesign::", "Part::", "Mesh::")))
        and node.name not in feature_names and node.name not in sketch_names
        and node.name not in referenced_names
    )
    return FeatureTreeInfo(
        sketches=[_extract_sketch_info(obj) for obj in modeling_sketches],
        feature_types=[node.type_id for node in active_features],
        n_valid_features=len(active_features), n_empty_bodies=n_empty_bodies,
        n_orphan_objects=n_orphan_objects,
    )

def _evaluate_document(doc, source_shape, freecad_version: str, occt_version: str, out_dir: Path) -> dict:
    nodes = _collect_doc_nodes(doc)
    p0_gate, active_body_name = evaluate_p0_gate(nodes)
    if not p0_gate.passed:
        return _build_payload(freecad_version, occt_version, p0_gate)
    body_shape = _safe_shape(doc.getObject(active_body_name))
    g0_failure = _target_g0_failure(body_shape)
    if g0_failure is not None:
        failure_class, reason = g0_failure
        return _build_payload(
            freecad_version, occt_version,
            GateResult.fail(failure_class, reason, p0_passed=True))
    passed_gate = GateResult(g0_passed=True, p0_passed=True, passed=True)
    src_solid, tgt_solid = source_shape.Solids[0], body_shape.Solids[0]
    deflection = min(max(0.0005 * float(src_solid.BoundBox.DiagonalLength), 0.005), 0.05)
    src_raw_verts, src_faces = src_solid.tessellate(deflection)
    tgt_raw_verts, tgt_faces = tgt_solid.tessellate(deflection)
    write_mesh_binary(
        out_dir / "src_mesh.bin", [(v.x, v.y, v.z) for v in src_raw_verts], src_faces)
    write_mesh_binary(
        out_dir / "tgt_mesh.bin", [(v.x, v.y, v.z) for v in tgt_raw_verts], tgt_faces)
    feature_tree = _extract_feature_tree(doc, nodes, active_body_name)
    return _build_payload(
        freecad_version, occt_version, passed_gate, feature_tree=feature_tree)

def _run_worker(args) -> int:
    import FreeCAD
    import Part

    freecad_version = ".".join(str(part) for part in FreeCAD.Version()[:3])
    occt_version = str(getattr(Part, "OCC_VERSION", ""))
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    result_path = out_dir / "worker_result.json"

    def finish(payload: dict) -> int:
        result_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0

    def fail(failure_class: FailureClass, reason: str) -> int:
        return finish(_build_payload(
            freecad_version, occt_version, GateResult.fail(failure_class, reason)))

    source_shape, source_error = _load_source_shape(Path(args.step), Part)
    if source_shape is None:
        return fail(FailureClass.SOURCE_ERROR, source_error)
    fcstd_path = Path(args.fcstd)
    if not fcstd_path.is_file():
        return fail(FailureClass.MISSING_FILE, f"candidate FCStd not found: {fcstd_path}")
    doc = None
    try:
        try:
            doc = FreeCAD.openDocument(str(fcstd_path), hidden=True)
        except Exception as exc:
            return fail(FailureClass.OPEN_FAILED, f"failed to open FCStd: {exc}")
        if doc is None:
            return fail(FailureClass.OPEN_FAILED, "FreeCAD.openDocument returned no document")
        return finish(_evaluate_document(doc, source_shape, freecad_version, occt_version, out_dir))
    finally:
        if doc is not None:
            try:
                FreeCAD.closeDocument(doc.Name)
            except Exception:
                pass

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="REBench-STP isolated FreeCAD 1.1 worker")
    parser.add_argument("--step", required=True)
    parser.add_argument("--fcstd", required=True)
    parser.add_argument("--out-dir", required=True)
    return _run_worker(parser.parse_args(argv))

if __name__ == "__main__":
    sys.exit(main())
