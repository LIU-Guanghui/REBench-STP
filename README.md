# REBench-STP

[中文文档](docs/README.zh-CN.md)

**REBench-STP** (`v0.0.1`, `MIT`) is a deterministic, offline STEP-to-CAD scoring engine for evaluating native editable FreeCAD `1.1` `.FCStd` reconstructions against sourceless `.stp`/`.step` geometry (strictly in place, millimeters, never scaled or aligned).

- **Hugging Face Dataset (CC BY 4.0)**: https://huggingface.co/datasets/LIU-Guanghui/REBench-STP
- **GitHub Repository (MIT)**: https://github.com/LIU-Guanghui/REBench-STP

## 1. Overview & Architecture

`REBench-STP` scores a source history-free STEP solid $S$ and a candidate native FreeCAD `1.1` `.FCStd` document $T$ with three deterministic offline layers: a validity hard gate (`G0 + P0`), an in-place geometric similarity score ($S_{\text{geom}}$), and a static parametric quality score ($S_{\text{param}}$). Full scoring formulas and tolerance tables are embedded in [Scoring Specification](#3-scoring-specification).

### Two-Process Isolation

- The main Python process (`Python 3.11+`) depends only on `numpy`, `manifold3d`, and `point-cloud-utils`.
- Every FreeCAD `1.1` / OCCT call runs inside a dedicated subprocess, `src/worker.py`, which uses zero third-party dependencies and never calls `doc.recompute()`.
- The worker writes JSON metadata and raw little-endian mesh binaries; the main process enforces a per-case timeout and contains crashes in the gate result.

### Modules (`src/` — 5 flat modules)

| Module | Responsibility |
| :--- | :--- |
| `src/cli.py` | `rebench-stp` command-line interface for single-case and batch scoring |
| `src/evaluator.py` | Manifest loading, submission discovery, FreeCAD interpreter resolution, worker orchestration, summary aggregation |
| `src/schema.py` | Pure-standard-library data contracts, `FailureClass`, and version constant |
| `src/scorer.py` | Numerical scoring: mesh I/O, vertex welding, `manifold3d` checks, surface and volume scores, parametric scores, total score |
| `src/worker.py` | Isolated FreeCAD `1.1` / OCCT document inspection and mesh export (zero third-party dependencies) |

## 2. Installation & Quick Start

### Requirements

- Python `3.11+`
- FreeCAD `1.1` (provides the FreeCAD / OCCT Python bindings used by `src/worker.py`)

### Install

```bash
pip install git+https://github.com/LIU-Guanghui/REBench-STP.git
```

Or from a local clone:

```bash
git clone https://github.com/LIU-Guanghui/REBench-STP.git && cd REBench-STP && pip install -e .
```

### Download the Dataset

```bash
hf download LIU-Guanghui/REBench-STP --repo-type dataset --local-dir REBench-STP-data
```

The dataset contains 200 `.stp` benchmark cases across tiers `L1`–`L4` with `manifest.json`, `manifest.csv`, preview images, attribution, and license metadata.

### Run

Single-case scoring (writes one JSON result file):

```bash
rebench-stp case \
  --step ./REBench-STP-data/L1/L1_001/L1_001.stp \
  --fcstd ./submissions/agent/L1_001/output.FCStd \
  --out ./results/agent/L1_001.json \
  --timeout 120 \
  --freecad-python "C:\Program Files\FreeCAD 1.1\bin\python.exe"
```

Batch scoring (writes `results.jsonl`, `summary.json`, and `summary.md` under `--out`):

```bash
rebench-stp batch --dataset ./REBench-STP-data --submission ./submissions/agent --out ./results/agent \
  --tier L1,L2 --cases L1_001,L2_001 --workers 4 --timeout 120 \
  --freecad-python "C:\Program Files\FreeCAD 1.1\bin\python.exe"
```

CLI options:

- `case`: `--step` (required), `--fcstd` (required), `--out` (required), `--timeout` (default `120` seconds), `--freecad-python`.
- `batch`: `--dataset` (required), `--submission` (required), `--out` (required), `--tier` (comma-separated tier filter), `--cases` (comma-separated case ID filter), `--workers` (default `1`), `--timeout` (default `120` seconds), `--freecad-python`.

### Submission Directory Layouts

`resolve_submission_fcstd` discovers each candidate `.FCStd` in the following order:

1. `<submission>/<case_id>/output.FCStd`
2. `<submission>/cases/<case_id>/output.FCStd`
3. `<submission>/<case_id>.FCStd`

### FreeCAD Interpreter Discovery Priority

`find_freecad_python` checks candidates in this order and uses the first existing file:

1. Explicit `--freecad-python` path.
2. `FREECAD_PYTHON` environment variable.
3. Platform default:
   - Windows: `C:\Program Files\FreeCAD 1.1\bin\python.exe`, then `%LOCALAPPDATA%\Programs\FreeCAD 1.1\bin\python.exe`;
   - macOS: `/Applications/FreeCAD.app/Contents/Resources/bin/python`.
4. A `freecad-python` executable found on `PATH`.

## 3. Scoring Specification

For source history-free STEP solid $S$ and candidate native FreeCAD `1.1` `.FCStd` solid $T$, scoring is strictly **in-place** (millimeter absolute scale, never scaled or aligned) across three deterministic offline layers:

```mermaid
flowchart TD
    IN["Input: source.stp (S) + candidate.FCStd (T)"] --> G["Layer 1 · Hard Gates (G0 + P0)<br/>any failure zeroes S_total and skips geometry scoring"]
    G -->|Fail| Z["S_total = 0.0<br/>record failure_class and failure_reason"]
    G -->|Pass| L2["Layer 2 · In-Place Geometric Similarity S_geom ∈ [0, 1]<br/>0.50 × Surface S_surf (0.70 × 3-tier normal F1 + 0.30 × strict max HD)<br/>+ 0.50 × Volume S_vol (manifold3d closed-manifold IoU)"]
    L2 --> L3["Layer 3 · Static Parametric Quality S_param ∈ [0, 1]<br/>0.50 × Sketch Quality S_sketch (N/A renormalized when no sketch)<br/>+ 0.50 × Feature Tree Cleanliness s_clean"]
    L3 --> OUT["Total: S_total = S_geom × (0.80 + 0.20 × S_param)"]
```

### 3.1 Total Score

$$S_{\text{total}} = \begin{cases} 0, & \neg(G_0 \land P_0) \\ S_{\text{geom}} \cdot \big(0.80 + 0.20\,S_{\text{param}}\big), & G_0 \land P_0 \end{cases}$$

where:

$$S_{\text{geom}} = 0.50\,S_{\text{surf}} + 0.50\,S_{\text{vol}} \in [0, 1]$$

$$S_{\text{param}} = \begin{cases} s_{\text{clean}}, & \text{no participating modeling sketch } (S_{\text{sketch}} = \text{N/A}) \\ 0.50\,S_{\text{sketch}} + 0.50\,s_{\text{clean}}, & \text{at least 1 participating modeling sketch} \end{cases} \in [0, 1]$$

- **Multiplicative coupling**: geometry sets the score ceiling, so a clean parametric tree cannot compensate for wrong geometry. With full geometry, parametric quality still contributes `20%` of clear separation (`[0.80, 1.00]`).

### 3.2 Layer 1 — Validity Hard Gates (`G0 + P0`)

Execution order: file exists → source STEP validation → open `.FCStd` (with `doc.recompute()` forbidden) → `P0` structural gates → `G0` B-Rep gates → mesh welding and `manifold3d` manifold final check. Any failure zeroes the case and records a `FailureClass`.

#### `P0` · Feature and Anti-Dead-Solid Structural Gate (`worker.evaluate_p0_gate`)

Five ordered structural checks:

1. **Single non-empty `PartDesign::Body`**: exactly **1** non-empty `PartDesign::Body` (has solids or `face_count > 0`); empty `Body` objects may coexist and are penalized by `s_clean` in Layer 3.
   - Failure classes: `no_body`, `multi_body`.
2. **Zero stray solids**: every non-`PartDesign::Body` document object that carries solids must belong to some `Body`'s `OutList + Group` closure; document-level stray solids are rejected.
   - Failure class: `stray_solid`.
3. **Zero error objects in the whole document**: no object's `State` in `doc.Objects` may contain `"Error"` or `"Invalid"`.
   - Failure class: `document_error`.
4. **`Tip` ownership and geometric consistency**: the active `Body.Tip` exists and is valid, with
   - $\text{face\_count}(\text{Body}) = \text{face\_count}(\text{Tip})$;
   - $|V(\text{Body}) - V(\text{Tip})| \le 10^{-6}\cdot \max(|V(\text{Body})|, |V(\text{Tip})|, 1.0)$.
   - Failure class: `tip_mismatch`.
5. **Anti-dead-solid default-deny whitelist + non-empty feature chain**: walk the active `Body` closure over all non-datum face-bearing objects (excluding `App::Origin`/`Plane`/`Line`/`Point` and `PartDesign::*` datum classes):
   - **Allowed face-bearing leaves**: `Sketcher::SketchObject` and the 40 native `PartDesign` modeling features (`Pad`, `Pocket`, `Revolution`, `Groove`, `Hole`, all `Additive*`/`Subtractive*` primitives and lofts/sweeps/helices, `Fillet`, `Chamfer`, `Draft`, `Thickness`, `LinearPattern`, `PolarPattern`, `Mirrored`, `Scaled`, `MultiTransform`, `Boolean`);
   - **Allowed pass-through references**: `PartDesign::FeatureBase`, `PartDesign::ShapeBinder`, and `PartDesign::SubShapeBinder` are allowed only when recursive tracing through `OutList` finds an acyclic, non-empty upstream chain containing no non-whitelisted face-bearing object and at least one allowed face-bearing leaf;
   - Any other face-bearing object (such as `Part::Feature`, `Part::FeaturePython`, `Mesh::Feature`) is rejected as a dead solid (`dead_solid`);
   - The active `Body` direct `Group + OutList` must contain at least 1 whitelisted modeling feature, otherwise `empty_feature_chain`.

#### `G0` · Geometric Validity Hard Gate (`worker._target_g0_failure` + `scorer.build_manifold`)

1. **Readable file**: candidate `.FCStd` exists and `FreeCAD.openDocument(..., hidden=True)` returns a document (`missing_file` / `open_failed`).
2. **Single solid with positive volume**: active `Body.Shape` contains exactly **1** solid (`len(Solids) == 1`) with finite positive volume (`no_solid` / `multi_solid` / `non_positive_volume`).
3. **Valid B-Rep and closed shells**: `shape.isValid() == True` and `open_shell_count == 0` (`brep_invalid` / `non_watertight`).
4. **Closed oriented 2-manifold final check**: after tessellation and vertex welding:
   - vertex count $\ge 4$ and triangle count $\ge 4$;
   - no zero-area degenerate triangle: every triangle satisfies $\|(\mathbf{v}_1 - \mathbf{v}_0) \times (\mathbf{v}_2 - \mathbf{v}_0)\|_2 > 10^{-15}$;
   - `manifold3d.Manifold` construction raises no exception, has `status() == Error.NoError`, and produces signed mesh volume $V_{\text{mesh}} > 0$ (`non_manifold_mesh`).

> Other system-level failure classes: `source_error` (source STEP is not a single valid positive-volume solid or is non-manifold), `timeout` (worker timed out), and `worker_crash` (subprocess exited abnormally, produced invalid JSON, or `manifold3d` boolean failed). All checks passing records `none`.

### 3.3 Unified Mesh Discretization and Reference Scale

- **Tessellation deflection** (`worker._evaluate_document`): using the source solid's cached bounding-box diagonal $D_{\text{raw}}$ (mm), both source $S$ and target $T$ are tessellated with the same deflection:
  $$\text{deflection} = \mathrm{clip}\big(0.0005\,D_{\text{raw}},\; 0.005,\; 0.05\big)\text{ mm}$$
  Raw `(V, F)` arrays from `solid.tessellate(deflection)` are transferred to the main process as a little-endian binary stream (`<QQ` + `float64` vertices + `uint32` faces).
- **Vertex welding** (`scorer.weld_mesh_vertices`): round vertex coordinates to **7** decimal places ($10^{-7}\text{ mm}$), merge `-0.0`/`+0.0`, weld coincident vertices split across OCCT faces, and drop degenerate triangles with repeated vertex indices.
- **Reference diagonal $D$** (`scorer.score_surface`): from the tight bounding box $\mathbf{v}_{\min}, \mathbf{v}_{\max}$ of the welded source mesh vertices:
  $$D = \|\mathbf{v}_{\max} - \mathbf{v}_{\min}\|_2 \text{ (mm)}$$

### 3.4 Layer 2 — Strict In-Place Geometric Similarity ($S_{\text{geom}}$)

#### 3.4.1 Generic mapping: piecewise logarithmic ramp (`scorer.log_ramp_score`)

$$s(e;\; t_{\text{match}},\, t_{\text{far}}) = \begin{cases} 1, & e \le t_{\text{match}} \\ 0, & e \ge t_{\text{far}} \\ 1 - \dfrac{\log_{10}(e / t_{\text{match}})}{\log_{10}(t_{\text{far}} / t_{\text{match}})}, & t_{\text{match}} < e < t_{\text{far}} \end{cases}$$

#### 3.4.2 Surface geometric similarity $S_{\text{surf}}$ (weight `0.50` of $S_{\text{geom}}$)

1. **Area-uniform random sampling** (`scorer.sample_mesh_surface`):
   - triangle-area-weighted sampling with **`N = 50,000` points per side**;
   - source samples use fixed seed `20261218`, target samples use fixed seed `20261219`;
   - each sample carries the unit outward normal $\mathbf{n} \in \mathbb{S}^2$ of its source triangle.
2. **Exact Point-to-Mesh distance and normal matching** (`scorer.point_to_mesh_distance`):
   - the C++ `point-cloud-utils` library (`pcu.closest_points_on_mesh`) returns each sample's exact Euclidean distance $d_i$ to the nearest triangle of the other mesh and that triangle's unit outward normal $\hat{\mathbf{n}}_i$, with cosine $c_i = \mathbf{n}_i \cdot \hat{\mathbf{n}}_i$;
   - bidirectional distance/cosine sets are $(\mathcal{D}_{S\to T}, \mathcal{C}_{S\to T})$ and $(\mathcal{D}_{T\to S}, \mathcal{C}_{T\to S})$.
3. **Three-tier double-capped normal-constrained Surface $F_1$ (within-class weight `0.70`)**:
   - normal constraint: $\theta_{\max} = 20^\circ$ (i.e. $c_i \ge \cos 20^\circ \approx 0.93969$);
   - at distance threshold $\tau$, bidirectional recall, precision, and $F_1$ are:
     $$\text{Recall}(\tau) = \frac{1}{N}\sum_{i=1}^{N}\mathbb{I}\!\left(d^{(S\to T)}_i \le \tau \land c^{(S\to T)}_i \ge \cos 20^\circ\right)$$
     $$\text{Precision}(\tau) = \frac{1}{N}\sum_{j=1}^{N}\mathbb{I}\!\left(d^{(T\to S)}_j \le \tau \land c^{(T\to S)}_j \ge \cos 20^\circ\right)$$
     $$F_1(\tau) = \frac{2\,\text{Precision}(\tau)\,\text{Recall}(\tau)}{\text{Precision}(\tau) + \text{Recall}(\tau)}$$
   - three double-capped threshold tiers (avoiding runaway thresholds on large industrial parts), equally weighted:
     $$S_{F_1} = \frac{1}{3}\Big(F_1(\tau_1) + F_1(\tau_2) + F_1(\tau_3)\Big) \in [0, 1]$$

| Tier | Formula (mm) | `D = 50 mm` | `D = 150 mm` | `D = 400 mm` |
| :--- | :--- | :---: | :---: | :---: |
| Fine $\tau_1$ | $\mathrm{clip}(0.1\%\cdot D,\; 0.05,\; 0.20)$ | `0.05` | `0.15` | `0.20` |
| Mid $\tau_2$ | $\mathrm{clip}(0.5\%\cdot D,\; 0.20,\; 0.60)$ | `0.25` | `0.60` | `0.60` |
| Coarse $\tau_3$ | $\mathrm{clip}(2.0\%\cdot D,\; 0.80,\; 2.00)$ | `1.00` | `2.00` | `2.00` |

4. **Bidirectional strict 100% maximum Hausdorff distance $\text{HD}$ (within-class weight `0.30`)**:
   $$\text{HD} = \max\Big(\max \mathcal{D}_{S\to T},\; \max \mathcal{D}_{T\to S}\Big) \text{ (mm)}$$
   $$t_{\text{match}} = \mathrm{clip}(0.1\%\cdot D,\; 0.05,\; 0.25)\text{ mm}, \qquad t_{\text{far}} = \mathrm{clip}(3.0\%\cdot D,\; 1.0,\; 5.0)\text{ mm}$$
   $$S_{\text{HD}} = s(\text{HD};\; t_{\text{match}},\, t_{\text{far}}) \in [0, 1]$$

| HD tolerance | Formula (mm) | `D = 50 mm` | `D = 150 mm` | `D = 400 mm` |
| :--- | :--- | :---: | :---: | :---: |
| Full-score upper bound $t_{\text{match}}$ | $\mathrm{clip}(0.1\%\cdot D,\; 0.05,\; 0.25)$ | `0.05` | `0.15` | `0.25` |
| Zero-score upper bound $t_{\text{far}}$ | $\mathrm{clip}(3.0\%\cdot D,\; 1.0,\; 5.0)$ | `1.50` | `4.50` | `5.00` |

5. **Within-class aggregation and unscored diagnostics**:
   $$S_{\text{surf}} = 0.70\,S_{F_1} + 0.30\,S_{\text{HD}} \in [0, 1]$$
   - symmetric Chamfer distance: $\text{CD} = \tfrac{1}{2}\big(\overline{\mathcal{D}_{S\to T}} + \overline{\mathcal{D}_{T\to S}}\big)$;
   - bidirectional 95th-percentile distance: $\text{P95} = \mathrm{percentile}_{95}(\mathcal{D}_{S\to T} \cup \mathcal{D}_{T\to S})$;
   - mean normal consistency: $\text{NC} = \tfrac{1}{2}\big(\overline{\mathcal{C}_{S\to T}} + \overline{\mathcal{C}_{T\to S}}\big)$.

#### 3.4.3 Volume overlap $S_{\text{vol}}$ (weight `0.50` of $S_{\text{geom}}$, `scorer.score_volume`)

Reuses the closed manifold solids $(M_S, M_T)$ already validated by `G0`, with **`manifold3d`** mesh volume as the single source of truth:

1. **Bidirectional boolean differences and tolerance checks**:
   - compute $M_{\text{miss}} = M_S \setminus M_T$ and $M_{\text{extra}} = M_T \setminus M_S$, both with status `Error.NoError`;
   - compute $V_S = V(M_S)$, $V_T = V(M_T)$, $V_M = V(M_{\text{miss}})$, $V_E = V(M_{\text{extra}})$, and intersection estimates on both sides $V_{\cap,S} = V_S - V_M$, $V_{\cap,T} = V_T - V_E$;
   - all 6 quantities must be finite real numbers with $\min(V_M, V_E, V_{\cap,S}, V_{\cap,T}) \ge -\tau$, where $\tau = \max(10^{-4},\; 0.001\max(V_S, V_T))$.
2. **IoU and missing/extra volume ratios**:
   $$V_{\cap} = \mathrm{clip}\!\left(\frac{V_{\cap,S} + V_{\cap,T}}{2},\; 0,\; \min(V_S, V_T)\right), \qquad V_{\cup} = V_S + V_T - V_{\cap}$$
   $$S_{\text{vol}} = \text{IoU}(S, T) = \frac{V_{\cap}}{V_{\cup}} \in [0, 1]$$
   $$r_{\text{miss}} = \frac{\max(0, V_M)}{\max(V_S, 10^{-12})}, \qquad r_{\text{extra}} = \frac{\max(0, V_E)}{\max(V_T, 10^{-12})}$$
3. **Top-5 residual body diagnostics (unscored)**:
   - call `.decompose()` on $M_{\text{miss}}$ (label `MISSING`) and $M_{\text{extra}}$ (label `EXTRA`), drop noise fragments with volume $\le \max(10^{-3},\; 10^{-4}\,V_S)$, and take the 5 largest by volume;
   - compute each closed region's exact 3D centroid by the divergence theorem:
     $$\mathbf{c} = \frac{\sum_{t} \det(\mathbf{a}_t, \mathbf{b}_t, \mathbf{c}_t)\,(\mathbf{a}_t + \mathbf{b}_t + \mathbf{c}_t)}{4 \sum_{t} \det(\mathbf{a}_t, \mathbf{b}_t, \mathbf{c}_t)}$$

### 3.5 Layer 3 — Pure Static Parametric Quality ($S_{\text{param}}$)

Reads only the `.FCStd` feature tree and sketch objects statically; it does not rely on a reference tree and never executes `doc.recompute()`.

#### 3.5.1 Sketch quality $S_{\text{sketch}}$ (weight `0.50`; `N/A` for primitive-only models)

Counts only `Sketcher::SketchObject` items referenced by valid modeling features inside the active `Body`; unreferenced sketches are penalized as orphan objects. For each sketch $k$:

1. **Red cards force zero** ($s_k = 0$) on any of:
   - solve error (`sketch.solve() != 0` or `State` contains `"error"`/`"invalid"`);
   - conflicting constraints (`ConflictingConstraints` non-empty or `State` contains `"conflict"`);
   - redundant constraints (`RedundantConstraints` non-empty or `State` contains `"redundant"`);
   - zero constraints (`num_constraints == 0`).
2. **Degree-of-freedom normalization and geometry-scale decay**:
   - if no red card and `not sketch.FullyConstrained` with `DoF <= 0`, set $\text{DOF} = 1$;
   - normalize decay by the sketch geometry count $N_{\text{geom}}$ (`N_geom <= 4` reduces to $\frac{1}{1+\text{DOF}}$, avoiding a halved score for one missing DOF on complex sketches):
     $$c_k = \frac{1}{1 + \dfrac{\max(\text{DOF}, 0)}{\max(1.0,\; 0.25\,N_{\text{geom}})}}$$
   - *(examples: `N_geom = 4, DOF = 1 → c_k = 0.50`; `N_geom = 20, DOF = 1 → c_k = 0.833`; `N_geom = 20, DOF = 5 → c_k = 0.50`.)*
3. **`Block` constraint penalty**: count active (`IsActive == True`) `Block` constraints $n_{\text{block}}$:
   $$p_{\text{block}} = \min\!\left(1,\; \frac{n_{\text{block}}}{\max(N_{\text{geom}}, 1)}\right), \qquad s_k = c_k \cdot \max(0,\; 1 - p_{\text{block}})$$
4. **Aggregation**: $S_{\text{sketch}} = \frac{1}{K}\sum_{k=1}^{K} s_k$; when $K = 0$, record `None` / `N/A`, exempt it, and let $s_{\text{clean}}$ alone determine $S_{\text{param}}$.

#### 3.5.2 Feature tree cleanliness $s_{\text{clean}}$ (weight `0.50`)

- $N_{\text{valid}}$: number of whitelisted modeling features in the active `Body` closure;
- $n_{\text{empty}}$: number of empty `PartDesign::Body` objects other than the active `Body`;
- $n_{\text{orphan}}$: number of orphan sketches, orphan modeling features, or other `PartDesign::`/`Part::`/`Mesh::` objects not referenced by any valid feature/sketch (excluding datum classes, `App::VarSet`, `Spreadsheet::Sheet`, and `PartDesign::Body`).

$$s_{\text{clean}} = \frac{N_{\text{valid}}}{N_{\text{valid}} + n_{\text{empty}} + n_{\text{orphan}}} \in [0, 1]$$

- **Diagnostic field (unscored)**: `feature_type_counts` counts active features by `TypeId`.

### 3.6 Anti-Survivor-Bias Library Aggregation (`evaluator.build_summary`)

- **Full-denominator principle**: whether a case is missing, timed out, crashed, or fails a hard gate, its total/geometry/parameter scores are recorded as `0.0`, and the denominator is always all $M$ cases in the library or tier. Never average only passing samples.
- **Core summary metrics**:
  - **`Micro-All`**: arithmetic mean over all $M$ cases for `gate_pass_rate`, `s_total`, `s_geom`, `s_param`, `s_vol`, `s_surf`;
  - **`Tiers` (`L1`–`L4`)**: per-tier `count`, `gate_pass_count`, and means of the 6 metrics above;
  - **`Macro-Tier`**: equal-weight mean of the non-empty tier means (prevents `L1+L2` at 75% of cases from drowning out `L3`/`L4`);
  - **`failure_class_counts`**: failure attribution counts over all cases.

## 4. License & Citation

- **Code**: [MIT License](LICENSE).
- **Dataset**: `CC BY 4.0` on the Hugging Face dataset repository: https://huggingface.co/datasets/LIU-Guanghui/REBench-STP.

If you use REBench-STP, please cite:

```bibtex
@misc{liu2026rebenchstp,
  author = {Liu, Guanghui},
  title = {{REBench-STP}: A Deterministic Offline STEP-to-CAD Scoring Engine},
  year = {2026},
  version = {0.0.1},
  url = {https://github.com/LIU-Guanghui/REBench-STP},
  note = {Dataset: https://huggingface.co/datasets/LIU-Guanghui/REBench-STP}
}
```
