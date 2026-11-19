import sys


try:
    from app import main

    raise SystemExit(main())
except (ImportError, OSError) as exc:
    if sys.platform != "win32":
        raise
    import ctypes

    message = f"无法启动查看器。请解压完整发行包，再运行 setup_dependencies.bat。\n\n{exc}"
    ctypes.windll.user32.MessageBoxW(None, ctypes.c_wchar_p(message), ctypes.c_wchar_p("EXR Layer Viewer"), 0x10)
    raise SystemExit(1)
