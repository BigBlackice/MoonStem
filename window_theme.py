"""Use desktop-managed window decorations with the current color scheme."""

import ctypes
import os
import re
import subprocess
import sys


def watch_window_theme(window, update):
    pending = None

    def refresh():
        nonlocal pending
        pending = None
        update()

    def schedule(event=None):
        nonlocal pending
        if (event is None or event.widget is window) and pending is None:
            pending = window.after_idle(refresh)

    def cancel(event):
        nonlocal pending
        if event.widget is window and pending is not None:
            window.after_cancel(pending)
            pending = None

    window.bind("<Map>", schedule, add="+")
    window.bind("<FocusIn>", schedule, add="+")
    window.bind("<Destroy>", cancel, add="+")
    schedule()


def windows_dark_mode():
    import winreg

    preferences = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
                try:
                    preferences.append(bool(winreg.QueryValueEx(key, name)[0]))
                except OSError:
                    continue
    except OSError:
        pass
    if preferences:
        # Windows Custom mode can set the app and system themes independently.
        return not all(preferences)
    # MoonStem uses a dark widget theme even when there is no saved OS preference.
    return True


def windows_titlebar(window):
    from ctypes import wintypes

    try:
        user32 = ctypes.windll.user32
        get_ancestor = user32.GetAncestor
        get_ancestor.argtypes = (wintypes.HWND, wintypes.UINT)
        get_ancestor.restype = wintypes.HWND
        set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
        set_attribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
        set_attribute.restype = ctypes.c_long
        set_window_pos = user32.SetWindowPos
        set_window_pos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wintypes.UINT)
        set_window_pos.restype = wintypes.BOOL
        redraw = user32.RedrawWindow
        redraw.argtypes = (wintypes.HWND, ctypes.c_void_p, wintypes.HRGN, wintypes.UINT)
        redraw.restype = wintypes.BOOL
    except (AttributeError, OSError):
        return

    # Windows 10 also needs the application and its native window to opt in
    # to immersive dark mode. These theme APIs are unavailable on older builds.
    allow_dark_window = None
    build = sys.getwindowsversion().build
    if 17763 <= build < 22000:
        try:
            theme = ctypes.windll.uxtheme
            allow_dark_app = theme[135]
            if build >= 18362:
                allow_dark_app.argtypes = (ctypes.c_int,)
                allow_dark_app.restype = ctypes.c_int
                allow_dark_app(1)  # AllowDark
            else:
                allow_dark_app.argtypes = (ctypes.c_bool,)
                allow_dark_app.restype = ctypes.c_bool
                allow_dark_app(True)
            allow_dark_window = theme[133]
            allow_dark_window.argtypes = (wintypes.HWND, ctypes.c_bool)
            allow_dark_window.restype = ctypes.c_bool
        except (AttributeError, OSError):
            pass

    applied = None

    def update():
        nonlocal applied
        # Tk's client HWND is nested inside its native top-level wrapper.
        hwnd = get_ancestor(window.winfo_id(), 2)  # GA_ROOT
        dark = windows_dark_mode()
        if not hwnd or applied == (hwnd, dark):
            return
        if allow_dark_window is not None:
            allow_dark_window(hwnd, dark)
        value = wintypes.BOOL(dark)
        # Attribute 19 is used by older Windows 10 builds.
        for attribute in (20, 19):
            if set_attribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                break

        # Windows 11 can override the native caption color directly. This also
        # handles accent colors that would otherwise leave a bright title bar.
        caption = wintypes.DWORD(0x30211B if dark else 0xFFFFFFFF)
        foreground = wintypes.DWORD(0xF2EAE8 if dark else 0xFFFFFFFF)
        if set_attribute(hwnd, 35, ctypes.byref(caption), ctypes.sizeof(caption)) == 0:
            set_attribute(hwnd, 36, ctypes.byref(foreground), ctypes.sizeof(foreground))

        applied = (hwnd, dark)
        set_window_pos(hwnd, None, 0, 0, 0, 0, 0x37)  # FRAMECHANGED
        redraw(hwnd, None, None, 0x501)  # INVALIDATE | UPDATENOW | FRAME

    # Create Tk's real native wrapper while the window is still withdrawn,
    # then set its appearance before the compositor first draws the caption.
    window.update_idletasks()
    update()
    watch_window_theme(window, update)


def desktop_setting(*args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=1,
                              check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def linux_dark_mode():
    # The portal provides a common preference across GNOME, Plasma and other desktops.
    preference = desktop_setting(
        "gdbus", "call", "--session", "--dest", "org.freedesktop.portal.Desktop",
        "--object-path", "/org/freedesktop/portal/desktop",
        "--method", "org.freedesktop.portal.Settings.Read",
        "org.freedesktop.appearance", "color-scheme",
    )
    match = re.search(r"\buint32\s+([12])\b", preference)
    if match:
        return match.group(1) == "1"

    scheme = desktop_setting("gsettings", "get", "org.gnome.desktop.interface", "color-scheme")
    if "prefer-dark" in scheme:
        return True
    if "prefer-light" in scheme:
        return False
    theme = os.environ.get("GTK_THEME") or desktop_setting(
        "gsettings", "get", "org.gnome.desktop.interface", "gtk-theme")
    return any(name in theme.lower() for name in ("dark", "darcula", "dracula"))


def x11_titlebar(window):
    try:
        x11 = ctypes.CDLL("libX11.so.6")
        display_type = ctypes.c_void_p
        xid = ctypes.c_ulong
        x11.XOpenDisplay.argtypes = (ctypes.c_char_p,)
        x11.XOpenDisplay.restype = display_type
        x11.XCloseDisplay.argtypes = (display_type,)
        x11.XQueryTree.argtypes = (display_type, xid, ctypes.POINTER(xid), ctypes.POINTER(xid),
                                   ctypes.POINTER(ctypes.POINTER(xid)), ctypes.POINTER(ctypes.c_uint))
        x11.XQueryTree.restype = ctypes.c_int
        x11.XFree.argtypes = (ctypes.c_void_p,)
        x11.XInternAtom.argtypes = (display_type, ctypes.c_char_p, ctypes.c_int)
        x11.XInternAtom.restype = xid
        x11.XChangeProperty.argtypes = (display_type, xid, xid, xid, ctypes.c_int,
                                         ctypes.c_int, ctypes.c_char_p, ctypes.c_int)
        x11.XDeleteProperty.argtypes = (display_type, xid, xid)
    except (AttributeError, OSError):
        return

    applied = None

    def update():
        nonlocal applied
        if not window.winfo_ismapped():
            return
        dark = linux_dark_mode()
        client = window.winfo_id()
        if applied == (client, dark):
            return
        display = x11.XOpenDisplay(window.winfo_screen().encode())
        if not display:
            return
        try:
            root = xid()
            parent = xid()
            children = ctypes.POINTER(xid)()
            count = ctypes.c_uint()
            if not x11.XQueryTree(display, client, ctypes.byref(root), ctypes.byref(parent),
                                  ctypes.byref(children), ctypes.byref(count)):
                return
            if children:
                x11.XFree(children)
            # The window manager decorates Tk's X11 wrapper, not its inner client.
            wrapper = parent.value if parent.value != root.value else client
            variant = x11.XInternAtom(display, b"_GTK_THEME_VARIANT", 0)
            if dark:
                utf8 = x11.XInternAtom(display, b"UTF8_STRING", 0)
                x11.XChangeProperty(display, wrapper, variant, utf8, 8, 0, b"dark", 4)
            else:
                x11.XDeleteProperty(display, wrapper, variant)
            applied = (client, dark)
        finally:
            x11.XCloseDisplay(display)

    watch_window_theme(window, update)


def follow_system_titlebar(window):
    system = window.tk.call("tk", "windowingsystem")
    if system == "win32":
        windows_titlebar(window)
    elif system == "x11":
        x11_titlebar(window)
