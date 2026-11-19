# EXR Layer Viewer

EXR Layer Viewer 是面向动画渲染和合成检查的 Windows 桌面查看器。打开一张 OpenEXR，即可浏览同目录的逐帧序列，切换成片、深度、法线等 Pass，并在预览中调整曝光、切换色彩空间或查看像素数值。

![EXR Layer Viewer 主界面，左侧为帧序列与 Pass 列表，中间为渲染预览，右侧为显示设置](docs/interface.png)

截图中的演示 EXR 包含 `Image`、`Depth`、`Normal` 和 `Object Mask` 四个 Pass。

## 支持格式

- **多层 / 多 part**：OpenEXR（多图层 / multi-part）、TIFF（多页 / 多 subimage）
- **单图（单 part，名为 `Image`）**：PNG、JPEG、BMP、TGA、WebP、DPX、HDR
- 同一种 OpenImageIO 解码路径处理后，R/G/B/A 通道、Exposure/Gamma、色彩空间与视图变换等设置仍然有效。

## 安装与启动

1. 在 [Releases](https://github.com/bb-yi/exr-layer-viewer/releases/latest) 下载 Windows x64 ZIP，完整解压到可以写入的固定目录。
2. 安装 [Python 3.13 x64](https://www.python.org/downloads/windows/)，并安装它的 Python Launcher。运行环境为 Windows 10（1809 或更新）或 Windows 11 x64。
3. 联网双击 `setup_dependencies.bat`。它会在解压目录创建 `.venv` 并安装经过验证的依赖版本，下载中断时会尝试续传。看到 `Setup complete` 后，双击 `EXRLayerViewer.exe`，再点「打开目录」。

可以在资源管理器的「打开方式」里选中 `EXRLayerViewer.exe`，将它设为 `.exr` 的默认应用。此后双击图像会打开该文件并列出同目录的图像。打开失败时，可运行 `setup_dependencies.bat` 查看依赖安装结果。

PowerShell 中可用 `py -3.13 .\setup_dependencies.py` 执行同一套安装步骤。

```powershell
.\EXRLayerViewer.exe --folder "C:\renders"
.\EXRLayerViewer.exe "C:\renders\frame 0001.exr"
```

## 操作

- 左侧上半区选择图像文件：顶部搜索框按文件名子串筛选，下方「格式」可只显示某种后缀（`.exr`/`.png` 等），「排序」支持按名称（自然排序）、修改时间、大小、类型排序，右侧 `↑`/`↓` 切换升序/降序。下半区选择 Layer / Pass。
- 拖动三栏之间或文件与 Pass 之间的分隔线可调整空间。右侧的「数据映射」和「图像信息」可展开或收起。
- `Left` / `Right` 切换前后帧，`F` 适合窗口，`1` 显示 1:1；鼠标滚轮以指针为锚点缩放，左键可随时拖动图片（任意缩放级别都可平移，无边界限制）。
- 交互会跟随当前缩放渲染合适分辨率（拟合时用小尺寸保证跟手，放大到 1:1 / 超过基础分辨率时自动重渲更高分辨率保细节），避免对大图每次做全尺寸管线运算。
- 底部状态栏在鼠标悬停时显示当前像素的原始坐标、一个实时颜色的色块，以及该像素**最终显示颜色**的 RGB / HSV 值（各给出 0-1 与 0-255 两套刻度）。显示的色块与颜色值取自完成渲染后的显示结果，因此会随输入色彩空间、视图、曝光/伽马、数据映射等调整一起变化。
- 输入色彩空间支持自动、文件标记、Linear Rec.709、ACEScg、sRGB Encoded 和数据；自动模式会按文件色彩标记区分显示编码图（PNG/JPEG 等）与场景线性 EXR。
- 视图变换支持 Standard sRGB、ACES SDR 和 Raw；预览模式支持彩色/灰度，灰度模式使用 Rec.709 感知亮度权重转换为黑白图。两者均为单选按钮组（同通道那样点击切换，不能多选）。
- Exposure 支持 `-20..20`，Gamma 支持 `0.01..10`，滑条旁的输入框可直接填写数值，回车或失焦后生效。
- 数据映射新增“手动范围”：分别填写输入最小/最大值和输出最小/最大值，输入区间线性映射到自定义输出区间（支持反向输出），最后按显示范围裁剪。
- 数据 pass 默认自动可视化：Normal 按 `-1..1` 映射，Depth/Position 使用稳健范围，Cryptomatte 按 ID hash 和 coverage 着色。
- R、G、B、A 通道选择：单击某通道按钮就只预览该通道（R 红、G 绿、B 蓝、A 灰阶 alpha），按住 `Shift` 再单击可加选/减选组合预览多个通道；无法清空到无通道。
- 「四分屏预览 RGBA」开关：同屏用 2×2 同时预览四个通道，布局为左上 R、右上 G、左下 B、右下 A；每个通道以灰度显示（格角有通道名标签）。
- 仅选择 A 时显示 Alpha 灰度；RGB 通道选择仍可配合透明棋盘背景。

## 无界面检查

```powershell
.\.venv\Scripts\python.exe .\app.py --probe "C:\renders\frame 0001.exr"
```

这会列出全部 part、通道、尺寸和文件色彩标记。该命令只使用图像处理依赖。

## 重建 Windows 启动器

在仓库目录使用 MinGW-w64 的 `windres` 和 `gcc` 重建包含图标的 x64 启动器。

```powershell
windres -i launcher.rc -o launcher-res.o
gcc -Wall -Wextra -O2 -s -municode -mwindows launcher.c launcher-res.o -o EXRLayerViewer.exe -ladvapi32
```
