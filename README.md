# Vellum

**Vellum** 是一款专为 **Zotero 10（Apple Silicon Mac）** 打造的学术论文正文双语精排翻译插件。直接调用本机已登录的 **Codex CLI** 或 **Antigravity CLI（`agy`）**，无需额外 API Key 或常驻 HTTP 服务。

## 核心特性

- **双引擎直连与状态看板**：支持 **Codex CLI** 与 **Antigravity CLI** 一键切换，设置面板自动检测并显示当前登录账号，思考强度直接并入各模型选项（如 `GPT-6.3-Astra (Medium)`、`Gemini Neon (High)`）。
- **正文精准筛选与版面保护**：内置 DocLayout-YOLO 版面模型，自动识别并保护图表、题注、独立公式、Algorithm 伪代码、页边行号与参考文献区域。
- **出版级中英文与公式精排**：
  - 支持**中文字体**、**英文字体**与**公式字体**三项独立配置；公式字体默认**保持原文公式字体**（自动提取复用原 PDF 嵌入的 LaTeX `CMMI`/`CMSY`/`MSBM`/`CMR` 等数学字体）。
  - 完整还原行内上下标与**上标堆叠分式**（如 $\mathbb{R}^{\frac{(1-\alpha)C}{r}\times H\times W}$），自动清除原位置残留矢量横线。
  - 中文段落首行两字符缩进、两端对齐、同栏相邻段落连续流式衔接，消除大块留白。
- **参考文献超链接保留与自动重建**：自动迁移原 PDF 内部/外部超链接，并为无内置链接的论文建立文末 `References` 跳转索引，在单语、左右对照、原译交替和双栏裁剪 4 种模式中均保留可点击跳转。
- **灵活导出与高速并发**：支持中文单语、左右对照（可选**左原文·右译文**或**左译文·右原文**）、原译交替、双栏裁剪对照；支持最高 8 路并发，Antigravity 通道复用常驻流式会话以显著提速。

## 目录结构

```text
vellum/
├── plugin/              # Zotero 10 插件前端（manifest、bootstrap、设置面板、图标）
│   ├── manifest.json
│   ├── bootstrap.js
│   ├── panel.xhtml
│   └── icon.svg
├── engine/              # 本机版面识别、双 CLI 翻译与 PDF 精排回填引擎
│   ├── layout.py
│   ├── provider.py
│   ├── render.py
│   └── worker.py
├── tools/
│   ├── build.py         # 构建自包含 Apple Silicon Mac XPI
│   └── install_zotero.py# 一键安装到本机 Zotero 并刷新缓存
├── tests/
│   └── test_vellum.py   # 全套离线单元测试
└── release/             # 构建产物与 SHA-256 校验文件
```

## 开发、测试与构建

环境要求：Apple Silicon Mac、Python `3.12.12`（与内嵌运行时一致）、本地 DocLayout-YOLO 权重 `~/.cache/babeldoc/models/doclayout_yolo_docstructbench_imgsz1024.onnx`。

```bash
# 1. 初始化独立虚拟环境（已配置好可跳过）
uv venv --python 3.12.12 .venv
uv pip install --python .venv/bin/python \
  fonttools==4.60.1 numpy==2.3.4 onnxruntime==1.23.2 pillow==11.3.0 pymupdf==1.25.2

# 2. 运行全部单元测试（无需联网）
.venv/bin/python -B tests/test_vellum.py -v

# 3. 构建自包含 XPI
.venv/bin/python -B tools/build.py

# 4. 安装到本机 Zotero 并重启生效
.venv/bin/python -B tools/install_zotero.py
```

## CLI 准备

- **Codex CLI**：安装 ChatGPT 桌面版或 Codex CLI，终端执行 `codex login`。
- **Antigravity CLI**：执行 `curl -fsSL https://antigravity.google/cli/install.sh | bash`，自动复用 Antigravity App 登录或执行 `agy login`。
