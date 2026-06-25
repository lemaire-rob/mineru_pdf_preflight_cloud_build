# MinerU PDF Preflight

一个 Windows 桌面工具，用于在本地把 PDF 预处理成符合 MinerU 精准解析 API 上传限制的文件：默认每个输出 PDF 不超过 **200 页**、不超过 **200MB**。程序不联网、不需要 API Token、不负责上传。

## 功能

- 拖拽 PDF 到窗口，或通过“添加文件 / 添加文件夹”批量导入。
- 自动扫描 PDF：文件名、原始路径、页数、大小、是否超页数、是否超大小、预计拆分数量。
- 一键处理：
  - 超过页数上限：按规则拆分。
  - 未超过页数但超过大小：先尝试压缩，必要时继续拆分。
  - 拆分后分卷仍超过大小：继续压缩或二次拆分。
- 原始 PDF 永远只读，不会被修改。
- 每个文件失败只记录错误，不中断整个批处理。
- 生成 `manifest.json` 和 `summary.txt`。
- 支持中文路径、空格、长文件名和常见特殊字符。输出文件名中的 Windows 非法字符会被替换为 `_`。

## 规则系统

界面中的“规则设置”支持：

| 配置项 | 默认值 | 说明 |
|---|---:|---|
| 最大页数 | 200 | 每个输出 PDF 的页数上限，例如 50 / 100 / 150 / 200。 |
| 最大大小 | 200MB | 每个输出 PDF 的文件大小上限，例如 20 / 50 / 100 / 200MB。 |
| 处理策略 | 页数优先 | `页数优先` / `大小优先` / `页数和大小同时满足`。 |
| 压缩强度 | 轻度压缩 | `不压缩` / `轻度压缩` / `中度压缩` / `强压缩`。 |
| 最小可接受图片 DPI | 150 | 为可选 Ghostscript 压缩路径预留；当前 GUI 默认只使用 PyMuPDF 压缩。 |
| 保留书签/目录 | 勾选 | 程序会尽量复制页码范围内的书签。 |
| 保留 OCR 文本层 | 勾选 | PyMuPDF 拆分和压缩不会主动栅格化页面，通常会保留文本层。 |
| 命名模板 | `{name}__part{part:03d}_p{start:03d}-{end:03d}.pdf` | 支持 `{name}`、`{part}`、`{start}`、`{end}`，也支持 Python 格式化规格，例如 `{part:03d}`。 |

### 策略解释

#### 页数优先

1. 先按最大页数拆分。
2. 如果拆分后某个分卷仍超过大小限制，再压缩该分卷。
3. 如果压缩后仍超过大小限制，继续按更小页数二次拆分。

#### 大小优先

1. 先按“每页平均大小”估算每个分卷的页数。
2. 如果拆分后页数仍超过最大页数，再按页数继续拆分。
3. 如果仍超过大小限制，再压缩或继续拆分。

#### 页数和大小同时满足

1. 初始拆分同时考虑页数和大小估算。
2. 程序会以最终输出文件为准反复检查。
3. 如果单页 PDF 仍超过大小限制且压缩失败或无效，会在 `manifest.json` 中标记为不合规。

## 输出结构

用户在界面中选择一个输出目录后，程序会在该目录下生成：

```text
<用户选择的输出目录>/
  processed_pdfs/
    原文件名__part001_p001-200.pdf
    原文件名__part002_p201-400.pdf
  logs/
    run_YYYY-MM-DDTHH-MM-SS+TZ.log
  manifest.json
  summary.txt
```

> 注意：本工具把“用户选择的输出目录”作为输出根目录。不会在该目录之外写入处理结果。

## manifest.json 字段

`manifest.json` 包含：

- `rule.max_pages`
- `rule.max_size_mb`
- `rule.strategy`
- `rule.compression_level`
- `rule.min_dpi`
- `rule.keep_bookmarks`
- `rule.keep_ocr_text`
- `rule.name_template`
- `inputs[].original_path`
- `inputs[].outputs[].output_path`
- `inputs[].outputs[].original_page_range`
- `inputs[].outputs[].output_pages`
- `inputs[].outputs[].output_size_bytes`
- `inputs[].outputs[].output.compliant`
- `inputs[].outputs[].output.reason_if_not_compliant`
- `inputs[].error`

## summary.txt 内容

处理结束后会生成：

- 成功处理数量
- 失败数量
- 仍不合规的文件
- 可直接上传 MinerU 的文件清单

## 从源码运行

### 1. 安装 Python

建议使用 Windows 上的 Python 3.11 或 3.12。

### 2. 创建虚拟环境并安装依赖

```bat
cd mineru_pdf_preflight
py -3 -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 3. 启动程序

```bat
python app.py
```

## 打包为单文件 EXE

在 Windows 上进入项目目录，双击或执行：

```bat
build_exe.bat
```

打包完成后，EXE 位于：

```text
dist\MinerU_PDF_Preflight.exe
```

PyInstaller 不是交叉编译工具。要生成 Windows EXE，应在 Windows 上运行打包脚本。

## 压缩说明

当前最小稳定版本以 PyMuPDF 为必需依赖：

- `轻度压缩`：`garbage=2, deflate=True`
- `中度压缩`：`garbage=3, deflate=True, clean=True`
- `强压缩`：`garbage=4, deflate=True, deflate_images=True, deflate_fonts=True, clean=True`

这些参数主要做 PDF 对象清理和流压缩，不会主动把页面栅格化，因此通常能保留 OCR 文本层。某些 PDF 的大体积来自已经高度压缩的图片；这种情况下 PyMuPDF 可能无法显著降低大小，程序会继续拆分。若单页仍超过大小限制，则该输出会被标记为不合规。

源码中包含 `try_ghostscript_compress()` 可选函数，供需要更强压缩的用户二次开发。GUI 默认不强依赖 Ghostscript。

## 已知边界

- 加密 PDF、损坏 PDF、无法打开的 PDF：记录错误，不中断批处理。
- 书签复制是“尽量保留”：只复制落在当前页码范围内的目录项，并调整页码。
- 页面标签、嵌入附件、复杂交互结构等文档级结构不保证完整复制。
- 最终是否合规以输出 PDF 的实际页数和实际文件大小为准，不只依赖预估。

## 不能在本机安装 Python 时如何生成 EXE

本项目已包含 GitHub Actions 工作流：

```text
.github/workflows/build-windows-exe.yml
```

如果你的 Windows 电脑不能安装 Python，可以把项目上传到 GitHub 仓库，然后在 **Actions** 里运行 **Build Windows EXE**。构建完成后，从 **Artifacts** 下载 `MinerU_PDF_Preflight.exe`。

详细步骤见：

```text
BUILD_WITHOUT_INSTALL.md
```
