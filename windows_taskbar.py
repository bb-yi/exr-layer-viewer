"""Give the Tk window its own taskbar icon when Python hosts the process."""

import ctypes
from pathlib import Path
from uuid import UUID


GUID = ctypes.c_ubyte * 16
PROPERTY_SET = GUID.from_buffer_copy(UUID("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3").bytes_le)
IID_IPROPERTY_STORE = GUID.from_buffer_copy(UUID("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99").bytes_le)
RELAUNCH_COMMAND = 2
RELAUNCH_ICON_RESOURCE = 3
RELAUNCH_DISPLAY_NAME = 4
APP_USER_MODEL_ID = 5


class PropertyKey(ctypes.Structure):
    _fields_ = [("format_id", GUID), ("property_id", ctypes.c_uint32)]


class PropVariant(ctypes.Structure):
    # Only VT_EMPTY and VT_LPWSTR are needed. The value union reserves two pointer-sized words.
    _fields_ = [
        ("vt", ctypes.c_uint16),
        ("reserved", ctypes.c_uint16 * 3),
        ("text", ctypes.c_wchar_p),
        ("padding", ctypes.c_void_p),
    ]


def _set_properties(hwnd: int, values: tuple[tuple[int, str | None], ...]) -> bool:
    ole32 = ctypes.windll.ole32
    initialized = ole32.CoInitializeEx(None, 2) >= 0  # COINIT_APARTMENTTHREADED
    try:
        store = ctypes.c_void_p()
        result = ctypes.windll.shell32.SHGetPropertyStoreForWindow(
            ctypes.c_void_p(hwnd), ctypes.byref(IID_IPROPERTY_STORE), ctypes.byref(store)
        )
        if result < 0:
            return False
        vtable = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])  # IUnknown::Release
        set_value = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(PropertyKey), ctypes.POINTER(PropVariant)
        )(vtable[6])  # IPropertyStore::SetValue
        try:
            success = True
            for property_id, value in values:
                key = PropertyKey(PROPERTY_SET, property_id)
                variant = PropVariant(vt=31 if value is not None else 0, text=value)  # VT_LPWSTR / VT_EMPTY
                if set_value(store, ctypes.byref(key), ctypes.byref(variant)) < 0:
                    success = False
            return success
        finally:
            release(store)
    finally:
        if initialized:
            ole32.CoUninitialize()


def register_taskbar_window(hwnd: int, app_id: str, name: str, launcher: Path) -> bool:
    # The shell refreshes its taskbar entry when the application ID is set.
    properties = (
        (RELAUNCH_COMMAND, f'"{launcher}"'),
        (RELAUNCH_ICON_RESOURCE, f"{launcher},-101"),  # launcher.rc
        (RELAUNCH_DISPLAY_NAME, name),
        (APP_USER_MODEL_ID, app_id),
    )
    if _set_properties(hwnd, properties):
        return True
    clear_taskbar_window(hwnd)
    return False


def clear_taskbar_window(hwnd: int) -> None:
    _set_properties(hwnd, (
        (RELAUNCH_COMMAND, None),
        (RELAUNCH_ICON_RESOURCE, None),
        (RELAUNCH_DISPLAY_NAME, None),
        (APP_USER_MODEL_ID, None),
    ))
