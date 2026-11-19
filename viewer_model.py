from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np


COLOR_SOURCES = (
    "自动",
    "文件标记",
    "Linear Rec.709",
    "ACEScg",
    "sRGB Encoded",
    "数据",
)

DISPLAY_VIEWS = (
    "Standard sRGB",
    "ACES SDR",
    "Raw",
)

PREVIEW_MODES = ("彩色", "灰度")
CHANNELS = ("R", "G", "B", "A")
EXPOSURE_RANGE = (-20.0, 20.0)
GAMMA_RANGE = (0.01, 10.0)


# Kept for callers of older versions; the GUI now uses boolean channel options.
CHANNEL_MODES = ("RGB", "R", "G", "B", "A", "亮度")

DATA_MAPPINGS = (
    "自动范围",
    "手动范围",
    "0-1 原始值",
    "Normal XYZ",
    "伪彩色",
)


@dataclass(frozen=True)
class PartInfo:
    index: int
    name: str
    width: int
    height: int
    channels: tuple[str, ...]
    color_space: str
    pixel_format: str
    alpha_channel: int = -1

    @property
    def is_cryptomatte(self) -> bool:
        return any(layer.startswith("crypto") for layer in self.name.casefold().split("."))

    @property
    def is_data(self) -> bool:
        lowered = self.name.lower()
        return self.color_space.lower() == "data" or any(
            token in lowered
            for token in ("depth", "normal", "position", "crypto", "vector", "mask")
        )

    @property
    def summary(self) -> str:
        suffixes = [channel.rsplit(".", 1)[-1] for channel in self.channels]
        return f"{self.name}   [{' '.join(suffixes)}]"


@dataclass(frozen=True)
class ExrInfo:
    path: Path
    parts: tuple[PartInfo, ...]
    software: str
    compression: str
    frame: str


@dataclass
class PreviewData:
    path: Path
    part: PartInfo
    pixels: np.ndarray
    original_width: int
    original_height: int


@dataclass(frozen=True)
class DisplayOptions:
    source: str = "自动"
    view: str = "Standard sRGB"
    channels: tuple[str, ...] | str = ("R", "G", "B", "A")
    data_mapping: str = "自动范围"
    exposure: float = 0.0
    gamma: float = 1.0
    checkerboard: bool = True
    manual_input_min: float = 0.0
    manual_input_max: float = 1.0
    manual_output_min: float = 0.0
    manual_output_max: float = 1.0
    preview_mode: str = "彩色"
    quad: bool = False
    max_dimension: int | None = None


#: 支持的图像扩展名。OpenImageIO 对这些格式都能统一读取并返回浮点像素，
#: 多 part / 子图像概念(EXR 多图层、TIFF 多页)也能复用同一套解码逻辑。
IMAGE_EXTENSIONS = (
    ".exr",
    ".png",
    ".jpg",
    ".jpeg",
    ".tif",
    ".tiff",
    ".bmp",
    ".tga",
    ".webp",
    ".dpx",
    ".hdr",
)


def natural_key(path: Path) -> tuple[object, ...]:
    import re

    return tuple(int(piece) if piece.isdecimal() else piece.lower() for piece in re.split(r"(\d+)", path.name))


def list_image_files(folder: str | Path) -> list[Path]:
    root = Path(folder)
    if not root.is_dir():
        return []
    return sorted(
        (
            item
            for item in root.iterdir()
            if item.is_file() and item.suffix.lower() in IMAGE_EXTENSIONS
        ),
        key=natural_key,
    )


def format_metadata(info: ExrInfo, part: PartInfo) -> str:
    lines: Iterable[str] = (
        f"文件: {info.path.name}",
        f"尺寸: {part.width} x {part.height}",
        f"Part: {part.index + 1}/{len(info.parts)}  {part.name}",
        f"通道: {', '.join(part.channels)}",
        f"色彩标记: {part.color_space}",
        f"像素格式: {part.pixel_format}",
        f"压缩: {info.compression or '-'}",
        f"帧: {info.frame or '-'}",
        f"写入程序: {info.software or '-'}",
    )
    return "\n".join(lines)
