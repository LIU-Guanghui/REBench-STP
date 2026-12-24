# REBench-STP

[English](../README.md) | 简体中文

**REBench-STP** 是离线、确定性的 STEP-to-CAD 评分引擎，用于评估原生 FreeCAD 参数化模型（`.FCStd`）对无历史 `.stp` 几何的重建质量。

**Hugging Face 数据集（CC BY 4.0）：** https://huggingface.co/datasets/LIU-Guanghui/REBench-STP

## 安装与配置

需要 **Python 3.11+** 与 **FreeCAD 1.1**（提供 OCCT 几何与特征树静态检查环境，评分过程在独立子进程中运行）。

获取源码并安装运行依赖：

```bash
git clone https://github.com/LIU-Guanghui/REBench-STP.git
cd REBench-STP
pip install numpy manifold3d point-cloud-utils
```

下载基准数据集：

```bash
hf download LIU-Guanghui/REBench-STP --repo-type dataset --local-dir ./dataset
```

基准数据集收录 L1–L4 四个难度等级共 200 件无特征历史的封闭单实体 `.stp` 机械零件（L1-70 / L2-80 / L3-40 / L4-10），附等轴测预览图与 `manifest.json` 溯源清单。

## 快速开始

### 单题评分（`case`）

对单件 `.FCStd` 模型评分，输出单个 JSON 结果文件：

```bash
python src/cli.py case --step ./dataset/L1/L1_001/L1_001.stp 
                       --fcstd ./submissions/agent/L1_001/output.FCStd 
                       --out ./results/agent/L1_001.json
```

| 参数 | 说明 |
| :--- | :--- |
| `--step` | 源 `.stp` 文件路径（必填） |
| `--fcstd` | 候选 `.FCStd` 文件路径（必填） |
| `--out` | 结果 JSON 输出路径（必填） |
| `--timeout` | 单题超时秒数，默认 `120` |
| `--freecad-python` | 可选，FreeCAD Python 路径，未传时自动查找 |

### 批量评分（`batch`）

按 `manifest.json` 批量评测整个数据集，在 `--out` 目录写出 `results.jsonl`、`summary.json` 与 `summary.md`：

```bash
python src/cli.py batch --dataset ./dataset 
                        --submission ./submissions/agent 
                        --out ./results/agent 
                        --workers 4
```

| 参数 | 说明 |
| :--- | :--- |
| `--dataset` | 数据集根目录路径（必填，需含 `manifest.json`） |
| `--submission` | 提交结果目录路径（必填，支持 `<case_id>.FCStd` 或 `<case_id>/output.FCStd`） |
| `--out` | 评测结果输出目录（必填） |
| `--tier` | 可选，按层级过滤（逗号分隔，如 `L1,L2`） |
| `--cases` | 可选，按题号过滤（逗号分隔，如 `L1_001,L2_001`） |
| `--workers` | 并行进程数，默认 `1` |
| `--timeout` | 单题超时秒数，默认 `120` |
| `--freecad-python` | 可选，FreeCAD Python 路径，未传时自动查找 |

## 评分规范

对源无历史 `.stp` 实体 $S$ 与候选原生 `.FCStd` 实体 $T$ 执行三层确定性打分：

### 综合总分

$$S_{\text{total}} = \begin{cases} 0, & \text{任一前置校验未通过} \\ S_{\text{geom}} \cdot \big(0.80 + 0.20\,S_{\text{param}}\big), & \text{全部前置校验通过} \end{cases}$$

$$S_{\text{geom}} = 0.50\,S_{\text{surf}} + 0.50\,S_{\text{vol}}, \qquad S_{\text{param}} = \begin{cases} s_{\text{clean}}, & \text{无参与建模草图} \\ 0.50\,S_{\text{sketch}} + 0.50\,s_{\text{clean}}, & \text{含参与建模草图} \end{cases}$$

### 第一层：有效性校验（P0 + G0）

任一项不通过即判 $S_{\text{total}} = 0$，跳过后续计分并记录失败原因：

- **结构校验（P0）**：检查文件是否为合法可编辑的参数化特征树，而非直接导入的死实体——要求文档仅含 1 个有效建模主体（PartDesign::Body）、无游离实体或报错对象、最终输出节点（Tip）与主体几何一致，且全部几何均由原生 PartDesign 特征与草图构建。
- **几何校验（G0）**：检查重建几何体本身的合法性——要求文件可读、恰含 1 个正体积闭合单实体、B-Rep 拓扑合法且无开放面，离散后的三角网为封闭定向 2-流形。

### 第二层：原位几何相似度（$S_{\text{geom}}$）

- **表面相似度 $S_{\text{surf}}$（权重 0.50）**：在两侧表面均匀采样后计算精确双向 Point-to-Mesh 距离与法向一致性：
  $$S_{\text{surf}} = 0.70\,S_{F_1} + 0.30\,S_{\text{HD}}$$
  - **$S_{F_1}$**：在表面法向夹角不超过 $20^\circ$ 的约束下，按细、中、粗三档自适应距离容差计算双向表面 $F_1$ 并取等权平均。
  - **$S_{\text{HD}}$**：取双向最大 Hausdorff 距离（对局部漏特征、偏位敏感），经对数衰减映射为 $[0, 1]$ 得分。
- **体积重合度 $S_{\text{vol}}$（权重 0.50）**：在 manifold3d 中对封闭流形实体计算双向布尔交并比：
  $$S_{\text{vol}} = \frac{V(S \cap T)}{V(S \cup T)}$$

### 第三层：纯静态参数化质量（$S_{\text{param}}$）

- **草图质量 $S_{\text{sketch}}$**：评估参与建模的每张草图的约束完整性——若草图求解报错、存在约束冲突/冗余或零约束，则该草图计 0 分；否则根据未约束自由度 $\text{DOF}$（按图元数 $N_{\text{geom}}$ 归一化）和 Block 固定约束占比计算得分并取平均（不含草图的纯基元零件豁免，由 $s_{\text{clean}}$ 单独计分）：
  $$c_k = \frac{1}{1 + \dfrac{\max(\text{DOF}, 0)}{\max(1.0,\; 0.25\,N_{\text{geom}})}}, \qquad s_k = c_k \cdot \max\!\left(0,\; 1 - \frac{n_{\text{block}}}{\max(N_{\text{geom}}, 1)}\right)$$
- **特征树清洁度 $s_{\text{clean}}$**：衡量建模树是否整洁无冗余，按有效建模特征数 $N_{\text{valid}}$ 占全部相关对象（含多余空 Body 数 $n_{\text{empty}}$ 与未被引用的孤儿对象数 $n_{\text{orphan}}$）的比例计算：
  $$s_{\text{clean}} = \frac{N_{\text{valid}}}{N_{\text{valid}} + n_{\text{empty}} + n_{\text{orphan}}}$$
- **特征建模与参数化合理性（规划中）**：同一零件往往可由多种合法的特征树构建，但在特征划分、建模顺序、参数关联与可编辑性上仍有明显优劣之分；当前版本仅覆盖草图约束与特征树清洁度，更细粒度的特征建模质量评价将在后续版本补充。

### 批量汇总

批量评测采用**全量分母统计**：缺交、超时、崩溃或前置校验失败的单题均计 0.0 分，按全库所有题目计算 **Micro-All** 均分，并按 L1–L4 分层统计后等权平均得到 **Macro-Tier**。

## 许可证

[MIT License](../LICENSE)
