"""Desktop entry point for Moonstem's CLI workflow."""

import os
import queue
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from moonstem import COMPILED_EXE, PROJECTS_DIR, ROOT, command_line


def launch():
    working_dir = Path.cwd() if COMPILED_EXE else ROOT
    root = tk.Tk()
    root.title("Moonstem")
    root.geometry("1080x820")
    root.minsize(850, 620)
    root.configure(bg="#111521")
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background="#1b2130", foreground="#e8eaf2", fieldbackground="#252d3e", font=("Segoe UI", 10))
    style.configure("TButton", padding=(10, 7))
    style.configure("Accent.TButton", background="#687bb4", foreground="white")
    style.configure("Title.TLabel", font=("Segoe UI", 23, "bold"))
    style.configure("Section.TLabel", font=("Segoe UI", 13, "bold"))

    layout = ttk.Frame(root, padding=23)
    layout.pack(fill="both", expand=True, padx=10, pady=10)
    ttk.Label(layout, text="Moonstem", style="Title.TLabel").pack(anchor="w")
    ttk.Label(layout, text="Suno stems • DAW arrangement • YouTube video").pack(anchor="w", pady=(0, 20))
    work = ttk.Frame(layout)
    work.pack(fill="both", expand=True)
    left_host = ttk.Frame(work, padding=(0, 0, 14, 0))
    left_host.pack(side="left", fill="both", expand=True)
    scroll = tk.Canvas(left_host, bg="#1b2130", highlightthickness=0, width=430)
    scroll_bar = ttk.Scrollbar(left_host, orient="vertical", command=scroll.yview)
    scroll.configure(yscrollcommand=scroll_bar.set)
    scroll_bar.pack(side="right", fill="y")
    scroll.pack(side="left", fill="both", expand=True)
    left = ttk.Frame(scroll, padding=(0, 0, 10, 0))
    left_window = scroll.create_window((0, 0), window=left, anchor="nw")
    left.bind("<Configure>", lambda _: scroll.configure(scrollregion=scroll.bbox("all")))
    scroll.bind("<Configure>", lambda event: scroll.itemconfigure(left_window, width=event.width))

    def scroll_wheel(event):
        pointer = root.winfo_containing(event.x_root, event.y_root)
        if pointer and str(pointer).startswith(str(left_host)):
            direction = -1 if event.num == 4 else 1 if event.num == 5 else -1 if event.delta > 0 else 1
            scroll.yview_scroll(direction, "units")

    root.bind_all("<MouseWheel>", scroll_wheel)
    root.bind_all("<Button-4>", scroll_wheel)
    root.bind_all("<Button-5>", scroll_wheel)
    right = ttk.Frame(work)
    right.pack(side="right", fill="both", expand=True)

    project = tk.StringVar(value=str(PROJECTS_DIR / "new-song"))
    mix = tk.StringVar()
    stems = tk.StringVar()
    art = tk.StringVar()
    master = tk.StringVar()
    visualizer = tk.BooleanVar(value=True)
    status = tk.StringVar(value="Choose a new or existing project.")
    events = queue.Queue()
    process = None
    task_dir = None
    closing = False
    buttons = []

    def button(parent, title, action, accent=False):
        widget = ttk.Button(parent, text=title, command=action, style="Accent.TButton" if accent else "TButton")
        buttons.append(widget)
        return widget

    def select(variable, directories=False, types=None):
        path = filedialog.askdirectory() if directories else filedialog.askopenfilename(filetypes=types)
        if path:
            variable.set(path)

    def field(title, variable, chooser, extra=None):
        ttk.Label(left, text=title).pack(anchor="w", pady=(8, 2))
        row = ttk.Frame(left)
        row.pack(fill="x")
        ttk.Entry(row, textvariable=variable).pack(side="left", fill="x", expand=True)
        button(row, "Browse", chooser).pack(side="left", padx=(5, 0))
        if extra:
            button(row, "Folder", extra).pack(side="left", padx=(4, 0))

    ttk.Label(left, text="Project", style="Section.TLabel").pack(anchor="w")
    field("Project folder", project, lambda: select(project, directories=True))
    ttk.Label(left, text="For a new song, type a new folder name.", wraplength=410).pack(anchor="w", pady=(4, 9))
    field("Original Suno WAV", mix, lambda: select(mix, types=[("WAV audio", "*.wav")]))
    field("Suno stems (WAV, ZIP or folder)", stems, lambda: select(stems, types=[("Audio or ZIP", "*.zip *.wav")]), lambda: select(stems, directories=True))
    field("Cover artwork", art, lambda: select(art, types=[("Artwork", "*.png *.jpg *.jpeg *.webp *.bmp")]))

    ttk.Label(right, text="Activity", style="Section.TLabel").pack(anchor="w")
    log = tk.Text(right, wrap="word", bg="#101521", fg="#c5d6ff", insertbackground="white",
                  relief="flat", font=("Consolas", 10), width=47, padx=10, pady=10, state="disabled")
    scrollbar = ttk.Scrollbar(right, orient="vertical", command=log.yview)
    log.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side="right", fill="y", pady=6)
    log.pack(side="left", fill="both", expand=True, pady=6)

    def append(message):
        log.configure(state="normal")
        log.insert("end", message)
        log.see("end")
        log.configure(state="disabled")

    def run(command, *args):
        nonlocal process, task_dir
        if process is not None:
            return
        task_dir = tempfile.TemporaryDirectory(prefix="moonstem-job-")
        cancel_path = Path(task_dir.name) / "cancel"
        try:
            process = subprocess.Popen(command_line("-m", command, *args), cwd=working_dir, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                       errors="replace", env={**os.environ, "PYTHONIOENCODING": "utf-8",
                                                             "MOONSTEM_CANCEL_FILE": str(cancel_path)},
                                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        except OSError as exc:
            task_dir.cleanup()
            task_dir = None
            messagebox.showerror("Moonstem", str(exc))
            return
        append(f"\n▶ {command.title()}\n")
        status.set(f"Running {command}…")
        for widget in buttons:
            widget.configure(state="disabled")
        cancel.configure(state="normal")
        job = process

        def watch():
            with job.stdout:
                for line in job.stdout:
                    events.put(("text", line))
            events.put(("done", job.wait()))

        threading.Thread(target=watch, daemon=True).start()

    def ingest():
        if not all(value.get().strip() for value in (project, stems)):
            messagebox.showinfo("Moonstem", "Choose a project folder and stems.")
            return
        extra = []
        if mix.get().strip():
            extra.extend(["--mix", Path(mix.get().strip()).expanduser().resolve()])
        if art.get().strip():
            extra.extend(["--art", Path(art.get().strip()).expanduser().resolve()])
        run("midi", "--import-only", "--project", Path(project.get().strip()).expanduser().resolve(),
            "--input", Path(stems.get().strip()).expanduser().resolve(), *extra)

    def existing():
        if not project.get().strip():
            messagebox.showinfo("Moonstem", "Choose a project folder first.")
            return None
        path = Path(project.get().strip()).expanduser().resolve()
        if (path / "project.json").is_file():
            return path
        messagebox.showinfo("Moonstem", "Choose an existing project or import one first.")
        return None

    def stage(*args):
        path = existing()
        if path:
            run("midi", "--project", path, *args)

    def open_project():
        path = existing()
        if path:
            try:
                if os.name == "nt":
                    os.startfile(path)
                else:
                    subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
            except OSError as exc:
                messagebox.showerror("Moonstem", str(exc))

    def studio():
        path = existing()
        if path:
            try:
                editor = subprocess.Popen(command_line("-m", "gui", "--studio", "--project", path), cwd=working_dir,
                                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                          errors="replace", env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                                          creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            except OSError as exc:
                messagebox.showerror("Moonstem", str(exc))
                return

            def watch_editor():
                output, _ = editor.communicate()
                if editor.returncode:
                    events.put(("studio_error", output.strip() or "Visualizer studio could not start."))

            threading.Thread(target=watch_editor, daemon=True).start()

    def export(*args):
        path = existing()
        if path:
            extra = ["--input", Path(master.get().strip()).expanduser().resolve()] if master.get().strip() else []
            if visualizer.get():
                extra.append("--visualizer")
            run("video", "--project", path, *extra, *args)

    button(left, "Import Suno project", ingest, True).pack(fill="x", pady=(13, 15))
    ttk.Label(left, text="DAW preparation", style="Section.TLabel").pack(anchor="w")
    row = ttk.Frame(left)
    row.pack(fill="x", pady=6)
    button(row, "Analyze", lambda: stage("--analyze-only")).pack(side="left", fill="x", expand=True, padx=(0, 5))
    button(row, "Prepare MIDI", stage, True).pack(side="left", fill="x", expand=True)
    button(left, "Open project folder", open_project).pack(fill="x", pady=(0, 12))
    ttk.Label(left, text="Video export", style="Section.TLabel").pack(anchor="w")
    field("Custom master WAV (optional)", master, lambda: select(master, types=[("WAV audio", "*.wav")]))
    ttk.Label(left, text="Default: master.wav inside your project.").pack(anchor="w", pady=(3, 5))
    ttk.Checkbutton(left, text="Include visualizer", variable=visualizer).pack(anchor="w", pady=4)
    row = ttk.Frame(left)
    row.pack(fill="x", pady=5)
    button(row, "Visualizer studio", studio).pack(side="left", fill="x", expand=True, padx=(0, 5))
    button(row, "10 sec preview", lambda: export("--preview-seconds", "10")).pack(side="left", fill="x", expand=True)
    button(left, "Render YouTube MP4", export, True).pack(fill="x", pady=(0, 8))

    footer = ttk.Frame(layout)
    footer.pack(fill="x", pady=(8, 0))
    ttk.Label(footer, textvariable=status, wraplength=650).pack(side="left")
    def cancel_task():
        if process and task_dir and process.poll() is None:
            (Path(task_dir.name) / "cancel").touch()
            status.set("Cancelling task…")
            cancel.configure(state="disabled")

    cancel = ttk.Button(footer, text="Cancel task", state="disabled", command=cancel_task)
    cancel.pack(side="right")

    def poll():
        nonlocal process, task_dir
        while not events.empty():
            kind, value = events.get_nowait()
            if kind == "text":
                append(value)
            elif kind == "studio_error":
                append(value + "\n")
                messagebox.showerror("Visualizer studio", value)
            elif kind == "done":
                was_cancelled = task_dir and (Path(task_dir.name) / "cancel").exists()
                process = None
                if task_dir:
                    task_dir.cleanup()
                    task_dir = None
                if closing:
                    root.destroy()
                    return
                status.set("Task cancelled." if was_cancelled and value != 0 else "Task complete." if value == 0 else f"Task ended (exit {value}). See activity for details.")
                cancel.configure(state="disabled")
                for widget in buttons:
                    widget.configure(state="normal")
        root.after(100, poll)

    def close():
        nonlocal closing
        if closing:
            return
        if process and not messagebox.askyesno("Moonstem", "Cancel the active task and close Moonstem?"):
            return
        if process:
            closing = True
            cancel_task()
        else:
            root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    root.after(100, poll)
    root.mainloop()
