# REBench-STP

[English](../README.md)

**REBench-STP**（`v0.0.1`，`MIT`）是一个离线、确定性的 STEP-to-CAD 评分引擎，用于将原生可编辑的 FreeCAD `1.1` `.FCStd` 重建结果与无历史 STEP（`.stp`/`.step`）源几何进行严格原位（毫米绝对尺度，永不缩放或对齐）对比评分。

- **Hugging Face 数据集（CC BY 4.0）**：https://huggingface.co/datasets/LIU-Guanghui/REBench-STP
- **GitHub 仓库（MIT）**：https://github.com/LIU-Guanghui/REBench-STP

## 1. 概述与架构

`REBench-STP` 通过三个确定性离线层对源无历史 STEP 实体 $S$ 与候选原生 FreeCAD `1.1` `.FCStd` 文档 $T$ 打分：有效性硬门禁（`G0 + P0`）、严格原位几何相似度（$S_{\text{geom}}$）和纯静态参数化质量（$S_{\text{param}}$）。全部评分公式与容差表已内嵌于[评分规范](#3-评分规范)。

### 双进程隔离

- 主 Python 进程（`Python 3.11+`）仅依赖 `numpy`、`manifold3d` 与 `point-cloud-utils`。
- 所有 FreeCAD `1.1` / OCCT 调用均运行在独立子进程 `src/worker.py` 中；该子进程零第三方依赖，且严禁调用 `doc.recompute()`。
- worker 输出 JSON 元数据与原始小端二进制网格；主进程负责单题超时控制并将崩溃封装为门禁失败结果。

### 模块划分（`src/` 共 5 个扁平模块）

| 模块 | 职责 |
| :--- | :--- |
| `src/cli.py` | `rebench-stp` 单题与批量评测命令行接口 |
| `src/evaluator.py` | 清单加载、提交目录布局发现、FreeCAD 解释器发现、worker 调度与汇总聚合 |
| `src/schema.py` | 纯标准库数据契约、`FailureClass` 与版本常量 |
| `src/scorer.py` | 数值评分：网格读写、顶点焊接、`manifold3d` 校验、表面与体积得分、参数化得分、总分 |
| `src/worker.py` | 隔离的 FreeCAD `1.1` / OCCT 文档检查与网格导出（零第三方依赖） |

## 2. 安装与快速开始

### 环境要求

- Python `3.11+`
- FreeCAD `1.1`（提供 `src/worker.py` 所需的 FreeCAD / OCCT Python 绑定）

### 安装

```bash
pip install git+https://github.com/LIU-Guanghui/REBench-STP.git
```

或从本地源码安装：

```bash
git clone https://github.com/LIU-Guanghui/REBench-STP.git && cd REBench-STP && pip install -e .
```

### 下载数据集

```bash
hf download LIU-Guanghui/REBench-STP --repo-type dataset --local-dir REBench-STP-data
```

数据集包含 `L1`–`L4` 四个层级共 200 件 `.stp` 基准样本，以及 `manifest.json`、`manifest.csv`、预览图、上游署名与许可元数据。

### 运行

单题评分（写出一个 JSON 结果文件）：

```bash
rebench-stp case \
  --step ./REBench-STP-data/L1/L1_001/L1_001.stp \
  --fcstd ./submissions/agent/L1_001/output.FCStd \
  --out ./results/agent/L1_001.json \
  --timeout 120 \
  --freecad-python "C:\Program Files\FreeCAD 1.1\bin\python.exe"
```

批量评分（在 `--out` 下写出 `results.jsonl`、`summary.json` 与 `summary.md`）：

```bash
rebench-stp batch --dataset ./REBench-STP-data --submission ./submissions/agent --out ./results/agent \
  --tier L1,L2 --cases L1_001,L2_001 --workers 4 --timeout 120 \
  --freecad-python "C:\Program Files\FreeCAD 1.1\bin\python.exe"
```

命令行参数：

- `case`：`--step`（必填）、`--fcstd`（必填）、`--out`（必填）、`--timeout`（默认 `120` 秒）、`--freecad-python`。
- `batch`：`--dataset`（必填）、`--submission`（必填）、`--out`（必填）、`--tier`（逗号分隔层级过滤）、`--cases`（逗号分隔 case ID 过滤）、`--workers`（默认 `1`）、`--timeout`（默认 `120` 秒）、`--freecad-python`。

### 提交目录布局

`resolve_submission_fcstd` 按如下顺序定位每题的候选 `.FCStd`：

1. `<submission>/<case_id>/output.FCStd`
2. `<submission>/cases/<case_id>/output.FCStd`
3. `<submission>/<case_id>.FCStd`

### FreeCAD 解释器发现优先级

`find_freecad_python` 按如下顺序检查候选路径，并采用第一个存在的文件：

1. 显式传入的 `--freecad-python` 路径。
2. `FREECAD_PYTHON` 环境变量。
3. 平台默认路径：
   - Windows：`C:\Program Files\FreeCAD 1.1\bin\python.exe`，其次 `%LOCALAPPDATA%\Programs\FreeCAD 1.1\bin\python.exe`；
   - macOS：`/Applications/FreeCAD.app/Contents/Resources/bin/python`。
4. `PATH` 中的 `freecad-python` 可执行文件。

## 3. 评分规范

对于源无历史 STEP 实体 $S$ 与候选原生 FreeCAD `1.1` `.FCStd` 实体 $T$，按**严格原位（毫米绝对尺度，永不缩放对齐）**执行三层确定性离线打分：

```mermaid
flowchart TD
    IN["输入：source.stp (S) + candidate.FCStd (T)"] --> G["第一层 · 硬门禁 (G0 + P0)<br/>任一失败即 S_total 归零并跳过几何计分"]
    G -->|未通过| Z["S_total = 0.0<br/>记录 failure_class 与 failure_reason"]
    G -->|全部通过| L2["第二层 · 严格原位几何相似度 S_geom ∈ [0, 1]<br/>0.50 × 表面几何 S_surf (0.70 × 三档法向 F1 + 0.30 × 严格 max HD)<br/>+ 0.50 × 体积重合度 S_vol (manifold3d 封闭流形 IoU)"]
    L2 --> L3["第三层 · 纯静态参数化质量 S_param ∈ [0, 1]<br/>0.50 × 草图质量 S_sketch (无草图记 N/A 重归一化)<br/>+ 0.50 × 特征树清洁度 s_clean"]
    L3 --> OUT["综合总分：S_total = S_geom × (0.80 + 0.20 × S_param)"]
```

### 3.1 综合总分

$$S_{\text{total}} = \begin{cases} 0, & \neg(G_0 \land P_0) \\ S_{\text{geom}} \cdot \big(0.80 + 0.20\,S_{\text{param}}\big), & G_0 \land P_0 \end{cases}$$

其中：

$$S_{\text{geom}} = 0.50\,S_{\text{surf}} + 0.50\,S_{\text{vol}} \in [0, 1]$$

$$S_{\text{param}} = \begin{cases} s_{\text{clean}}, & \text{无参与建模草图（} S_{\text{sketch}} = \text{N/A} \text{）} \\ 0.50\,S_{\text{sketch}} + 0.50\,s_{\text{clean}}, & \text{存在至少 1 张参与建模草图} \end{cases} \in [0, 1]$$

- **乘法耦合意义**：几何质量决定总分天花板，避免“几何错误但参数树漂亮”骗分；几何满分时，参数化质量仍贡献 `20%` 的清晰区分度（`[0.80, 1.00]`）。

### 3.2 第一层：有效性硬门禁（`G0 + P0`）

执行顺序：文件存在 → 源 STEP 校验 → 打开 `.FCStd`（禁止 `doc.recompute()`）→ `P0` 结构门禁 → `G0` B-Rep 门禁 → 网格焊接与 `manifold3d` 流形终检。任一环节失败即归零并记录 `FailureClass`。

#### `P0` · 特征与反死实体结构门禁（`worker.evaluate_p0_gate`）

按顺序校验 5 条结构门禁：

1. **单非空 `PartDesign::Body`**：文档中非空（含实体或 `face_count > 0`）的 `PartDesign::Body` 恰有 **1 个**（空 `Body` 允许共存，留待第三层 `s_clean` 扣分）。
   - 失败类：`no_body`、`multi_body`。
2. **零游离实体**：所有非 `PartDesign::Body` 且含实体的文档对象，均须属于某个 `Body` 的 `OutList + Group` 闭包内，不得存在文档级游离实体。
   - 失败类：`stray_solid`。
3. **全文档零错误对象**：`doc.Objects` 中任何对象的 `State` 均不得含 `"Error"` 或 `"Invalid"`。
   - 失败类：`document_error`。
4. **`Tip` 归属与几何一致**：活动 `Body.Tip` 存在且有效，满足：
   - $\text{face\_count}(\text{Body}) = \text{face\_count}(\text{Tip})$；
   - $|V(\text{Body}) - V(\text{Tip})| \le 10^{-6}\cdot \max(|V(\text{Body})|, |V(\text{Tip})|, 1.0)$。
   - 失败类：`tip_mismatch`。
5. **反死实体默认拒绝白名单 + 非空特征链**：沿活动 `Body` 闭包检查全部非基准面（排除 `App::Origin`/`Plane`/`Line`/`Point` 与 `PartDesign::*` 基准类）的带面对象：
   - **允许带面叶子**：`Sketcher::SketchObject` 及 40 种原生 `PartDesign` 建模特征（`Pad`、`Pocket`、`Revolution`、`Groove`、`Hole`，全部 `Additive*`/`Subtractive*` 基元与 Loft/Sweep/Helix 类，`Fillet`、`Chamfer`、`Draft`、`Thickness`、`LinearPattern`、`PolarPattern`、`Mirrored`、`Scaled`、`MultiTransform`、`Boolean`）；
   - **允许透传引用**：`PartDesign::FeatureBase`、`PartDesign::ShapeBinder`、`PartDesign::SubShapeBinder` 仅在沿其 `OutList` 递归追溯**无环、无空上游、无非白名单带面对象，且至少追溯到 1 个允许带面叶子**时放行；
   - 其余任意带面对象（如 `Part::Feature`、`Part::FeaturePython`、`Mesh::Feature`）一律判死实体拒收（失败类：`dead_solid`）；
   - 活动 `Body` 的直接 `Group + OutList` 中至少包含 1 个白名单建模特征（失败类：`empty_feature_chain`）。

#### `G0` · 几何有效性硬门禁（`worker._target_g0_failure` + `scorer.build_manifold`）

1. **文件可读**：候选 `.FCStd` 存在且 `FreeCAD.openDocument(..., hidden=True)` 正常返回文档（`missing_file` / `open_failed`）。
2. **单实体正体积**：活动 `Body.Shape` 恰含 **1 个实体**（`len(Solids) == 1`）且解析体积有限为正（`no_solid` / `multi_solid` / `non_positive_volume`）。
3. **B-Rep 合法与闭合壳**：`shape.isValid() == True` 且 `open_shell_count == 0`（`brep_invalid` / `non_watertight`）。
4. **封闭定向 2-流形终检**：三角化并焊接顶点后，满足：
   - 顶点数 $\ge 4$ 且三角面数 $\ge 4$；
   - 不含零面积退化三角形（所有三角面满足 $\|(\mathbf{v}_1 - \mathbf{v}_0) \times (\mathbf{v}_2 - \mathbf{v}_0)\|_2 > 10^{-15}$）；
   - 构造 `manifold3d.Manifold` 无异常，且 `status() == Error.NoError` 且网格有符号体积 $V_{\text{mesh}} > 0$（失败类：`non_manifold_mesh`）。

> 其余系统级失败类：`source_error`（源 STEP 非单有效正体积实体或非流形）、`timeout`（worker 超时）、`worker_crash`（子进程异常退出、JSON 无效或 `manifold3d` 布尔异常）；全部通过记 `none`。

### 3.3 统一网格离散化与基准尺度

- **三角化弦高**（`worker._evaluate_document`）：以源实体缓存包围盒对角线 $D_{\text{raw}}$（mm）确定统一弦高，源实体 $S$ 与候选实体 $T$ 均使用同一弦高：
  $$\text{deflection} = \mathrm{clip}\big(0.0005\,D_{\text{raw}},\; 0.005,\; 0.05\big)\text{ mm}$$
  两侧 `solid.tessellate(deflection)` 导出的原始 `(V, F)` 经小端二进制文件（`<QQ` + `float64` 顶点 + `uint32` 面）传入主进程。
- **顶点焊接**（`scorer.weld_mesh_vertices`）：将顶点坐标四舍五入至小数点后 **7** 位（$10^{-7}\text{ mm}$），归并 `-0.0`/`+0.0`，合并 OCCT 分面剖分产生的缝边重合顶点，并过滤顶点索引重复的退化三角形。
- **参考尺度对角线 $D$**（`scorer.score_surface`）：由已焊接源网格顶点极值计算紧包围盒 $\mathbf{v}_{\min}, \mathbf{v}_{\max}$，定义参考对角线：
  $$D = \|\mathbf{v}_{\max} - \mathbf{v}_{\min}\|_2 \text{ (mm)}$$

### 3.4 第二层：严格原位几何相似度（$S_{\text{geom}}$）

#### 3.4.1 通用映射函数：分段对数斜坡（`scorer.log_ramp_score`）

$$s(e;\; t_{\text{match}},\, t_{\text{far}}) = \begin{cases} 1, & e \le t_{\text{match}} \\ 0, & e \ge t_{\text{far}} \\ 1 - \dfrac{\log_{10}(e / t_{\text{match}})}{\log_{10}(t_{\text{far}} / t_{\text{match}})}, & t_{\text{match}} < e < t_{\text{far}} \end{cases}$$

#### 3.4.2 表面几何相似度 $S_{\text{surf}}$（占 $S_{\text{geom}}$ 权重 `0.50`）

1. **面积均匀随机采样**（`scorer.sample_mesh_surface`）：
   - 按三角面面积加权随机采样，每侧采样 **`N = 50,000` 点**；
   - 源侧固定种子 `20261218`，目标侧固定种子 `20261219`；
   - 每点附带所在三角面的单位外法向 $\mathbf{n} \in \mathbb{S}^2$。
2. **精确 Point-to-Mesh 距离与法向匹配**（`scorer.point_to_mesh_distance`）：
   - 调用 C++ 库 `point-cloud-utils`（`pcu.closest_points_on_mesh`）计算每个采样点到对方网格最近三角面的精确欧氏距离 $d_i$ 及对应最近三角面的单位外法向 $\hat{\mathbf{n}}_i$，求外法向点积 $c_i = \mathbf{n}_i \cdot \hat{\mathbf{n}}_i$；
   - 双向距离集与余弦集记为 $(\mathcal{D}_{S\to T}, \mathcal{C}_{S\to T})$ 与 $(\mathcal{D}_{T\to S}, \mathcal{C}_{T\to S})$。
3. **三档双封顶法向约束 Surface $F_1$（类内权重 `0.70`）**：
   - 法向夹角约束：$\theta_{\max} = 20^\circ$（即 $c_i \ge \cos 20^\circ \approx 0.93969$）；
   - 在距离阈值 $\tau$ 下定义双向召回率与精确率及 $F_1$：
     $$\text{Recall}(\tau) = \frac{1}{N}\sum_{i=1}^{N}\mathbb{I}\!\left(d^{(S\to T)}_i \le \tau \land c^{(S\to T)}_i \ge \cos 20^\circ\right)$$
     $$\text{Precision}(\tau) = \frac{1}{N}\sum_{j=1}^{N}\mathbb{I}\!\left(d^{(T\to S)}_j \le \tau \land c^{(T\to S)}_j \ge \cos 20^\circ\right)$$
     $$F_1(\tau) = \frac{2\,\text{Precision}(\tau)\,\text{Recall}(\tau)}{\text{Precision}(\tau) + \text{Recall}(\tau)}$$
   - 三档均采用**双封顶阈值**（避免大尺寸工业件阈值失控），等权平均：
     $$S_{F_1} = \frac{1}{3}\Big(F_1(\tau_1) + F_1(\tau_2) + F_1(\tau_3)\Big) \in [0, 1]$$

| 档位 | 公式（mm） | `D = 50 mm` | `D = 150 mm` | `D = 400 mm` |
| :--- | :--- | :---: | :---: | :---: |
| 精档 $\tau_1$ | $\mathrm{clip}(0.1\%\cdot D,\; 0.05,\; 0.20)$ | `0.05` | `0.15` | `0.20` |
| 中档 $\tau_2$ | $\mathrm{clip}(0.5\%\cdot D,\; 0.20,\; 0.60)$ | `0.25` | `0.60` | `0.60` |
| 宽档 $\tau_3$ | $\mathrm{clip}(2.0\%\cdot D,\; 0.80,\; 2.00)$ | `1.00` | `2.00` | `2.00` |

4. **双向严格 100% 最大 Hausdorff 距离 $\text{HD}$（类内权重 `0.30`）**：
   $$\text{HD} = \max\Big(\max \mathcal{D}_{S\to T},\; \max \mathcal{D}_{T\to S}\Big) \text{ (mm)}$$
   $$t_{\text{match}} = \mathrm{clip}(0.1\%\cdot D,\; 0.05,\; 0.25)\text{ mm}, \qquad t_{\text{far}} = \mathrm{clip}(3.0\%\cdot D,\; 1.0,\; 5.0)\text{ mm}$$
   $$S_{\text{HD}} = s(\text{HD};\; t_{\text{match}},\, t_{\text{far}}) \in [0, 1]$$

| HD 容差 | 公式（mm） | `D = 50 mm` | `D = 150 mm` | `D = 400 mm` |
| :--- | :--- | :---: | :---: | :---: |
| 满分上限 $t_{\text{match}}$ | $\mathrm{clip}(0.1\%\cdot D,\; 0.05,\; 0.25)$ | `0.05` | `0.15` | `0.25` |
| 零分上限 $t_{\text{far}}$ | $\mathrm{clip}(3.0\%\cdot D,\; 1.0,\; 5.0)$ | `1.50` | `4.50` | `5.00` |

5. **类内聚合与不计分诊断字段**：
   $$S_{\text{surf}} = 0.70\,S_{F_1} + 0.30\,S_{\text{HD}} \in [0, 1]$$
   - 对称 Chamfer 距离：$\text{CD} = \tfrac{1}{2}\big(\overline{\mathcal{D}_{S\to T}} + \overline{\mathcal{D}_{T\to S}}\big)$；
   - 双向 95 分位距离：$\text{P95} = \mathrm{percentile}_{95}(\mathcal{D}_{S\to T} \cup \mathcal{D}_{T\to S})$；
   - 法向一致性均值：$\text{NC} = \tfrac{1}{2}\big(\overline{\mathcal{C}_{S\to T}} + \overline{\mathcal{C}_{T\to S}}\big)$。

#### 3.4.3 体积重合度 $S_{\text{vol}}$（占 $S_{\text{geom}}$ 权重 `0.50`，`scorer.score_volume`）

直接复用 `G0` 已通过校验的封闭流形实体 $(M_S, M_T)$，统一以 **`manifold3d`** 网格体积为单一真源：

1. **双向布尔差集与容差校验**：
   - 计算 $M_{\text{miss}} = M_S \setminus M_T$ 与 $M_{\text{extra}} = M_T \setminus M_S$，两者状态均须为 `Error.NoError`；
   - 取 $V_S = V(M_S)$、$V_T = V(M_T)$、$V_M = V(M_{\text{miss}})$、$V_E = V(M_{\text{extra}})$，及两侧交集估计 $V_{\cap,S} = V_S - V_M$、$V_{\cap,T} = V_T - V_E$；
   - 校验上述 6 量全为有限实数且 $\min(V_M, V_E, V_{\cap,S}, V_{\cap,T}) \ge -\tau$，其中 $\tau = \max(10^{-4},\; 0.001\max(V_S, V_T))$。
2. **交并比与漏/多料率**：
   $$V_{\cap} = \mathrm{clip}\!\left(\frac{V_{\cap,S} + V_{\cap,T}}{2},\; 0,\; \min(V_S, V_T)\right), \qquad V_{\cup} = V_S + V_T - V_{\cap}$$
   $$S_{\text{vol}} = \text{IoU}(S, T) = \frac{V_{\cap}}{V_{\cup}} \in [0, 1]$$
   $$r_{\text{miss}} = \frac{\max(0, V_M)}{\max(V_S, 10^{-12})}, \qquad r_{\text{extra}} = \frac{\max(0, V_E)}{\max(V_T, 10^{-12})}$$
3. **Top-5 残差体诊断（不进分）**：
   - 对 $M_{\text{miss}}$（标记 `MISSING`）与 $M_{\text{extra}}$（标记 `EXTRA`）调用 `.decompose()`，过滤体积 $\le \max(10^{-3},\; 10^{-4}\,V_S)$ 的微小噪声碎片，按体积降序取前 5 块；
   - 每块按封闭三角网散度定理计算精确 3D 质心：
     $$\mathbf{c} = \frac{\sum_{t} \det(\mathbf{a}_t, \mathbf{b}_t, \mathbf{c}_t)\,(\mathbf{a}_t + \mathbf{b}_t + \mathbf{c}_t)}{4 \sum_{t} \det(\mathbf{a}_t, \mathbf{b}_t, \mathbf{c}_t)}$$

### 3.5 第三层：纯静态参数化质量（$S_{\text{param}}$）

仅静态读取 `.FCStd` 特征树与草图对象（不依赖参考树、不执行 `doc.recompute()`）。

#### 3.5.1 草图质量 $S_{\text{sketch}}$（权重 `0.50`，无草图纯基元记 `N/A`）

仅统计被活动 `Body` 中有效建模特征引用的 `Sketcher::SketchObject`；未引用的草图计入孤儿对象。对每张草图 $k$：

1. **红牌直接归零**：若存在以下任一情况，则 $s_k = 0$：
   - 求解报错（`sketch.solve() != 0` 或 `State` 含 `"error"`/`"invalid"`）；
   - 存在冲突约束（`ConflictingConstraints` 非空或 `State` 含 `"conflict"`）；
   - 存在冗余约束（`RedundantConstraints` 非空或 `State` 含 `"redundant"`）；
   - 零约束（`num_constraints == 0`）。
2. **自由度归一化与按图元规模衰减**：
   - 若无红牌但 `not sketch.FullyConstrained` 且 `DoF <= 0`，则令 $\text{DOF} = 1$；
   - 按草图图元数 $N_{\text{geom}}$ 归一化衰减（`N_geom <= 4` 等价于 $\frac{1}{1+\text{DOF}}$，避免对多图元复杂草图漏 1 自由度即腰斩）：
     $$c_k = \frac{1}{1 + \dfrac{\max(\text{DOF}, 0)}{\max(1.0,\; 0.25\,N_{\text{geom}})}}$$
   - *（示例：`N_geom = 4, DOF = 1 → c_k = 0.50`；`N_geom = 20, DOF = 1 → c_k = 0.833`、`DOF = 5 → c_k = 0.50`。）*
3. **`Block` 约束惩罚**：统计处于激活状态（`IsActive == True`）的 `Block` 约束数 $n_{\text{block}}$：
   $$p_{\text{block}} = \min\!\left(1,\; \frac{n_{\text{block}}}{\max(N_{\text{geom}}, 1)}\right), \qquad s_k = c_k \cdot \max(0,\; 1 - p_{\text{block}})$$
4. **聚合**：$S_{\text{sketch}} = \frac{1}{K}\sum_{k=1}^{K} s_k$（$K = 0$ 时记 `None` / `N/A`，豁免并由 $s_{\text{clean}}$ 全权决定 $S_{\text{param}}$）。

#### 3.5.2 特征树清洁度 $s_{\text{clean}}$（权重 `0.50`）

- $N_{\text{valid}}$：活动 `Body` 闭包内的白名单建模特征数；
- $n_{\text{empty}}$：文档中除活动 `Body` 外的空 `PartDesign::Body` 数；
- $n_{\text{orphan}}$：文档中未被任何有效特征/草图引用的孤儿草图、孤儿建模特征或其他 `PartDesign::`/`Part::`/`Mesh::` 对象数（排除基准类、`App::VarSet`、`Spreadsheet::Sheet`、`PartDesign::Body`）。

$$s_{\text{clean}} = \frac{N_{\text{valid}}}{N_{\text{valid}} + n_{\text{empty}} + n_{\text{orphan}}} \in [0, 1]$$

- **诊断字段（不进分）**：`feature_type_counts`（活动特征按 `TypeId` 计数）。

### 3.6 整库反幸存者偏差汇总口径（`evaluator.build_summary`）

- **全量分母原则**：无论缺交、超时、崩溃还是硬门禁失败，单题总分及各几何/参数分均记 `0.0`，**始终以整库或该层级全部题数 $M$ 为分母**，严禁只对通过样本求平均。
- **核心汇总指标**：
  - **`Micro-All`**：全量 $M$ 题对 `gate_pass_rate`、`s_total`、`s_geom`、`s_param`、`s_vol`、`s_surf` 求算术平均；
  - **`Tiers`（`L1`–`L4`）**：按层级分别统计 `count`、`gate_pass_count` 及上述 6 项均分；
  - **`Macro-Tier`**：对各非空层级的均分再做等权平均（防止 `L1+L2` 占 75% 题量淹没 `L3`/`L4` 表现）；
  - **`failure_class_counts`**：全量样本的失败归因计数分布。

## 4. 许可与引用

- **代码许可**：[MIT License](../LICENSE)。
- **数据集许可**：`CC BY 4.0`，见 Hugging Face 数据集仓库：https://huggingface.co/datasets/LIU-Guanghui/REBench-STP。

如使用 REBench-STP，请引用：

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
