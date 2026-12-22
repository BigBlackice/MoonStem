"""Verify that a release binary launches its desktop window without arguments."""

import os
import signal
import subprocess
import tempfile
import time
from pathlib import Path


def windows_window(pid):
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    windows = []

    @callback_type
    def check(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            title = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, title, len(title))
            if title.value == "MoonStem":
                windows.append(hwnd)
        return True

    user32.EnumWindows(check, 0)
    return windows[0] if windows else None


def linux_window():
    result = subprocess.run(["xdotool", "search", "--onlyvisible", "--name", "^MoonStem$"],
                            capture_output=True, text=True, timeout=5)
    return result.stdout.strip().splitlines()[0] if result.returncode == 0 and result.stdout.strip() else None


def main():
    executable = Path(os.environ["MOONSTEM_EXE"]).resolve(strict=True)
    if os.name == "nt":
        import tkinter

        platform = "win-x64-tcl9" if tkinter.TclVersion >= 9 else "win-x64"
        native = executable.parent / "tkinterdnd2" / "tkdnd" / platform
        if not (native / "pkgIndex.tcl").is_file() or not list(native.glob("libtkdnd*.dll")):
            raise RuntimeError(f"Bundled TkDnD runtime missing from {native}")
    with tempfile.TemporaryDirectory() as working_dir, tempfile.TemporaryFile(mode="w+b") as log:
        if os.name == "nt":
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = subprocess.SW_HIDE
            options = {"creationflags": subprocess.CREATE_NO_WINDOW, "startupinfo": startup}
        else:
            options = {"start_new_session": True}
        process = subprocess.Popen([str(executable)], cwd=working_dir, stdout=log, stderr=subprocess.STDOUT, **options)
        try:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline and process.poll() is None:
                window = windows_window(process.pid) if os.name == "nt" else linux_window()
                if window:
                    # The title is set before building all widgets; wait for initialization.
                    time.sleep(2)
                    if process.poll() is None:
                        print("Compiled MoonStem GUI launched successfully.")
                        if os.name == "nt":
                            import ctypes
                            from ctypes import wintypes

                            post = ctypes.windll.user32.PostMessageW
                            post.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
                            post(window, 0x0010, 0, 0)  # WM_CLOSE
                            if process.wait(timeout=15) != 0:
                                raise RuntimeError("Compiled GUI did not close normally.")
                        return
                time.sleep(.25)
            log.seek(0)
            raise RuntimeError(f"MoonStem GUI did not launch.\n{log.read().decode('utf-8', 'replace')}")
        finally:
            if process.poll() is None:
                if os.name == "nt":
                    process.terminate()
                else:
                    os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    if os.name == "nt":
                        process.kill()
                    else:
                        os.killpg(process.pid, signal.SIGKILL)
                    process.wait()


if __name__ == "__main__":
    main()
