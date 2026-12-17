"""Windows GUI resource diagnostics and lightweight startup checks."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from functools import wraps
import os


class ProcessMemoryCounters(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("page_fault_count", wintypes.DWORD),
        ("peak_working_set", ctypes.c_size_t), ("working_set", ctypes.c_size_t),
        ("peak_paged_pool", ctypes.c_size_t), ("paged_pool", ctypes.c_size_t),
        ("peak_nonpaged_pool", ctypes.c_size_t), ("nonpaged_pool", ctypes.c_size_t),
        ("pagefile", ctypes.c_size_t), ("peak_pagefile", ctypes.c_size_t),
        ("private_usage", ctypes.c_size_t),
    ]


def read_gui_resources() -> dict[str, int]:
    if os.name != "nt":
        return {}
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        process = kernel32.GetCurrentProcess()
        get_resources = ctypes.windll.user32.GetGuiResources
        get_resources.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        get_resources.restype = wintypes.DWORD
        values = {"gdi": get_resources(process, 0), "user": get_resources(process, 1)}
        counters = ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        get_memory = kernel32.K32GetProcessMemoryInfo
        get_memory.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessMemoryCounters), wintypes.DWORD)
        get_memory.restype = wintypes.BOOL
        if get_memory(process, ctypes.byref(counters), counters.cb):
            values.update(rss_mb=counters.working_set // (1024 ** 2), private_mb=counters.private_usage // (1024 ** 2))
        return values
    except (AttributeError, OSError):
        return {}


def low_system_memory() -> bool:
    if os.name != "nt":
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        create = kernel32.CreateMemoryResourceNotification
        create.argtypes = (ctypes.c_int,)
        create.restype = wintypes.HANDLE
        handle = create(0)  # LowMemoryResourceNotification
        if not handle:
            return False
        try:
            status = wintypes.BOOL()
            query = kernel32.QueryMemoryResourceNotification
            query.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL))
            query.restype = wintypes.BOOL
            return bool(query(handle, ctypes.byref(status)) and status.value)
        finally:
            close = kernel32.CloseHandle
            close.argtypes = (wintypes.HANDLE,)
            close.restype = wintypes.BOOL
            close(handle)
    except (AttributeError, OSError):
        return False


def install_deferred_canvas_paint(ctk) -> None:
    """Queue the native paint until Tk yields, avoiding a nested idle flush."""
    for widget_class in (ctk.CTkScrollbar, ctk.CTkOptionMenu):
        original = widget_class._draw
        if getattr(original, "_blog_helper_deferred_canvas", False):
            continue
        widget_class._draw = _without_idle_flush(original)


def _without_idle_flush(draw):
    @wraps(draw)
    def deferred_draw(widget, *args, **kwargs):
        canvas = widget._canvas
        previous = vars(canvas).get("update_idletasks")
        canvas.update_idletasks = lambda: None
        try:
            return draw(widget, *args, **kwargs)
        finally:
            if previous is None:
                del canvas.update_idletasks
            else:
                canvas.update_idletasks = previous

    deferred_draw._blog_helper_deferred_canvas = True
    return deferred_draw
