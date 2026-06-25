# 不在本机安装 Python 的 EXE 打包方法

你的电脑如果不能安装 Python，可以用 GitHub Actions 在云端 Windows 环境打包。

## 使用步骤

1. 打开 GitHub，新建一个仓库，例如 `mineru_pdf_preflight`。
2. 把本项目文件全部上传到仓库根目录。注意根目录应直接包含：
   - `app.py`
   - `requirements.txt`
   - `src/`
   - `.github/workflows/build-windows-exe.yml`
3. 进入仓库页面的 **Actions**。
4. 选择 **Build Windows EXE**。
5. 点击 **Run workflow**。
6. 等待构建完成后，打开该次构建记录。
7. 在页面底部 **Artifacts** 下载：
   - `MinerU_PDF_Preflight_windows_exe`
8. 解压后得到：
   - `MinerU_PDF_Preflight.exe`

## 说明

- 这种方法不需要在你的 Windows 电脑上安装 Python。
- EXE 是在 GitHub 的 `windows-latest` 环境中生成的。
- 打包结果是单文件 EXE。
- 程序本身离线运行，不需要 API Token，也不负责上传，只处理本地 PDF。
