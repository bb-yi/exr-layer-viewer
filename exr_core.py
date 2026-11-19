from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
import OpenImageIO as oiio
from PIL import Image, ImageDraw, ImageFont


from viewer_model import (
    CHANNELS, CHANNEL_MODES, COLOR_SOURCES, DATA_MAPPINGS, DISPLAY_VIEWS, EXPOSURE_RANGE, GAMMA_RANGE,
    IMAGE_EXTENSIONS, PREVIEW_MODES, DisplayOptions, ExrInfo, PartInfo, PreviewData,
    format_metadata, list_image_files, natural_key,
)

LUMINANCE_WEIGHTS = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


def inspect_exr(path: str | Path) -> ExrInfo:
    file_path = Path(path)
    image_input = oiio.ImageInput.open(str(file_path))
    if image_input is None:
        raise RuntimeError(f"无法打开图像: {file_path}\n{oiio.geterror()}")

    parts: list[PartInfo] = []
    software = ""
    compression = ""
    frame = ""
    try:
        index = 0
        while image_input.seek_subimage(index, 0):
            spec = image_input.spec()
            name = (
                spec.get_string_attribute("name")
                or spec.get_string_attribute("oiio:subimagename")
                or f"Part {index}"
            )
            color_space = spec.get_string_attribute("oiio:ColorSpace") or "unknown"
            parts.append(
                PartInfo(
                    index=index,
                    name=name,
                    width=spec.width,
                    height=spec.height,
                    channels=tuple(spec.channelnames),
                    color_space=color_space,
                    pixel_format=str(spec.format),
                    alpha_channel=spec.alpha_channel,
                )
            )
            if index == 0:
                software = spec.get_string_attribute("Software")
                compression = spec.get_string_attribute("compression")
                frame = spec.get_string_attribute("Frame")
            index += 1
    finally:
        image_input.close()

    if not parts:
        raise RuntimeError(f"图像中没有可读取的 part: {file_path}")
    if len(parts) == 1 and parts[0].name.startswith("Part "):
        parts[0] = replace(parts[0], name="Image")
    return ExrInfo(file_path, tuple(parts), software, compression, frame)


def _resize_pixels(pixels: np.ndarray, size: tuple[int, int], *, discrete: bool = False) -> np.ndarray:
    if discrete:
        # Sample whole ID/coverage tuples without changing any float bits.
        height, width = pixels.shape[:2]
        out_width, out_height = size
        x = (2 * np.arange(out_width) + 1) * width // (2 * out_width)
        y = (2 * np.arange(out_height) + 1) * height // (2 * out_height)
        return pixels[y[:, None], x]
    planes = []
    for channel in range(pixels.shape[2]):
        plane = Image.fromarray(pixels[:, :, channel], mode="F")
        planes.append(np.asarray(plane.resize(size, Image.Resampling.BILINEAR), dtype=np.float32))
    return np.stack(planes, axis=2)


def read_part(path: str | Path, part: PartInfo, max_dimension: int = 2048) -> PreviewData:
    file_path = Path(path)
    image_input = oiio.ImageInput.open(str(file_path))
    if image_input is None:
        raise RuntimeError(f"无法打开图像: {file_path}\n{oiio.geterror()}")
    try:
        if not image_input.seek_subimage(part.index, 0):
            raise RuntimeError(f"找不到 part {part.index}: {part.name}")
        pixels = image_input.read_image(oiio.FLOAT)
        if pixels is None:
            raise RuntimeError(image_input.geterror() or f"读取 part 失败: {part.name}")
    finally:
        image_input.close()

    array = np.asarray(pixels, dtype=np.float32)
    if array.ndim == 2:
        array = array[:, :, None]
    if array.ndim != 3:
        raise RuntimeError(f"不支持的像素布局: {array.shape}")

    original_height, original_width = array.shape[:2]
    longest = max(original_width, original_height)
    if longest > max_dimension:
        scale = max_dimension / longest
        new_size = (max(1, round(original_width * scale)), max(1, round(original_height * scale)))
        array = _resize_pixels(array, new_size, discrete=part.is_cryptomatte)

    return PreviewData(file_path, part, np.ascontiguousarray(array), original_width, original_height)


def bounded_preview(data: PreviewData, max_dimension: int | None) -> PreviewData:
    """返回按 max_dimension 限制后的工作数据（不改变原数据），用于控制交互渲染分辨率。"""
    if max_dimension is None or max_dimension <= 0:
        return data
    height, width = data.pixels.shape[:2]
    longest = max(width, height)
    if longest <= max_dimension:
        return data
    scale = max_dimension / longest
    new_size = (max(1, round(width * scale)), max(1, round(height * scale)))
    bounded = _resize_pixels(data.pixels, new_size, discrete=data.part.is_cryptomatte)
    return PreviewData(data.path, data.part, bounded, data.original_width, data.original_height)


_SRGB_LUT_STEPS = 65536
_srgb_lut_input = np.linspace(0.0, 1.0, _SRGB_LUT_STEPS, dtype=np.float32)
SRGB_ENCODE_LUT = np.maximum(
    np.where(
        _srgb_lut_input <= 0.0031308,
        _srgb_lut_input * 12.92,
        1.055 * np.power(_srgb_lut_input, 1.0 / 2.4) - 0.055,
    ),
    0.0,
).astype(np.float32)
SRGB_DECODE_LUT = np.maximum(
    np.where(
        _srgb_lut_input <= 0.04045,
        _srgb_lut_input / 12.92,
        np.power((_srgb_lut_input + 0.055) / 1.055, 2.4),
    ),
    0.0,
).astype(np.float32)


def _srgb_decode(values: np.ndarray) -> np.ndarray:
    values = np.maximum(values, 0.0)
    indices = np.rint(values * (_SRGB_LUT_STEPS - 1)).astype(np.uint32)
    np.clip(indices, 0, _SRGB_LUT_STEPS - 1, out=indices)
    return SRGB_DECODE_LUT[indices]


def _srgb_encode(values: np.ndarray) -> np.ndarray:
    values = np.maximum(values, 0.0)
    indices = np.rint(values * (_SRGB_LUT_STEPS - 1)).astype(np.uint32)
    np.clip(indices, 0, _SRGB_LUT_STEPS - 1, out=indices)
    return SRGB_ENCODE_LUT[indices]


def _acescg_to_rec709(values: np.ndarray) -> np.ndarray:
    # AP1/D60 to Rec.709/D65, matching the common ACEScg scene-linear conversion.
    matrix = np.array(
        [
            [1.7050515, -0.6217907, -0.0832584],
            [-0.1302571, 1.1408028, -0.0105485],
            [-0.0240033, -0.1289688, 1.1529717],
        ],
        dtype=np.float32,
    )
    return values @ matrix.T


def _normalize_channels(channels: tuple[str, ...] | str) -> tuple[str, ...]:
    if isinstance(channels, str):
        if channels == "RGB":
            return ("R", "G", "B")
        if channels in {"R", "G", "B", "A"}:
            return (channels,)
        if channels == "亮度":
            return ("R", "G", "B")
    return tuple(channel for channel in channels if channel in CHANNELS)


def _select_channels(data: PreviewData, channels: tuple[str, ...] | str) -> tuple[np.ndarray, np.ndarray | None]:
    pixels = data.pixels
    count = pixels.shape[2]
    names = [name.rsplit(".", 1)[-1].casefold() for name in data.part.channels[:count]]
    named = {name: index for index, name in enumerate(names)}
    alpha_index = data.part.alpha_channel
    if not 0 <= alpha_index < count:
        alpha_index = named.get("a", named.get("alpha"))

    components = [named.get(short, named.get(long)) for short, long in zip(("r", "g", "b"), ("red", "green", "blue"))]
    if all(index is None for index in components):
        if "x" in named or ("y" in named and "z" in named):
            components = [named.get(axis) for axis in ("x", "y", "z")]
        else:
            color_indices = [index for index in range(count) if index != alpha_index]
            if color_indices:
                components = [color_indices[min(index, len(color_indices) - 1)] for index in range(3)]

    selected_channels = _normalize_channels(channels)
    legacy_rgb_mode = isinstance(channels, str) and channels == "RGB"
    alpha = pixels[:, :, alpha_index] if alpha_index is not None and ("A" in selected_channels or legacy_rgb_mode) else None

    if not selected_channels:
        rgb = np.zeros((*pixels.shape[:2], 3), dtype=np.float32)
    elif selected_channels == ("A",):
        selected = alpha if alpha is not None else np.ones(pixels.shape[:2], dtype=np.float32)
        rgb = np.repeat(selected[:, :, None], 3, axis=2)
    else:
        rgb = np.zeros((*pixels.shape[:2], 3), dtype=np.float32)
        for output_index, (channel, input_index) in enumerate(zip(("R", "G", "B"), components)):
            if channel in selected_channels and input_index is not None:
                rgb[:, :, output_index] = pixels[:, :, input_index]

    if isinstance(channels, str) and channels == "亮度":
        luminance = rgb @ LUMINANCE_WEIGHTS
        rgb = np.repeat(luminance[:, :, None], 3, axis=2)
        alpha = None
    return np.asarray(rgb, dtype=np.float32), alpha


def _source_from_tag(tag: str, pixel_format: str) -> str:
    """根据文件的色彩空间标记与像素格式推断输入色彩空间。

    OpenImageIO 读取 PNG/JPEG/BMP/WebP 等显示编码格式时，会把 ``oiio:ColorSpace``
    标记为 ``srgb_rec709_scene``（或在无标记的 8 位图时按 ``uint8`` 存储格式兜底），
    而 EXR 等场景线性浮点数据一般无标记或标记为 ``linear``/``acescg``。
    """
    lowered = tag.lower()
    if lowered in ("data", "raw") or "data" in lowered:
        return "数据"
    if "acescg" in lowered or "lin_ap1" in lowered:
        return "ACEScg"
    if "srgb" in lowered or "display" in lowered or "encoded" in lowered:
        return "sRGB Encoded"
    if "linear" in lowered:
        return "Linear Rec.709"
    if "uint8" in pixel_format:
        return "sRGB Encoded"
    return "Linear Rec.709"


def _resolve_source(data: PreviewData, requested: str) -> str:
    if requested == "自动":
        return "数据" if data.part.is_data else _source_from_tag(data.part.color_space, data.part.pixel_format)
    if requested != "文件标记":
        return requested
    return _source_from_tag(data.part.color_space, data.part.pixel_format)


def _robust_range(values: np.ndarray) -> tuple[np.ndarray, float, float]:
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return np.zeros_like(values), 0.0, 0.0
    low, high = np.percentile(finite, (1.0, 99.0))
    if not np.isfinite(low) or not np.isfinite(high) or abs(high - low) < 1e-12:
        low = float(np.min(finite))
        high = float(np.max(finite))
    if abs(high - low) < 1e-12:
        return np.zeros_like(values), float(low), float(high)
    return (values - low) / (high - low), float(low), float(high)


def _false_color(values: np.ndarray) -> np.ndarray:
    value = np.clip(values[:, :, 0], 0.0, 1.0)
    red = np.clip(1.5 - np.abs(4.0 * value - 3.0), 0.0, 1.0)
    green = np.clip(1.5 - np.abs(4.0 * value - 2.0), 0.0, 1.0)
    blue = np.clip(1.5 - np.abs(4.0 * value - 1.0), 0.0, 1.0)
    return np.stack((red, green, blue), axis=2)


def _crypto_preview(data: PreviewData) -> np.ndarray:
    pixels = data.pixels

    def hash_color(ids: np.ndarray) -> np.ndarray:
        hashed = np.array(ids, dtype=np.float32, order="C", copy=True).view(np.uint32)
        hashed ^= hashed >> np.uint32(16)
        hashed *= np.uint32(0x7FEB352D)
        hashed ^= hashed >> np.uint32(15)
        hashed *= np.uint32(0x846CA68B)
        hashed ^= hashed >> np.uint32(16)
        red = ((hashed >> np.uint32(0)) & np.uint32(255)).astype(np.float32) / 255.0
        green = ((hashed >> np.uint32(8)) & np.uint32(255)).astype(np.float32) / 255.0
        blue = ((hashed >> np.uint32(16)) & np.uint32(255)).astype(np.float32) / 255.0
        return 0.2 + 0.8 * np.stack((red, green, blue), axis=2)

    first = hash_color(pixels[:, :, 0])
    first_coverage = np.clip(pixels[:, :, 1], 0.0, 1.0)[:, :, None]
    result = first * first_coverage
    if pixels.shape[2] >= 4:
        second = hash_color(pixels[:, :, 2])
        second_coverage = np.clip(pixels[:, :, 3], 0.0, 1.0)[:, :, None]
        result += second * second_coverage
    return np.clip(result, 0.0, 1.0)


def _map_data(
    rgb: np.ndarray,
    data: PreviewData,
    mapping: str,
    input_min: float = 0.0,
    input_max: float = 1.0,
    output_min: float = 0.0,
    output_max: float = 1.0,
) -> tuple[np.ndarray, str]:
    resolved = mapping
    if mapping == "自动范围" and "normal" in data.part.name.lower():
        resolved = "Normal XYZ"
    if mapping == "自动范围" and data.part.is_cryptomatte:
        return _crypto_preview(data), "Cryptomatte ID + coverage"

    if resolved == "手动范围":
        if not np.isfinite([input_min, input_max, output_min, output_max]).all():
            raise ValueError("手动映射范围必须是有限数值")
        if input_max <= input_min:
            raise ValueError("手动映射的输入最大值必须大于输入最小值")
        mapped = (rgb - input_min) / (input_max - input_min)
        mapped = output_min + mapped * (output_max - output_min)
        return mapped, f"手动: {input_min:.5g} .. {input_max:.5g} 映射到 {output_min:.5g} .. {output_max:.5g}"

    if resolved == "Normal XYZ":
        return rgb * 0.5 + 0.5, "Normal -1..1 映射到 0..1"
    if resolved == "0-1 原始值":
        return rgb, "原始 0..1"

    if np.allclose(rgb[:, :, 0], rgb[:, :, 1], equal_nan=True) and np.allclose(rgb[:, :, 0], rgb[:, :, 2], equal_nan=True):
        mapped, low, high = _robust_range(rgb[:, :, :1])
        mapped = np.repeat(mapped, 3, axis=2)
    else:
        channels = []
        lows: list[float] = []
        highs: list[float] = []
        for channel in range(3):
            mapped_channel, low, high = _robust_range(rgb[:, :, channel : channel + 1])
            channels.append(mapped_channel[:, :, 0])
            lows.append(low)
            highs.append(high)
        mapped = np.stack(channels, axis=2)
        low, high = min(lows), max(highs)

    if resolved == "伪彩色":
        mapped = _false_color(mapped)
    return mapped, f"1%-99%: {low:.5g} .. {high:.5g}"


def _aces_display(scene_linear: np.ndarray) -> np.ndarray:
    source = oiio.ImageBuf(np.ascontiguousarray(scene_linear, dtype=np.float32))
    result = oiio.ImageBufAlgo.ociodisplay(
        source,
        "sRGB - Display",
        "ACES 1.0 - SDR Video",
        "Linear Rec.709 (sRGB)",
        "",
        True,
        False,
        "",
        "",
        "ocio://default",
    )
    if result.has_error:
        raise RuntimeError(result.geterror())
    return np.asarray(result.get_pixels(oiio.FLOAT), dtype=np.float32)[:, :, :3]


def _checker(width: int, height: int, tile: int = 16) -> np.ndarray:
    yy, xx = np.indices((height, width))
    pattern = ((xx // tile + yy // tile) & 1).astype(np.float32)
    light = np.array([0.28, 0.29, 0.31], dtype=np.float32)
    dark = np.array([0.16, 0.17, 0.19], dtype=np.float32)
    return dark + pattern[:, :, None] * (light - dark)


def _to_grayscale(values: np.ndarray, selected_channels: tuple[str, ...]) -> np.ndarray:
    rgb_channels = tuple(channel for channel in ("R", "G", "B") if channel in selected_channels)
    if len(rgb_channels) == 1:
        luminance = values[:, :, ("R", "G", "B").index(rgb_channels[0])]
    else:
        luminance = values @ LUMINANCE_WEIGHTS
    return np.repeat(luminance[:, :, None], 3, axis=2)


def _color_display(rgb: np.ndarray, data: PreviewData, options: DisplayOptions) -> tuple[np.ndarray, str]:
    """对 (H,W,3) 的 rgb 应用输入色彩空间、曝光、视图变换、Gamma，返回显示用 float 图像。

    不做通道隔离 / 棋盘 / 灰度 / 转图，这些由调用方决定，以便四分屏复用同一套色彩管线。
    """
    source = _resolve_source(data, options.source)
    mapping_note = ""
    if source == "数据":
        display, mapping_note = _map_data(
            rgb,
            data,
            options.data_mapping,
            options.manual_input_min,
            options.manual_input_max,
            options.manual_output_min,
            options.manual_output_max,
        )
        display = np.maximum(display * (2.0 ** options.exposure), 0.0)
    else:
        if source == "sRGB Encoded":
            scene_linear = _srgb_decode(rgb)
        elif source == "ACEScg":
            scene_linear = _acescg_to_rec709(rgb)
        else:
            scene_linear = rgb
        scene_linear = scene_linear * (2.0 ** options.exposure)

        if options.view == "ACES SDR":
            display = _aces_display(scene_linear)
        elif options.view == "Raw":
            display = scene_linear
        else:
            display = _srgb_encode(scene_linear)

    gamma = max(options.gamma, 0.01)
    if abs(gamma - 1.0) > 1e-6:
        display = np.power(np.maximum(display, 0.0), 1.0 / gamma)
    return display, mapping_note


def _render_quad(data: PreviewData, options: DisplayOptions) -> tuple[Image.Image, str]:
    """同屏 2x2 同时预览 R/G/B/A：布局为左上 R、右上 G、左下 B、右下 A。

    只跑一次色彩管线得到完整 display，再按通道提取强度并显示为灰度单元格
    （A 单元格为 alpha 灰度），左上角用小标签标出通道名以免混淆。
    相比逐通道渲染 4 次，大幅降低四分屏开销。
    """
    rgb, alpha = _select_channels(data, CHANNELS)
    rgb = np.nan_to_num(rgb, nan=0.0, posinf=1.0, neginf=0.0)
    display, _ = _color_display(rgb, data, options)
    display = np.clip(display, 0.0, 1.0)
    if alpha is not None:
        alpha = np.clip(np.nan_to_num(alpha, nan=0.0), 0.0, 1.0)
    else:
        alpha = np.ones(rgb.shape[:2], dtype=np.float32)

    channel_planes = {
        "R": display[:, :, 0],
        "G": display[:, :, 1],
        "B": display[:, :, 2],
        "A": alpha,
    }
    cells = {
        channel: Image.fromarray(
            np.rint(np.repeat(plane[:, :, None], 3, axis=2) * 255.0).astype(np.uint8), mode="RGB"
        )
        for channel, plane in channel_planes.items()
    }

    gap = 1
    background = (34, 39, 45)
    cell_width = max(cell.width for cell in cells.values())
    cell_height = max(cell.height for cell in cells.values())
    canvas = Image.new("RGB", (cell_width * 2 + gap, cell_height * 2 + gap), background)
    for index, channel in enumerate(("R", "G", "B", "A")):
        column = index % 2
        row = index // 2
        canvas.paste(cells[channel], (column * (cell_width + gap), row * (cell_height + gap)))

    # 在每格左上角加通道名小标签，避免灰色单元格无法区分
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype("segoeui.ttf", 18)
    except Exception:
        font = ImageFont.load_default(size=16)
    for index, channel in enumerate(("R", "G", "B", "A")):
        column = index % 2
        row = index // 2
        x = column * (cell_width + gap)
        y = row * (cell_height + gap)
        draw.rectangle((x + 8, y + 8, x + 34, y + 34), fill=(18, 20, 24))
        draw.text((x + 14, y + 10), channel, fill=(240, 242, 245), font=font)
    return canvas, "四分屏: 上排 R | G，下排 B | A"


def render_preview(data: PreviewData, options: DisplayOptions) -> tuple[Image.Image, str]:
    # 交互渲染分辨率限制：让显示跟随当前缩放，避免对大图做全尺寸管线运算。
    bounded = bounded_preview(data, options.max_dimension)
    if options.quad:
        return _render_quad(bounded, options)

    rgb, alpha = _select_channels(bounded, options.channels)
    rgb = np.nan_to_num(rgb, nan=0.0, posinf=1.0, neginf=0.0)
    display, mapping_note = _color_display(rgb, bounded, options)

    selected_channels = _normalize_channels(options.channels)
    if selected_channels != ("A",):
        for index, channel in enumerate(("R", "G", "B")):
            if channel not in selected_channels:
                display[:, :, index] = 0.0
    display = np.clip(display, 0.0, 1.0)

    if (alpha is not None and options.checkerboard and not bounded.part.is_cryptomatte
            and any(channel in selected_channels for channel in ("R", "G", "B"))):
        alpha_clean = np.clip(np.nan_to_num(alpha, nan=0.0), 0.0, 1.0)[:, :, None]
        background = _checker(display.shape[1], display.shape[0])
        display = display * alpha_clean + background * (1.0 - alpha_clean)

    if options.preview_mode == "灰度":
        display = _to_grayscale(display, selected_channels)

    image = Image.fromarray(np.rint(display * 255.0).astype(np.uint8), mode="RGB")
    finite = rgb[np.isfinite(rgb)]
    if finite.size:
        stats = (
            f"min {np.min(finite):.5g}   max {np.max(finite):.5g}   "
            f"avg {np.mean(finite, dtype=np.float64):.5g}"
        )
    else:
        stats = "无有限像素值"
    if mapping_note:
        stats = f"{stats}   |   {mapping_note}"
    return image, stats
