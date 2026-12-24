# REBench-STP

English | [简体中文](docs/README.zh-CN.md)

**REBench-STP** is an offline, deterministic STEP-to-CAD scoring engine for evaluating native FreeCAD parametric models (`.FCStd`) reconstructed from history-free `.stp` geometry.

**Hugging Face Dataset (CC BY 4.0):** https://huggingface.co/datasets/LIU-Guanghui/REBench-STP

## Installation and Setup

Requires **Python 3.11+** and **FreeCAD 1.1** (used for OCCT geometry and static feature-tree inspection; scoring runs in an isolated subprocess).

Clone the repository and install runtime dependencies:

```bash
git clone https://github.com/LIU-Guanghui/REBench-STP.git
cd REBench-STP
pip install numpy manifold3d point-cloud-utils
```

Download the benchmark dataset:

```bash
hf download LIU-Guanghui/REBench-STP --repo-type dataset --local-dir ./dataset
```

The benchmark contains 200 history-free closed single-solid `.stp` mechanical parts across four difficulty tiers L1–L4 (L1-70 / L2-80 / L3-40 / L4-10), along with isometric previews and a `manifest.json` provenance index.

## Quick Start

### Single-Case Evaluation (`case`)

Score a single `.FCStd` model and write one JSON result file:

```bash
python src/cli.py case --step ./dataset/L1/L1_001/L1_001.stp 
                       --fcstd ./submissions/agent/L1_001/output.FCStd 
                       --out ./results/agent/L1_001.json
```

| Option | Description |
| :--- | :--- |
| `--step` | Path to the source `.stp` file (required) |
| `--fcstd` | Path to the candidate `.FCStd` file (required) |
| `--out` | Output path for the result JSON file (required) |
| `--timeout` | Per-case timeout in seconds, default `120` |
| `--freecad-python` | Optional path to FreeCAD Python; auto-discovered if omitted |

### Batch Evaluation (`batch`)

Evaluate the dataset listed in `manifest.json` and write `results.jsonl`, `summary.json`, and `summary.md` under `--out`:

```bash
python src/cli.py batch --dataset ./dataset 
                        --submission ./submissions/agent 
                        --out ./results/agent 
                        --workers 4
```

| Option | Description |
| :--- | :--- |
| `--dataset` | Path to the dataset root directory containing `manifest.json` (required) |
| `--submission` | Path to the submission directory (required; supports `<case_id>.FCStd` or `<case_id>/output.FCStd`) |
| `--out` | Output directory for evaluation results (required) |
| `--tier` | Optional comma-separated tier filter (e.g., `L1,L2`) |
| `--cases` | Optional comma-separated case ID filter (e.g., `L1_001,L2_001`) |
| `--workers` | Number of parallel worker processes, default `1` |
| `--timeout` | Per-case timeout in seconds, default `120` |
| `--freecad-python` | Optional path to FreeCAD Python; auto-discovered if omitted |

## Scoring Specification

Each candidate native `.FCStd` solid $T$ is scored deterministically against its history-free `.stp` reference solid $S$ across three layers:

### Total Score

$$S_{\text{total}} = \begin{cases} 0, & \text{any pre-check fails} \\ S_{\text{geom}} \cdot \big(0.80 + 0.20\,S_{\text{param}}\big), & \text{all pre-checks pass} \end{cases}$$

$$S_{\text{geom}} = 0.50\,S_{\text{surf}} + 0.50\,S_{\text{vol}}, \qquad S_{\text{param}} = \begin{cases} s_{\text{clean}}, & \text{no participating sketch} \\ 0.50\,S_{\text{sketch}} + 0.50\,s_{\text{clean}}, & \text{with participating sketches} \end{cases}$$

### Layer 1: Validity Checks (P0 + G0)

If any check fails, $S_{\text{total}} = 0$, subsequent scoring is skipped, and the failure reason is recorded:

- **Structural Check (P0):** Verifies that the file is a valid editable parametric feature tree rather than an imported dead solid—the document must contain exactly 1 active modeling body (PartDesign::Body), no stray solids or error objects, geometric consistency between the final Tip and Body, and geometry built solely from native PartDesign features and sketches.
- **Geometric Check (G0):** Verifies that the reconstructed geometry itself is valid—the file must be readable, contain exactly 1 closed single solid with positive volume, have valid B-Rep topology with no open shells, and tessellate to a closed oriented 2-manifold mesh.

### Layer 2: In-Place Geometric Similarity ($S_{\text{geom}}$)

- **Surface Similarity $S_{\text{surf}}$ (weight 0.50):** Uniformly samples both surfaces and computes exact bidirectional Point-to-Mesh distances and normal alignment:
  $$S_{\text{surf}} = 0.70\,S_{F_1} + 0.30\,S_{\text{HD}}$$
  - **$S_{F_1}$:** Equal-weight mean of bidirectional surface $F_1$ across fine, medium, and coarse adaptive distance tolerances under a $20^\circ$ surface normal angle constraint.
  - **$S_{\text{HD}}$:** Bidirectional maximum Hausdorff distance (sensitive to missing features or positional offsets), mapped via logarithmic decay into $[0, 1]$.
- **Volume Overlap $S_{\text{vol}}$ (weight 0.50):** Bidirectional boolean IoU of the closed manifold solids in manifold3d:
  $$S_{\text{vol}} = \frac{V(S \cap T)}{V(S \cup T)}$$

### Layer 3: Static Parametric Quality ($S_{\text{param}}$)

- **Sketch Quality $S_{\text{sketch}}$:** Evaluates constraint completeness for each sketch referenced in modeling—any sketch with solve errors, conflicting or redundant constraints, or zero constraints scores 0; otherwise each sketch is scored from its remaining degrees of freedom $\text{DOF}$ (normalized by geometry count $N_{\text{geom}}$) and the fraction of Block constraints, then averaged (primitive-only parts without sketches are exempt and scored by $s_{\text{clean}}$ alone):
  $$c_k = \frac{1}{1 + \dfrac{\max(\text{DOF}, 0)}{\max(1.0,\; 0.25\,N_{\text{geom}})}}, \qquad s_k = c_k \cdot \max\!\left(0,\; 1 - \frac{n_{\text{block}}}{\max(N_{\text{geom}}, 1)}\right)$$
- **Feature Tree Cleanliness $s_{\text{clean}}$:** Measures how clean the feature tree is, computed as the ratio of valid modeling features $N_{\text{valid}}$ to all relevant objects including extra empty Body objects $n_{\text{empty}}$ and unreferenced orphan objects $n_{\text{orphan}}$:
  $$s_{\text{clean}} = \frac{N_{\text{valid}}}{N_{\text{valid}} + n_{\text{empty}} + n_{\text{orphan}}}$$
- **Feature Modeling & Parametric Rationality (Planned):** The same part can often be built by multiple valid feature trees that still differ substantially in feature decomposition, modeling order, parameter coupling, and editability. The current version evaluates sketch constraints and feature-tree cleanliness; finer-grained feature modeling quality metrics are planned for future releases.

### Batch Aggregation

Batch evaluation uses a **full-denominator** protocol: missing submissions, timeouts, crashes, and pre-check failures all receive 0.0. **Micro-All** averages across all cases in the dataset, and **Macro-Tier** averages equally across the L1–L4 tier means.

## License

[MIT License](LICENSE)
