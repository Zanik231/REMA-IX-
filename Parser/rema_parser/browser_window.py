"""Capture the native Chromium toolbar from its own Windows window."""

import ctypes
from ctypes import wintypes
from threading import Lock
from time import monotonic, sleep
from uuid import uuid4


_capture_lock = Lock()
_MARKER_COLORS = ((239, 19, 183), (33, 218, 89))


class ToolbarCaptureError(OSError):
    pass


def _find_window(user32, marker):
    title = ctypes.create_unicode_buffer(256)
    window_class = ctypes.create_unicode_buffer(64)
    matched = None
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    @callback_type
    def visit(window, _):
        nonlocal matched
        user32.GetClassNameW(window, window_class, len(window_class))
        if window_class.value == "Chrome_WidgetWin_1":
            user32.GetWindowTextW(window, title, len(title))
            if title.value.startswith(marker):
                matched = window
                return False
        return True

    user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.EnumWindows(visit, 0)
    return matched


def capture_toolbar(page):
    with _capture_lock:
        try:
            return _capture_toolbar(page)
        except ToolbarCaptureError:
            return _capture_toolbar(page)


def _capture_toolbar(page):
    from PIL import ImageGrab

    user32 = ctypes.windll.user32
    title = page.title()
    marker = uuid4().hex
    page.evaluate("(title) => { document.title = title; }", marker)
    try:
        page.bring_to_front()
        deadline = monotonic() + 3
        window = None
        while not window and monotonic() < deadline:
            window = _find_window(user32, marker)
            if not window:
                sleep(0.05)
        if not window:
            raise ToolbarCaptureError("Окно Chromium не найдено в текущей графической сессии Windows.")
    finally:
        page.evaluate("(title) => { document.title = title; }", title)

    # A top-layer marker identifies the viewport even while the listing is scrolled.
    try:
        page.evaluate("""id => {
            const marker = document.createElement('div');
            marker.id = id;
            marker.popover = 'manual';
            marker.style.cssText = 'all:initial;position:fixed;inset:0 auto auto 16px;' +
                'width:64px;height:12px;margin:0;border:0;padding:0;pointer-events:none;' +
                'forced-color-adjust:none;background:' +
                'linear-gradient(90deg, #ef13b7 50%, #21da59 50%);';
            document.documentElement.append(marker);
            marker.showPopover();
        }""", marker)
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
        user32.SetForegroundWindow(window)
        deadline = monotonic() + 3
        while monotonic() < deadline:
            try:
                with ImageGrab.grab(window=window) as image:
                    toolbar = _crop_toolbar(image)
                    if toolbar is not None:
                        return toolbar
            except OSError:
                pass
            # Some RDP/GPU configurations omit Chromium's viewport from a
            # window-only capture. Sample the visible window on the desktop instead.
            if user32.GetForegroundWindow() == window:
                bounds = _visible_window_bounds(window)
                if bounds:
                    try:
                        with ImageGrab.grab(bbox=bounds, all_screens=True) as image:
                            if user32.GetForegroundWindow() == window:
                                toolbar = _crop_toolbar(image)
                                if toolbar is not None:
                                    return toolbar
                    except OSError:
                        pass
            sleep(0.1)
        raise ToolbarCaptureError("Chromium открылся, но Windows не вернула читаемый снимок его панели. "
                                  "Оставьте окно браузера на переднем плане и сеанс RDP открытым.")
    finally:
        page.evaluate("(id) => document.getElementById(id)?.remove()", marker)


def _visible_window_bounds(window):
    bounds = wintypes.RECT()
    get_attribute = ctypes.windll.dwmapi.DwmGetWindowAttribute
    get_attribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    if get_attribute(window, 9, ctypes.byref(bounds), ctypes.sizeof(bounds)) == 0:
        return bounds.left, bounds.top, bounds.right, min(bounds.bottom, bounds.top + 400)
    return None


def _crop_toolbar(image):
    boundary = _viewport_boundary(image)
    if boundary:
        return image.crop((0, 0, image.width, boundary))
    return None


def _viewport_boundary(image):
    pixels = image.load()
    left, right = _MARKER_COLORS

    def matches(pixel, color):
        return all(abs(value - expected) <= 24 for value, expected in zip(pixel, color))

    for y in range(1, min(image.height, 400)):
        for x in range(8, min(image.width - 8, 384), 4):
            if (pixels[x - 8, y][0] >= 215 and matches(pixels[x - 8, y], left)
                    and matches(pixels[x + 8, y], right)):
                return y
    return None
