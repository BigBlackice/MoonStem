"""Desktop entry point for MoonStem's CLI workflow."""

import logging
import os
import queue
import subprocess
import tempfile
import threading
import tkinter as tk
from contextlib import suppress
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from moonstem import ASSETS_DIR, COMPILED_EXE, PROJECTS_DIR, ROOT, STEMS_DIR, command_line, project_inputs, unique_project
from window_theme import follow_system_titlebar


def configure_theme(root, title_size=23, button_padding=(10, 7)):
    root.configure(bg="#111521")
    style = ttk.Style(root)
    style.theme_use("clam")
    background = "#1b2130"
    surface = "#252d3e"
    text = "#e8eaf2"
    muted = "#a5b0c6"
    border = "#45536c"
    accent = "#5269a1"
    foreground = [("disabled", muted), ("!disabled", text)]
    hover = [("disabled", surface), ("pressed", "#425373"), ("active", "#344159")]
    style.configure(".", background=background, foreground=text, fieldbackground=surface,
                    selectbackground=accent, selectforeground="white", insertcolor=text,
                    bordercolor=border, lightcolor=border, darkcolor=border,
                    troughcolor="#151b29", font=("Segoe UI", 10))
    style.configure("TButton", background=surface, padding=button_padding)
    style.map("TButton", background=hover, foreground=foreground,
              bordercolor=[("focus", "#a4b9ef"), ("!focus", border)])
    style.configure("Accent.TButton", background=accent, foreground="white")
    style.map("Accent.TButton", background=[("disabled", surface), ("pressed", "#3b5188"), ("active", "#465c95")],
              foreground=[("disabled", muted), ("!disabled", "white")])
    for control in ("TEntry", "TCombobox"):
        style.configure(control, fieldbackground=surface, foreground=text, selectbackground=accent, selectforeground="white")
        style.map(control, fieldbackground=[("disabled", background), ("readonly", surface), ("!disabled", surface)],
                  foreground=foreground, selectbackground=[("!disabled", accent)], selectforeground=[("!disabled", "white")],
                  bordercolor=[("focus", "#a4b9ef"), ("!focus", border)])
    style.configure("TCombobox", background=surface, arrowcolor=text)
    style.map("TCombobox", background=hover, arrowcolor=foreground)
    style.configure("TCheckbutton", background=background, indicatorcolor=surface)
    style.map("TCheckbutton", foreground=foreground, background=[("active", "#344159")],
              indicatorcolor=[("disabled", surface), ("selected", accent)])
    style.configure("TScale", background=accent)
    style.map("TScale", background=hover)
    style.configure("TScrollbar", background=surface, arrowcolor=text)
    style.map("TScrollbar", background=hover, arrowcolor=foreground)
    style.configure("TProgressbar", background=accent)
    style.configure("TNotebook", background=background, bordercolor=border)
    style.configure("TNotebook.Tab", background=surface, foreground=text, padding=(18, 8))
    style.map("TNotebook.Tab", background=[("selected", accent), ("active", "#344159")],
              foreground=[("selected", "white"), ("!selected", text)])
    style.configure("Title.TLabel", font=("Segoe UI", title_size, "bold"))
    style.configure("Section.TLabel", font=("Segoe UI", 13, "bold"))
    style.configure("Drop.TFrame", borderwidth=1, relief="solid")
    for option, color in (("background", surface), ("foreground", text),
                          ("selectBackground", accent), ("selectForeground", "white")):
        root.option_add(f"*TCombobox*Listbox.{option}", color)


class StemChooser(simpledialog.Dialog):
    """Select a stem directory or ZIP in a single browser."""

    def __init__(self, parent, initial):
        initial = Path(initial).expanduser() if initial else Path.home()
        self.directory = initial if initial.is_dir() else initial.parent
        if not self.directory.is_dir():
            self.directory = Path.home()
        super().__init__(parent, title="Choose audio stems")

    def body(self, parent):
        follow_system_titlebar(self)
        self.configure(background="#1b2130")
        parent.configure(background="#1b2130")
        ttk.Label(parent, text="Double-click folders to browse.").pack(anchor="w")
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=6)
        self.path = tk.StringVar(value=str(self.directory))
        entry = ttk.Entry(row, textvariable=self.path, width=65)
        entry.pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Go", command=self.navigate).pack(side="left", padx=4)
        ttk.Button(row, text="Up", command=lambda: self.show_directory(self.directory.parent)).pack(side="left")
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        self.files = tk.Listbox(frame, height=16, bg="#252d3e", fg="#e8eaf2", selectbackground="#5269a1",
                                selectforeground="white", exportselection=False)
        scrollbar = ttk.Scrollbar(frame, command=self.files.yview)
        self.files.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.files.pack(side="left", fill="both", expand=True)
        self.files.bind("<<ListboxSelect>>", self.select)
        self.files.bind("<Double-Button-1>", self.open_selected)
        self.show_directory(self.directory)
        return entry

    def buttonbox(self):
        row = ttk.Frame(self, padding=8)
        row.pack(fill="x")
        ttk.Button(row, text="Use selected", style="Accent.TButton", command=self.ok).pack(side="right")
        ttk.Button(row, text="Cancel", command=self.cancel).pack(side="right", padx=6)
        self.bind("<Return>", self.ok)
        self.bind("<Escape>", self.cancel)

    def show_directory(self, directory):
        try:
            entries = sorted((p for p in directory.iterdir() if p.is_dir() or p.suffix.lower() == ".zip"),
                             key=lambda p: (not p.is_dir(), p.name.casefold()))
        except OSError as exc:
            messagebox.showerror("Choose audio stems", str(exc), parent=self)
            return
        self.directory = directory.resolve()
        self.path.set(str(self.directory))
        self.items = entries
        self.files.delete(0, "end")
        for path in entries:
            self.files.insert("end", path.name + ("/" if path.is_dir() else ""))

    def select(self, _event):
        selection = self.files.curselection()
        if selection:
            self.path.set(str(self.items[selection[0]]))

    def open_selected(self, event):
        self.select(event)
        if Path(self.path.get()).is_dir():
            self.navigate()
        else:
            self.ok()

    def navigate(self):
        if self.path.get().strip():
            self.show_directory(Path(self.path.get().strip()).expanduser())

    def validate(self):
        path = Path(self.path.get().strip()).expanduser()
        if self.path.get().strip() and (path.is_dir() or (path.is_file() and path.suffix.lower() == ".zip")):
            self.result = str(path.resolve())
            return True
        messagebox.showinfo("Choose audio stems", "Select an existing folder or ZIP file.", parent=self)
        return False


def launch(initial_project=None):
    from visualizer import build_studio

    working_dir = Path.cwd() if COMPILED_EXE else ROOT
    try:
        from tkinterdnd2 import DND_FILES, TkinterDnD
    except ImportError:
        DND_FILES = None
        root = tk.Tk()
    else:
        try:
            root = TkinterDnD.Tk()
        except RuntimeError as exc:
            # TkDnD creates the Tk root before loading its native library.
            # Keep that root usable on platforms without a working TkDnD build.
            root = tk._default_root or tk.Tk()
            DND_FILES = None
            logging.getLogger("moonstem").warning("Drag and drop unavailable: %s", exc)
    if os.name == "nt":
        root.withdraw()
    root.title("MoonStem")
    if os.name == "nt":
        with suppress(tk.TclError):
            root.iconbitmap(default=str(ASSETS_DIR / "icons" / "moonstem.ico"))
    root.geometry("1180x820")
    root.minsize(890, 650)
    configure_theme(root)

    layout = ttk.Frame(root, padding=16)
    layout.pack(fill="both", expand=True)
    ttk.Label(layout, text="MoonStem", style="Title.TLabel").pack(anchor="w", pady=(0, 10))
    tabs = ttk.Notebook(layout)
    tabs.pack(fill="both", expand=True)
    midi_tab = ttk.Frame(tabs, padding=16)
    stem_tab = ttk.Frame(tabs, padding=16)
    visual_tab = ttk.Frame(tabs)
    tabs.add(midi_tab, text="MIDI preparation")
    tabs.add(stem_tab, text="Stem preparation")
    tabs.add(visual_tab, text="Visualizer")

    studio_busy, close_studio = build_studio(visual_tab)
    def columns(tab):
        work = ttk.Frame(tab)
        work.pack(fill="both", expand=True)
        left = ttk.Frame(work, padding=(0, 0, 16, 0))
        left.pack(side="left", fill="both", expand=True)
        right = ttk.Frame(work)
        right.pack(side="right", fill="both", expand=True)
        return left, right

    left, right = columns(midi_tab)
    stem_left, stem_right = columns(stem_tab)

    automatic_parent = None if initial_project else PROJECTS_DIR
    automatic_path = automatic_parent
    project = tk.StringVar(value=str(initial_project or automatic_path))
    stems = tk.StringVar()
    no_cleanup = tk.BooleanVar(value=False)
    no_melody = tk.BooleanVar(value=False)
    project_hint = tk.StringVar()
    status = tk.StringVar(value="Choose stems or a project.")
    stem_parent = stem_path = STEMS_DIR
    stem_folder = tk.StringVar(value=str(stem_path))
    audio_source = tk.StringVar()
    send_to_midi = tk.BooleanVar(value=True)
    stem_status = tk.StringVar(value="Choose audio.")
    events = queue.Queue()
    process = None
    task_dir = None
    job_output = None
    job_reserved = None
    poll_timer = None
    closing = False
    loaded_project = None
    selection_error = False

    def generate_project(parent, name):
        nonlocal automatic_parent, automatic_path
        automatic_parent = parent
        automatic_path = unique_project(parent, name)
        project.set(str(automatic_path))

    def choose_project():
        nonlocal automatic_parent, automatic_path
        current = Path(project.get()).expanduser()
        initial = current if current.is_dir() else current.parent
        path = filedialog.askdirectory(parent=root, title="Choose project or parent folder",
                                       initialdir=str(initial if initial.is_dir() else Path.home()))
        if path:
            folder = Path(path).resolve()
            if (folder / "project.json").is_file():
                automatic_parent = automatic_path = None
                project.set(str(folder))
            else:
                automatic_parent = automatic_path = folder
                project.set(str(folder))
                auto_name()

    def choose_stems():
        path = StemChooser(root, stems.get()).result
        if path:
            stems.set(path)

    def auto_name(*_):
        if process is not None or loaded_project or not stems.get().strip() or not project.get().strip():
            return
        path = Path(project.get().strip()).expanduser()
        if path in (PROJECTS_DIR, automatic_parent):
            parent = path
        elif automatic_parent and path == automatic_path:
            parent = automatic_parent
        else:
            return
        source = Path(stems.get().strip()).expanduser()
        if source.is_dir() or (source.is_file() and source.suffix.lower() == ".zip"):
            generate_project(parent, source.name if source.is_dir() else source.stem)

    def field(parent, title, variable, chooser):
        ttk.Label(parent, text=title).pack(anchor="w", pady=(8, 2))
        row = ttk.Frame(parent)
        row.pack(fill="x")
        entry = ttk.Entry(row, textvariable=variable)
        entry.pack(side="left", fill="x", expand=True)
        browse = ttk.Button(row, text="Browse", command=chooser)
        browse.pack(side="left", padx=(5, 0))
        return entry, browse

    ttk.Label(left, text="Project", style="Section.TLabel").pack(anchor="w")
    project_controls = field(left, "Project folder", project, choose_project)
    ttk.Label(left, textvariable=project_hint, wraplength=410).pack(anchor="w", pady=(4, 9))
    drop_area = ttk.Frame(left, style="Drop.TFrame", padding=(9, 5, 9, 8))
    drop_area.pack(fill="x", pady=(0, 6))
    stem_controls = field(drop_area, "Audio stems (ZIP or folder)", stems, choose_stems)
    drop_hint = "Drop ZIP here." if DND_FILES is not None else "Browse for ZIP or folder."
    ttk.Label(drop_area, text=drop_hint).pack(anchor="w", pady=(4, 0))

    if DND_FILES is not None:
        def drop_zip(event):
            if process is not None or loaded_project or closing:
                return "refuse_drop"
            paths = root.tk.splitlist(event.data)
            if len(paths) == 1:
                path = Path(paths[0])
                if path.is_file() and path.suffix.lower() == ".zip":
                    stems.set(str(path.resolve()))
                    return "copy"
            return "refuse_drop"

        def register_drop(widget, handler):
            widget.drop_target_register(DND_FILES)
            widget.dnd_bind("<<Drop>>", handler)
            for child in widget.winfo_children():
                register_drop(child, handler)

        register_drop(drop_area, drop_zip)

    def activity(parent):
        ttk.Label(parent, text="Activity", style="Section.TLabel").pack(anchor="w")
        log = tk.Text(parent, wrap="word", bg="#101521", fg="#c5d6ff", insertbackground="white",
                      selectbackground="#5269a1", selectforeground="white", relief="flat",
                      font=("Consolas", 10), width=47, padx=10, pady=10, state="disabled")
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=log.yview)
        log.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y", pady=6)
        log.pack(side="left", fill="both", expand=True, pady=6)
        return log

    midi_log = activity(right)
    stem_log = activity(stem_right)

    def append(message):
        log = stem_log if job_output is not None else midi_log
        log.configure(state="normal")
        log.insert("end", message)
        log.see("end")
        log.configure(state="disabled")

    def prepare():
        if closing or process is not None:
            return
        if not project.get().strip():
            messagebox.showinfo("MoonStem", "Choose a project folder.", parent=root)
            return
        path = Path(project.get().strip()).expanduser().resolve()
        source = None
        reserved = None
        if loaded_project is None:
            source = Path(stems.get().strip()).expanduser()
            if not stems.get().strip() or not (source.is_dir() or (source.is_file() and source.suffix.lower() == ".zip")):
                messagebox.showinfo("MoonStem", "Choose a ZIP file or folder containing WAV stems.", parent=root)
                return
            if path == PROJECTS_DIR or path == automatic_parent:
                generate_project(path, source.name if source.is_dir() else source.stem)
                path = automatic_path
            if automatic_path == path:
                try:
                    if automatic_parent == PROJECTS_DIR:
                        automatic_parent.mkdir(parents=True, exist_ok=True)
                    while True:
                        try:
                            path.mkdir()
                            reserved = path
                            break
                        except FileExistsError:
                            generate_project(automatic_parent, source.name if source.is_dir() else source.stem)
                            path = automatic_path
                except OSError as exc:
                    messagebox.showerror("MoonStem", str(exc), parent=root)
                    return
        args = ["--midi", "--project", path]
        if source is not None:
            args.extend(["--input", source.resolve()])
        if no_cleanup.get():
            args.append("--no-cleanup")
        args.append("--no-melody" if no_melody.get() else "--extract-melody")
        start_job(args, reserved=reserved)

    def start_job(args, output=None, reserved=None):
        nonlocal process, task_dir, job_output, job_reserved
        try:
            task_dir = tempfile.TemporaryDirectory(prefix="moonstem-job-")
            cancel_path = Path(task_dir.name) / "cancel"
            process = subprocess.Popen(command_line(*args), cwd=working_dir, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                       errors="replace", env={**os.environ, "PYTHONIOENCODING": "utf-8",
                                                             "MOONSTEM_CANCEL_FILE": str(cancel_path)},
                                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        except OSError as exc:
            if task_dir is not None:
                task_dir.cleanup()
                task_dir = None
            if reserved is not None:
                with suppress(OSError):
                    reserved.rmdir()
            messagebox.showerror("MoonStem", str(exc), parent=root)
            return
        job_output = output
        job_reserved = reserved
        append("\nPrepare stems\n" if output is not None else "\nPrepare MIDI\n")
        current_status = stem_status if output is not None else status
        current_status.set("Preparing stems..." if output is not None else "Preparing MIDI...")
        update_controls()
        (stem_cancel if output is not None else cancel).configure(state="normal")
        job = process

        def watch():
            with job.stdout:
                for line in job.stdout:
                    events.put(("text", line))
            events.put(("done", job.wait()))

        threading.Thread(target=watch, daemon=True).start()

    prepare_button = ttk.Button(left, text="Prepare MIDI", command=prepare, style="Accent.TButton", padding=(12, 14))
    prepare_button.pack(fill="x", pady=(18, 8))
    midi_options = ttk.Frame(left)
    midi_options.pack(fill="x")
    cleanup_checkbox = ttk.Checkbutton(midi_options, text="don't clean midi", variable=no_cleanup)
    cleanup_checkbox.pack(side="left", padx=(0, 16))
    melody_checkbox = ttk.Checkbutton(midi_options, text="don't extract melody", variable=no_melody)
    melody_checkbox.pack(side="left")

    def auto_stem_name(*_):
        nonlocal stem_path
        if process is not None or stem_folder.get() != str(stem_path):
            return
        source = Path(audio_source.get().strip()).expanduser()
        if source.is_file() and source.suffix.lower() in (".wav", ".mp3"):
            stem_path = unique_project(stem_parent, source.stem)
            stem_folder.set(str(stem_path))

    def choose_stem_folder():
        nonlocal stem_parent, stem_path
        current = Path(stem_folder.get()).expanduser()
        initial = current if current.is_dir() else current.parent
        path = filedialog.askdirectory(parent=root, title="Choose stem parent folder",
                                       initialdir=str(initial if initial.is_dir() else Path.home()))
        if path:
            stem_parent = stem_path = Path(path).resolve()
            stem_folder.set(str(stem_path))
            auto_stem_name()

    def choose_audio():
        path = filedialog.askopenfilename(parent=root, title="Choose audio",
                                          filetypes=[("Audio", "*.wav *.mp3 *.WAV *.MP3"), ("All files", "*")])
        if path:
            audio_source.set(path)

    def prepare_stems():
        nonlocal stem_parent, stem_path
        if closing or process is not None:
            return
        source = Path(audio_source.get().strip()).expanduser()
        if not source.is_file() or source.suffix.lower() not in (".wav", ".mp3"):
            messagebox.showinfo("MoonStem", "Choose a WAV or MP3 file.", parent=root)
            return
        if not stem_folder.get().strip():
            messagebox.showinfo("MoonStem", "Choose a stem folder.", parent=root)
            return
        if stem_folder.get() == str(stem_path):
            stem_path = unique_project(stem_parent, source.stem)
            stem_folder.set(str(stem_path))
        output = Path(stem_folder.get().strip()).expanduser().resolve()
        if output == STEMS_DIR or output.is_dir():
            stem_parent = output
            stem_path = unique_project(stem_parent, source.stem)
            stem_folder.set(str(stem_path))
            output = stem_path
        start_job(["--stems", "--input", source.resolve(), "--output", output], output)

    ttk.Label(stem_left, text="Stems", style="Section.TLabel").pack(anchor="w")
    output_controls = field(stem_left, "Stem folder", stem_folder, choose_stem_folder)
    ttk.Label(stem_left, text="Auto-named from audio. Browse for parent.").pack(anchor="w", pady=(4, 9))
    audio_drop = ttk.Frame(stem_left, style="Drop.TFrame", padding=(9, 5, 9, 8))
    audio_drop.pack(fill="x", pady=(0, 6))
    audio_controls = field(audio_drop, "Audio (WAV or MP3)", audio_source, choose_audio)
    ttk.Label(audio_drop, text="Drop audio here." if DND_FILES is not None else "Browse for audio.").pack(anchor="w", pady=(4, 0))
    if DND_FILES is not None:
        def drop_audio(event):
            if process is not None or closing:
                return "refuse_drop"
            paths = root.tk.splitlist(event.data)
            if len(paths) == 1:
                path = Path(paths[0])
                if path.is_file() and path.suffix.lower() in (".wav", ".mp3"):
                    audio_source.set(str(path.resolve()))
                    return "copy"
            return "refuse_drop"

        register_drop(audio_drop, drop_audio)

    stem_button = ttk.Button(stem_left, text="Prepare stems", command=prepare_stems,
                             style="Accent.TButton", padding=(12, 14))
    stem_button.pack(fill="x", pady=(18, 8))
    send_checkbox = ttk.Checkbutton(stem_left, text="Send stems to MIDI", variable=send_to_midi)
    send_checkbox.pack(anchor="w")

    def update_controls():
        busy = process is not None
        for widget in project_controls:
            widget.configure(state="disabled" if busy else "normal")
        stem_entry, stem_browse = stem_controls
        stem_entry.configure(state="disabled" if busy else "readonly" if loaded_project else "normal")
        stem_browse.configure(state="disabled" if busy or loaded_project else "normal")
        prepare_button.configure(state="disabled" if busy or selection_error else "normal")
        for checkbox in (cleanup_checkbox, melody_checkbox):
            checkbox.configure(state="disabled" if busy else "normal")
        for widget in (*output_controls, *audio_controls, stem_button):
            widget.configure(state="disabled" if busy else "normal")

    def load_selected_project(*_):
        nonlocal loaded_project, selection_error
        if process is not None:
            return
        previous = loaded_project
        loaded_project = None
        selection_error = False
        try:
            path = Path(project.get().strip()).expanduser().resolve() if project.get().strip() else None
            if path is not None and (path / "project.json").is_file():
                values, count = project_inputs(path)
                loaded_project = path
                stems.set(values["stems"])
                project_hint.set(f"Loaded ({count} {'stem' if count == 1 else 'stems'})")
                status.set(f"Ready: {path.name}")
            else:
                project_hint.set("Auto-named from stems. Browse for parent or project.")
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            selection_error = True
            project_hint.set(f"Cannot load project: {exc}")
        if loaded_project is None and previous is not None:
            stems.set("")
            status.set("Choose stems or a project.")
        update_controls()

    def cancel_task():
        if process and task_dir and process.poll() is None:
            (Path(task_dir.name) / "cancel").touch()
            current_status = stem_status if job_output is not None else status
            current_status.set("Cancelling task...")
            (stem_cancel if job_output is not None else cancel).configure(state="disabled")

    def footer(tab, current_status):
        row = ttk.Frame(tab)
        row.pack(fill="x", pady=(8, 0))
        ttk.Label(row, textvariable=current_status, wraplength=650).pack(side="left")
        button = ttk.Button(row, text="Cancel task", state="disabled", command=cancel_task)
        button.pack(side="right")
        return button

    cancel = footer(midi_tab, status)
    stem_cancel = footer(stem_tab, stem_status)

    def poll():
        nonlocal process, task_dir, job_output, job_reserved, poll_timer
        poll_timer = None
        while not events.empty():
            kind, value = events.get_nowait()
            if kind == "text":
                append(value)
            elif kind == "done":
                was_cancelled = task_dir and (Path(task_dir.name) / "cancel").exists()
                process = None
                if task_dir:
                    task_dir.cleanup()
                    task_dir = None
                if value != 0 and job_reserved is not None:
                    with suppress(OSError):
                        job_reserved.rmdir()
                job_reserved = None
                if not closing:
                    output = job_output
                    current_status = stem_status if output is not None else status
                    if output is None:
                        load_selected_project()  # Import may have completed even if transcription failed.
                    else:
                        update_controls()
                    if was_cancelled and value != 0:
                        current_status.set("Task cancelled.")
                    elif value == 0:
                        current_status.set("Stems ready." if output is not None else "MIDI ready in midi/.")
                        if output is not None and send_to_midi.get():
                            if loaded_project or selection_error or not project.get().strip() or project.get() == str(automatic_path):
                                generate_project(automatic_parent or PROJECTS_DIR, output.name)
                            stems.set(str(output))
                            tabs.select(midi_tab)
                    else:
                        current_status.set(f"Failed (exit {value}). See activity.")
                    (stem_cancel if output is not None else cancel).configure(state="disabled")
                job_output = None
        if closing and process is None and not studio_busy():
            root.destroy()
            return
        poll_timer = root.after(100, poll)

    def cancel_poll(event):
        nonlocal poll_timer
        if event.widget is root and poll_timer is not None:
            root.after_cancel(poll_timer)
            poll_timer = None

    def close():
        nonlocal closing
        if closing:
            return
        if process is not None or studio_busy():
            if not messagebox.askyesno("MoonStem", "Cancel the active tasks and close MoonStem?", parent=root):
                return
            closing = True
            cancel_task()
            close_studio()
        else:
            root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    root.bind("<Destroy>", cancel_poll, add="+")
    project.trace_add("write", load_selected_project)
    stems.trace_add("write", auto_name)
    audio_source.trace_add("write", auto_stem_name)
    load_selected_project()
    follow_system_titlebar(root)
    if os.name == "nt":
        root.deiconify()
    poll_timer = root.after(100, poll)
    root.mainloop()
