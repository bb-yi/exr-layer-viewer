from __future__ import annotations

import argparse
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="快速预览多层 EXR 和其他图像格式")
    parser.add_argument("file", nargs="?", type=Path, help="启动时打开的图像文件")
    parser.add_argument("--folder", type=Path, help="启动时扫描的图像文件夹，默认使用当前工作目录")
    parser.add_argument("--probe", type=Path, help="打印图像的各 part 信息")
    args = parser.parse_args(argv)
    if args.probe:
        from exr_core import inspect_exr

        info = inspect_exr(args.probe)
        print(f"{info.path}: {len(info.parts)} parts")
        for part in info.parts:
            print(f"{part.index:02d}  {part.name}  {part.width}x{part.height}  "
                  f"{', '.join(part.channels)}  {part.color_space}")
        return 0

    from qt_viewer import run

    initial = args.file.absolute() if args.file else None
    return run(initial.parent if initial else (args.folder or Path.cwd()).absolute(), initial)


if __name__ == "__main__":
    raise SystemExit(main())
