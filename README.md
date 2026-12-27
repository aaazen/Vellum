<div align="center">

<img src="./assets/vellum/vellum.preview.png" alt="Vellum" width="128" />

<h1 id="title">Vellum</h1>

[![Zotero 10](https://img.shields.io/badge/Zotero-10-2E9E5B?style=flat-square&logo=zotero&logoColor=white)](https://www.zotero.org/)
[![macOS Apple Silicon](https://img.shields.io/badge/macOS-Apple%20Silicon%20(arm64)-1F2328?style=flat-square&logo=apple&logoColor=white)](https://github.com/aaazen/Vellum)
[![CLI Backends](https://img.shields.io/badge/CLI-Codex%20%7C%20Antigravity-FF6E54?style=flat-square)](https://github.com/aaazen/Vellum#%E6%94%AF%E6%8C%81%E7%9A%84%E7%BF%BB%E8%AF%91%E5%BC%95%E6%93%8E)
[![Release](https://img.shields.io/github/v/tag/aaazen/Vellum?label=Version&style=flat-square&color=3B82F6)](https://github.com/aaazen/Vellum/releases)
[![License](https://img.shields.io/github/license/aaazen/Vellum?style=flat-square&color=F59E0B)](https://github.com/aaazen/Vellum/blob/main/LICENSE)

**面向 Zotero 10（Apple Silicon Mac）的学术论文正文双语精排翻译插件。**  
直连本机已登录的 **Codex CLI** 或 **Antigravity CLI（`agy`）**，**免 API Key、免常驻本地 Server、单 `.xpi` 自包含运行**，完整保留图表、独立公式、行内上下标分式与参考文献超链接。

📦 **快速入口：** [下载插件 (.xpi)](https://github.com/aaazen/Vellum/releases) · [⚡ 快速开始](#快速开始3-步直接翻译) · [🎯 翻译模式](#插件使用与导出模式) · [⚙️ 设置与排版说明](#设置面板与精排说明) · [🛠️ 源码构建](#从源码开发测试与构建) · [❓ 常见问题](#常见问题faq)

</div>

---

## 📖 目录

- [✨ 为什么选择 Vellum](#为什么选择-vellum)
- [⚡ 快速开始（3 步直接翻译）](#快速开始3-步直接翻译)
- [🎯 插件使用与导出模式](#插件使用与导出模式)
- [⚙️ 设置面板与精排说明](#设置面板与精排说明)
- [🛠️ 从源码开发、测试与构建](#从源码开发测试与构建)
- [❓ 常见问题（FAQ）](#常见问题faq)
- [🙏 致谢与协议](#致谢与协议)

---

## ✨ 为什么选择 Vellum

| 维度 | Vellum 的做法 |
| --- | --- |
| **零额外服务与 API Key** | 直接调用本机已登录的 **Codex CLI** 或 **Antigravity CLI（`agy`）**，无需配置 API Key，也无需另开终端常驻 Python HTTP 服务 |
| **单 `.xpi` 开箱即用** | 自包含打包 Python 3.12 运行时、核心依赖与开源通用学术版面模型（DocLayout-YOLO），装完插件即可在 Zotero 内直接运行 |
| **严谨的正文筛选与保护** | 结合 DocLayout-YOLO 版面检测与排版启发式规则，自动保护图表、题注、独立公式、Algorithm 伪代码、页边行号与参考文献 |
| **学术级数学与字体精排** | 中文 / 英文 / 公式三项字体独立配置；公式默认自动提取并复用原 PDF 嵌入的 LaTeX 数学字体，完整渲染行内上下标与**上标堆叠分式**（如 $\mathbb{R}^{\frac{(1-\alpha)C}{r}\times H\times W}$） |
| **全模式引文超链接保留** | 自动迁移原 PDF 内外超链接，并为无内置链接的论文自动建立正文引文 → `References` 跳转，在全部 4 种导出模式中保持可点击 |
| **防错校验与高效并发** | 逐段锁定数学符号、数字与引用，按原顺序精准回填；支持 1–8 路并发，Antigravity 通道复用常驻流式会话以显著降低延迟 |

---

## ⚡ 快速开始（3 步直接翻译）

> **运行环境**：Apple Silicon Mac（M1 / M2 / M3 / M4，arm64）+ **Zotero 10**。

### 第 1 步：准备本机 CLI 登录（任选其一，或两者都装）

Vellum 通过本机 CLI 复用你现有的订阅账号，无需额外申请 API Key：

| 引擎 | CLI 命令 | 安装与登录方式 | 特点说明 |
| --- | --- | --- | --- |
| **Codex CLI** | `codex` | 安装 ChatGPT 桌面端或 Codex CLI，终端执行 `codex login` | 设置面板自动识别并显示登录账号；支持各模型思考强度选择（如 `Low` / `Medium` / `High`） |
| **Antigravity CLI** | `agy` | 终端执行 `curl -fsSL https://antigravity.google/cli/install.sh \| bash`，自动复用 Antigravity App 登录或执行 `agy login` | 面板显示登录账号邮箱；支持复用常驻流式会话，批量学术论文翻译响应极快 |

登录完成后，可在终端快速验证：

```bash
# 二选一或都验证
codex --version
agy --version
```

### 第 2 步：安装 Vellum `.xpi` 插件

1. 前往 [Releases 页面](https://github.com/aaazen/Vellum/releases) 下载最新版 `Vellum-Mac-arm64-<version>.xpi`（或在本地通过[源码构建](#从源码开发测试与构建)生成）。
2. 打开 **Zotero 10** → 顶部菜单 **工具 → 插件（Tools → Add-ons）**。
3. 将 `.xpi` 文件直接拖入插件窗口完成安装（首次安装后若菜单未立即出现，重启 Zotero 即可）。

> 💡 `.xpi` 已内置运行所需的全部本地推理组件与通用学术版面权重，终端用户安装后**不需要**再配置 Python 或下载模型文件。

### 第 3 步：检查连接并开始翻译

1. 打开 **Zotero 设置 → Vellum**。
2. 查看顶部 **CLI 连接状态**卡片：绿色圆点并显示账号信息即表示连接成功（如刚完成登录，点右侧 **重新检测** 刷新）。
3. 选择 **翻译引擎**、**模型** 与 **最大并发数**（默认 `5`），回到文库右键任意英文论文条目或 PDF 附件 → **Vellum · 翻译论文正文**，即可开始翻译。

---

## 🎯 插件使用与导出模式

在 Zotero 文库中右键点击论文条目或 PDF 附件，可看到 **Vellum** 菜单组：

- **Vellum · 翻译论文正文（Codex / Antigravity）**
- **Vellum · 检查翻译环境（Codex / Antigravity）**（快速校验本机 CLI 登录与运行时状态）

### 导出模式说明

| 右键菜单选项 | 输出标识 | 适用场景与效果说明 |
| --- | --- | --- |
| **左右对照 PDF** | `dual` | 将原文页与译文页并排合成宽幅双页，适合大屏精读与公式对照；支持在设置中切换 **左原文·右译文** 或 **左译文·右原文**，并完整保留双侧可点击引文超链接 |
| **中文单语 PDF** | `mono` | 原位替换正文为中文精排，保留图表、公式、目录页码与超链接，适合沉浸式中文阅读 |
| **同时生成单语和对照版** | `mono` + `dual` | 仅执行一次版面识别与模型翻译，同时输出中文单语版与左右对照版两份附件，不重复消耗额度 |
| **原文与译文交替排列** | `alternating` | 按「原文第 1 页 → 译文第 1 页 → 原文第 2 页 → 译文第 2 页…」顺序交替拼接，方便单页滚动或打印对照，跨页引文链接自动重映射 |
| **双栏裁剪对照** | `columns` | 专为 **IEEE / CVPR / ACM 等双栏论文** 设计，按栏裁剪后重新拼排成单栏左右对照视图，适合平板或窄屏逐栏精读 |

> 译文完成后会自动作为新附件挂接到对应 Zotero 条目下；批量翻译时每批独立校验数字、引用与公式占位符，若偶发单批校验失败仅局部重试，不丢弃已完成页面。

---

## ⚙️ 设置面板与精排说明

在 **Zotero 设置 → Vellum** 中，所有修改实时自动保存，下次翻译即生效；底部提供 **恢复默认设置** 按钮。

### 1. 支持的翻译引擎

- **CLI 连接状态看板**：同时检测 **Codex CLI** 与 **Antigravity CLI**，直接展示已登录账号与连接状态，支持一键 **重新检测**。
- **模型与思考强度一体化选择**：Codex 与 Antigravity 均将模型与思考强度合并到同一模型下拉列表中（例如 `GPT-6.3-Astra (Medium)`、`Gemini Neon (High)`），同时也支持选择 **手动输入模型 ID…**（Codex 手动输入可附带 `@low` / `@medium` / `@high`）。
- **最大并发数**：可选 `1`（串行）到 `8`（极速），默认 `5`。并发越高整体越快，但会占用对应账号的速率额度；若遇到限流提示可适当调低。

### 2. 三重独立字体体系（中文 / 英文 / 公式）

| 设置项 | 默认值 | 可选方案与说明 |
| --- | --- | --- |
| **中文字体** | `内置中文字体` | 支持内置中文字体、黑体·简体、宋体·简体、霞鹜文楷 GB（若本机已安装），仅子集嵌入本篇所需字形以控制 PDF 体积 |
| **英文字体** | `跟随中文字体（默认）` | 可独立指定 `Times New Roman`、`Georgia`、`Palatino`、`Charter`、`Helvetica Neue`、`Arial`、`Avenir Next`、`Courier New`，让中英混排术语与缩写更接近期刊质感 |
| **公式字体** | `保持原文公式字体（默认）` | 默认自动从原 PDF 提取并复用嵌入的 LaTeX 数学字体（如 `CMMI`/`CMSY`/`MSBM`/`CMR`）；也可切换为 `STIX Two Math` 或各衬线斜体 |

### 3. 行内公式、上下标与堆叠分式

- **行内公式锁定**：翻译前自动提取并锁定正文中的数学变量、上下标与希腊字母，防止模型改写符号或丢掉上下标。
- **上标堆叠分式还原**：针对论文中常见的复合上标分式（如张量维度中的分式上标），精确解析分子/分母与分数线并按真实堆叠排版回填，同时清理原文对应位置的残留矢量横线，避免重叠。
- **首字下沉与段内流式排版**：自动处理英文论文开篇 Drop-cap 首字下沉，中文译文自动应用首行两字符缩进、两端对齐与同栏连续流式衔接，减少译文短于原文造成的异常留白。

### 4. 对照顺序与页边行号

- **字号比例**：支持 `90%` / `100% · 默认` / `110%` / `120%`，空间不足时自动微调缩放以防溢出或重叠。
- **对照顺序**：控制左右对照模式下原文与译文的排布方向，可选 **左原文 · 右译文（默认）** 或 **左译文 · 右原文**。
- **保留译文页边的原始行号**：默认关闭，适用于审稿稿（如 CVPR / ICCV / ICLR submission）需要核对原文行号的场景。

### 5. 参考文献超链接保留与重建

- 自动迁移原 PDF 中的内部跳转与外部链接。
- 针对未嵌入内置链接的学术 PDF，自动解析正文引用编号（如 `[12]`、`[3, 5]`）并建立到文末 `References` 条目的可点击跳转索引。
- 无论是单语、左右对照（含顺序互换）、原译交替还是双栏裁剪，链接坐标与目标页码均会自动重算。

---

## 🛠️ 从源码开发、测试与构建

### 项目目录结构

```text
Vellum/
├── plugin/                  # Zotero 10 前端插件（manifest、bootstrap、设置面板、图标）
│   ├── manifest.json
│   ├── bootstrap.js
│   ├── panel.xhtml
│   └── icon.svg
├── engine/                  # 本机版面分析、双 CLI 调度与 PDF 精排回填引擎
│   ├── layout.py            # DocLayout-YOLO 推理、正文筛选、公式/上下标与分式提取
│   ├── provider.py          # Codex / Antigravity CLI 探测、并发翻译与校验重试
│   ├── render.py            # 中英/公式多字体子集化、段落流式排版与超链接重映射
│   └── worker.py            # Zotero 插件与本地引擎的桥接入口
├── assets/vellum/           # 图标设计规范、分层 SVG 源码与视觉校验报告
├── tools/
│   ├── build.py             # 构建自包含 Apple Silicon Mac XPI（含模型自动获取与校验）
│   └── install_zotero.py    # 一键安装至本机 Zotero 配置目录并刷新插件缓存
├── tests/
│   └── test_vellum.py       # 离线单元测试套件（无需联网与真实 CLI 额度）
└── release/                 # 构建产物与 SHA-256 校验记录
```

### 通用学术版面权重说明（DocLayout-YOLO）

Vellum 在构建 `.xpi` 时会内嵌上海人工智能实验室（OpenDataLab）开源的通用学术文档版面检测模型 **DocLayout-YOLO（DocStructBench, `imgsz=1024`, ONNX, ~72 MB）**，用于在翻译前区分正文与图表/公式区域。

执行 `tools/build.py` 时，构建脚本会按以下顺序自动定位并校验模型（SHA-256）：

1. 显式指定的 `--model <path>` 参数或环境变量 `VELLUM_LAYOUT_MODEL`（如需打包自定义微调的 DocLayout-YOLO ONNX 权重，可附加 `--allow-custom-model`）。
2. 本地缓存 `~/.cache/vellum/models/doclayout_yolo_docstructbench_imgsz1024.onnx`（若本机已有 `~/.cache/babeldoc/models/` 缓存也会自动复用，免重复下载）。
3. 若本机尚无缓存，自动从 **Hugging Face**（或 **ModelScope** 镜像）下载至 `~/.cache/vellum/models/` 并完成完整性校验。

### 构建与本地安装命令

环境要求：Apple Silicon Mac、Python `3.12.12`（与 `.xpi` 内嵌运行时一致）。

```bash
# 1. 克隆仓库并创建独立虚拟环境
git clone git@github.com:aaazen/Vellum.git
cd Vellum
uv venv --python 3.12.12 .venv
uv pip install --python .venv/bin/python \
  fonttools==4.60.1 numpy==2.3.4 onnxruntime==1.23.2 pillow==11.3.0 pymupdf==1.25.2

# 2. 运行全部离线单元测试
.venv/bin/python -B tests/test_vellum.py -v

# 3. 构建自包含 XPI（首次无本地权重缓存时自动下载并校验）
.venv/bin/python -B tools/build.py

# 4. 安装到本机 Zotero 并自动清理缓存重启生效
.venv/bin/python -B tools/install_zotero.py
```

---

## ❓ 常见问题（FAQ）

### 1. 设置面板提示 CLI 未连接或未登录怎么办？
- 请先确认对应 CLI 已在终端完成登录：`codex login` 或 `agy login`。
- 确认可执行文件在常见路径下（如 `/usr/local/bin`、`/opt/homebrew/bin`、`~/.local/bin`），登录完成后回到 **Zotero 设置 → Vellum** 点击 **重新检测** 即可。

### 2. 支持 Windows、Intel Mac 或 Zotero 7 吗？
- 当前自包含 `.xpi` 仅针对 **Apple Silicon Mac（arm64）+ Zotero 10** 构建（内嵌 macOS arm64 Python 3.12 运行时与 `onnxruntime`），暂不直接兼容 Intel Mac、Windows 或 Zotero 7。

### 3. 为什么 `.xpi` 安装包体积约 119 MB？安装后还需要联网下载模型吗？
- 安装包完整内嵌了精简 Python 3.12 运行时、PyMuPDF、`onnxruntime` 以及 72 MB 的 DocLayout-YOLO 学术版面权重，实现**免配环境、免启本地服务**。
- 终端用户安装 `.xpi` 后无需再下载任何本地模型；翻译阶段仅通过已登录的 Codex / Antigravity CLI 联网发送筛选后的正文段落。

### 4. 扫描版（纯图片）PDF 可以直接翻译吗？
- Vellum 面向包含可选文本层的标准学术 PDF，不内置整页 OCR。遇到纯扫描件 PDF，请先使用 OCR 工具为其补全文字层后再调用 Vellum 翻译。

### 5. 翻译中途遇到限流或个别段落校验失败怎么办？
- 每批翻译均会独立校验数字、引用与占位符，偶发失败会自动仅重试失败批次，不会浪费已完成内容。
- 如频繁触发账号速率限制，可在 **Zotero 设置 → Vellum** 中将 **最大并发数** 从默认 `5` 下调至 `2` 或 `3`。

### 6. 如何升级到新版本？
- 从 [Releases](https://github.com/aaazen/Vellum/releases) 下载新版 `.xpi` 直接拖入 Zotero 插件页覆盖安装，或源码更新后运行 `.venv/bin/python -B tools/install_zotero.py`；插件 ID 保持不变，原有偏好设置会自动保留。

---

## 🙏 致谢与协议

- 版面检测模型：[DocLayout-YOLO](https://github.com/opendatalab/DocLayout-YOLO)（OpenDataLab / 上海人工智能实验室）及社区 ONNX 导出维护者
- 灵感参考：[PDFMathTranslate](https://github.com/Byaidu/PDFMathTranslate)、[zotero-pdf2zh](https://github.com/guaguastandup/zotero-pdf2zh)
- 核心依赖：[PyMuPDF](https://github.com/pymupdf/PyMuPDF)、[ONNX Runtime](https://github.com/microsoft/onnxruntime)、[fontTools](https://github.com/fonttools/fonttools)
- 开源协议：本项目基于 [GNU General Public License v3.0](./LICENSE) 开源。

---

## ⭐ Star History

[![Star History Chart](https://api.star-history.com/svg?repos=aaazen/Vellum&type=Date)](https://www.star-history.com/#aaazen/Vellum&Date)
