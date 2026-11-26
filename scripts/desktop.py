"""Offline Windows case workspace for the existing SplatVR pipeline."""

import argparse
import json
import os
import re
import subprocess
import threading
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from queue import Empty, SimpleQueue
from tkinter import filedialog, messagebox, ttk

from reconstruct import engine_tools, reconstruct

from splatvr_studio.local_files import local_path
from splatvr_studio.projects import import_video
from splatvr_studio.reconstruction import project_source, supports_erp
from splatvr_studio.scene_package import export_package

NAVY = "#062745"
BLUE = "#004682"
PAPER = "#ffffff"
SURFACE = "#eef3f8"
EDGE = "#d4e0ec"
INK = "#132c43"
MUTED = "#51677b"
GREEN = "#17634f"
RED = "#a51e28"
FONT = "Segoe UI"
PROJECTIONS = {
    "Perspective (standard video)": "perspective",
    "360° (stitched ERP)": "equirectangular",
}
PRESETS = {"Quick": "fast", "Balanced": "balanced", "Quality": "high"}
STAGES = {
    "Created": "Preparing input",
    "ProbingVideo": "Reading source metadata",
    "PlanningFrames": "Selecting frames",
    "ExtractingFrames": "Extracting frames",
    "ExtractingFeatures": "Extracting features",
    "Matching": "Matching views",
    "Reconstructing": "Estimating camera poses",
    "TrainingSplats": "Preparing and training splats",
    "Exporting": "Validating and exporting",
}
PROGRESS = re.compile(r"^\s*(\d+(?:\.\d+)?)% (\w+):", re.MULTILINE)


def section(parent: tk.Misc, title: str) -> tk.Frame:
    frame = tk.Frame(parent, bg=PAPER, highlightbackground=EDGE, highlightthickness=1)
    tk.Label(frame, text=title, fg=INK, bg=PAPER, font=(FONT, 13, "bold")).pack(
        anchor="w", padx=20, pady=(12, 8)
    )
    return frame


def progress_tail(log: Path) -> tuple[float, str] | None:
    with log.open("rb") as stream:
        size = stream.seek(0, 2)
        stream.seek(max(0, size - 8192))
        tail = stream.read().decode("utf-8", errors="replace")
    last = list(PROGRESS.finditer(tail))
    if not last:
        return None
    percent, stage = last[-1].groups()
    return min(float(percent), 99.9), STAGES.get(stage, "Processing")


class CaseWorkspace:
    def __init__(self, root: tk.Tk, upstream: str, *, installed: bool = False) -> None:
        self.root = root
        self.installed = installed
        root.title("SplatVR Studio")
        root.geometry("1180x754")
        root.minsize(958, 730)
        root.configure(bg=SURFACE)
        root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(
            "TButton",
            font=(FONT, 10, "bold"),
            padding=(10, 7),
            background=PAPER,
            foreground=INK,
            bordercolor=EDGE,
        )
        style.configure("Primary.TButton", background=BLUE, foreground=PAPER, bordercolor=BLUE)
        style.map(
            "Primary.TButton",
            background=[("disabled", EDGE), ("active", "#075b9f")],
            foreground=[("disabled", MUTED)],
        )
        style.configure("TEntry", padding=(7, 6), foreground=INK, fieldbackground=PAPER)
        style.configure("TCombobox", padding=(6, 5), foreground=INK)
        style.configure("TCheckbutton", background=PAPER, foreground=INK, font=(FONT, 10))
        style.configure(
            "Horizontal.TProgressbar", background=BLUE, troughcolor=EDGE, bordercolor=EDGE
        )

        self.source = tk.StringVar()
        self.destination = tk.StringVar()
        self.engine_root: Path | None = None
        self.engine_probe: str | None = None
        try:
            if upstream:
                candidate = local_path(Path(upstream))
                self.engine_probe = str(engine_tools(candidate)["ffprobe"])
                self.engine_root = candidate
        except (OSError, ValueError):
            pass  # Keep project tools available and show the engine recovery message.
        self.projection = tk.StringVar(value=next(iter(PROJECTIONS)))
        self.erp_available = False
        self.projection_hint = tk.StringVar()
        self.preset = tk.StringVar(value="Quick")
        self.fps = tk.StringVar(value="3")
        self.preview = tk.BooleanVar(value=True)
        self.metadata = tk.StringVar(value="Import a local video to read its metadata.")
        self.activity = tk.StringVar(value="Ready")
        self.active = tk.StringVar(value="No project loaded")
        self.detail = tk.StringVar(value="Choose a video or open an existing SplatVR project.")
        self.result_text = tk.StringVar(value="Artifacts appear after a successful run.")
        self.percent = tk.DoubleVar(value=0)
        self.project: Path | None = None
        self.imported_source: str | None = None
        self.log: Path | None = None
        self.output: Path | None = None
        self.has_preview = False
        self.busy = False
        self.events: SimpleQueue[tuple[str, object]] = SimpleQueue()
        self.inputs: list[ttk.Widget] = []
        self.layout()
        self.source.trace_add("write", lambda *_: self.refresh_controls())
        self.destination.trace_add("write", lambda *_: self.refresh_controls())
        self.refresh_controls()
        self.root.after(250, self.poll)

    def field(
        self, parent: tk.Widget, label: str, value: tk.StringVar, browse: Callable[[], None]
    ) -> None:
        tk.Label(parent, text=label, bg=PAPER, fg=INK, font=(FONT, 10, "bold")).pack(anchor="w")
        row = tk.Frame(parent, bg=PAPER)
        row.pack(fill="x", pady=(3, 7))
        field = ttk.Entry(row, textvariable=value, font=(FONT, 10))
        button = ttk.Button(row, text="Browse…", command=browse)
        field.pack(side="left", fill="x", expand=True, padx=(0, 8))
        button.pack(side="right")
        self.inputs.extend((field, button))

    def layout(self) -> None:
        header = tk.Frame(self.root, bg=NAVY)
        header.pack(fill="x")
        tk.Label(header, text="SplatVR Studio", bg=NAVY, fg=PAPER, font=(FONT, 23, "bold")).pack(
            side="left", padx=26, pady=9
        )
        tk.Label(
            header, text="LOCAL PROCESSING", bg=NAVY, fg="#a9cce9", font=(FONT, 10, "bold")
        ).pack(side="right", padx=26)
        tk.Frame(self.root, bg="#2b76aa", height=3).pack(fill="x")
        page = tk.Frame(self.root, bg=SURFACE)
        page.pack(fill="both", expand=True, padx=24, pady=14)
        tk.Label(page, text="Case workspace", bg=SURFACE, fg=INK, font=(FONT, 22, "bold")).pack(
            anchor="w"
        )
        body = tk.Frame(page, bg=SURFACE)
        body.pack(fill="both", expand=True, pady=(11, 0))
        body.columnconfigure(0, weight=3, uniform="workspace")
        body.columnconfigure(1, weight=2, uniform="workspace")
        left = tk.Frame(body, bg=SURFACE)
        right = tk.Frame(body, bg=SURFACE)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        right.grid(row=0, column=1, sticky="nsew")
        source = section(left, "Source video")
        source.pack(fill="x", pady=(0, 12))
        form = tk.Frame(source, bg=PAPER)
        form.pack(fill="x", padx=20, pady=(0, 14))
        self.field(form, "MP4 or MOV file", self.source, self.choose_source)
        self.field(form, "Project folder", self.destination, self.choose_destination)
        open_button = ttk.Button(form, text="Open existing project…", command=self.choose_project)
        open_button.pack(side="left")
        self.inputs.append(open_button)
        self.import_button = ttk.Button(form, text="Import video", command=self.import_source)
        self.import_button.pack(side="right")
        tk.Label(
            source,
            textvariable=self.metadata,
            bg="#e9f2fa",
            fg=BLUE,
            font=(FONT, 10),
            anchor="w",
            padx=12,
            pady=8,
            wraplength=470,
            justify="left",
        ).pack(fill="x", padx=20, pady=(0, 11))

        settings = section(left, "Reconstruction settings")
        settings.pack(fill="x")
        fields = tk.Frame(settings, bg=PAPER)
        fields.pack(fill="x", padx=20, pady=(0, 14))
        tk.Label(fields, textvariable=self.active, bg=PAPER, fg=BLUE, font=(FONT, 10, "bold")).pack(
            anchor="w", pady=(0, 9)
        )
        if self.engine_root is None:
            tk.Label(
                fields,
                text=(
                    "Engine unavailable. Reinstall SplatVR Studio."
                    if self.installed
                    else "Engine unavailable. Open the installed SplatVR Studio from Start."
                ),
                bg=PAPER,
                fg=RED,
                font=(FONT, 10),
                wraplength=420,
                justify="left",
            ).pack(anchor="w", pady=(0, 8))
        choices = tk.Frame(fields, bg=PAPER)
        choices.pack(fill="x", pady=(0, 8))
        for index, (label, value, options, width) in enumerate(
            (
                ("Projection", self.projection, tuple(PROJECTIONS), 23),
                ("Quality", self.preset, tuple(PRESETS), 10),
                ("Sample FPS", self.fps, (), 7),
            )
        ):
            cell = tk.Frame(choices, bg=PAPER)
            cell.grid(row=0, column=index, sticky="w", padx=(0, 12))
            tk.Label(cell, text=label, bg=PAPER, fg=INK, font=(FONT, 10, "bold")).pack(anchor="w")
            entry = (
                ttk.Combobox(
                    cell, textvariable=value, values=options, state="readonly", width=width
                )
                if options
                else ttk.Entry(cell, textvariable=value, width=width)
            )
            entry.pack(pady=(3, 0))
            if label == "Projection":
                self.projection_box = entry
            self.inputs.append(entry)
        tk.Label(
            fields,
            textvariable=self.projection_hint,
            bg=PAPER,
            fg=MUTED,
            font=(FONT, 9),
            justify="left",
            wraplength=450,
        ).pack(anchor="w", pady=(0, 8))
        check = ttk.Checkbutton(fields, text="Include offline preview", variable=self.preview)
        check.pack(side="left")
        self.inputs.append(check)
        self.run_button = ttk.Button(
            fields, text="Run reconstruction", style="Primary.TButton", command=self.run
        )
        self.run_button.pack(side="right")

        activity = section(right, "Run activity")
        activity.pack(fill="x", pady=(0, 12))
        self.stage = tk.Label(
            activity,
            textvariable=self.activity,
            fg=BLUE,
            bg=PAPER,
            font=(FONT, 16, "bold"),
            anchor="w",
        )
        self.stage.pack(fill="x", padx=20)
        ttk.Progressbar(activity, variable=self.percent, maximum=100).pack(
            fill="x", padx=20, pady=(10, 9)
        )
        self.wrapped(activity, self.detail)
        self.log_button = ttk.Button(activity, text="Open log folder", command=self.show_log)
        self.log_button.pack(anchor="w", padx=20, pady=(0, 15))

        results = section(right, "Reconstruction outputs")
        results.pack(fill="x")
        self.wrapped(results, self.result_text)
        actions = tk.Frame(results, bg=PAPER)
        actions.pack(anchor="w", padx=20, pady=(0, 15))
        self.preview_button = ttk.Button(
            actions, text="Open offline preview", command=self.show_preview
        )
        self.preview_button.pack(side="left", padx=(0, 7))
        self.files_button = ttk.Button(actions, text="Open exports", command=self.show_output)
        self.files_button.pack(side="left")
        more = tk.Frame(results, bg=PAPER)
        more.pack(anchor="w", padx=20, pady=(0, 12))
        self.project_button = ttk.Button(
            more, text="Open project folder", command=self.show_project
        )
        self.project_button.pack(side="left", padx=(0, 7))
        self.package_button = ttk.Button(more, text="Package scene…", command=self.package_scene)
        self.package_button.pack(side="left")

    @staticmethod
    def wrapped(parent: tk.Frame, value: tk.StringVar) -> None:
        label = tk.Label(
            parent,
            textvariable=value,
            bg=PAPER,
            fg=MUTED,
            justify="left",
            anchor="nw",
            font=(FONT, 10),
            pady=5,
        )
        label.pack(fill="x", padx=20, pady=(0, 12))
        label.bind("<Configure>", lambda event: label.configure(wraplength=max(1, event.width - 4)))

    def choose_source(self) -> None:
        path = filedialog.askopenfilename(parent=self.root, filetypes=[("Video", "*.mp4 *.mov")])
        if path:
            self.source.set(path)

    def choose_destination(self) -> None:
        path = filedialog.asksaveasfilename(
            parent=self.root, title="Name the new project folder", confirmoverwrite=False
        )
        if path:
            self.destination.set(path)

    def choose_project(self) -> None:
        if self.busy:
            return
        path = filedialog.askdirectory(parent=self.root, title="Open a SplatVR project")
        if path:
            project = Path(path)
            self.start(
                "Opening project",
                "Verifying the imported source checksum.",
                lambda: ("project", self.read_project(project)),
            )

    @staticmethod
    def read_project(project: Path) -> tuple[Path, str, str, bool]:
        project = local_path(project)
        source, _ = project_source(project)
        capture = json.loads(local_path(project / "project.json").read_text("utf-8"))["capture"]
        resolution = f"{capture['width']} x {capture['height']}"
        duration = capture["durationSeconds"]
        runtime = "Unknown duration" if duration is None else f"{duration:.1f} s"
        codec = capture["codec"].upper()
        erp = supports_erp(source, capture["width"], capture["height"], capture["rotationDegrees"])
        return project, str(source), f"{resolution}   •   {codec}   •   {runtime}", erp

    def import_source(self) -> None:
        if self.busy or (self.installed and self.engine_probe is None):
            return
        if not self.source.get().strip() or not self.destination.get().strip():
            messagebox.showerror(
                "Import video", "Choose an original video and a new project folder."
            )
            return
        source, project = Path(self.source.get()), Path(self.destination.get())

        def job() -> tuple[str, object]:
            probe = str(local_path(Path(self.engine_probe))) if self.engine_probe else None
            import_video(source, project, executable=probe)
            return "project", self.read_project(project)

        self.start("Importing video", "Copying the source and recording its checksum.", job)

    def run(self) -> None:
        project = self.project
        upstream = self.engine_root
        if self.busy or project is None or upstream is None or not self.is_active_source():
            return
        try:
            fps = float(self.fps.get())
            projection, quality = PROJECTIONS[self.projection.get()], PRESETS[self.preset.get()]
        except (KeyError, ValueError) as error:
            messagebox.showerror("Reconstruction settings", str(error), parent=self.root)
            return
        if projection == "equirectangular" and not self.erp_available:
            self.projection.set(next(iter(PROJECTIONS)))
            return
        preview = self.preview.get()

        def job() -> tuple[str, object]:
            report = reconstruct(
                project,
                upstream,
                fps,
                quality,
                projection=projection,
                preview=preview,
                on_log=lambda path: self.events.put(("log", path)),
            )
            result = json.loads(report.read_text("utf-8"))
            exports = json.loads(report.with_name("exports.json").read_text("utf-8"))
            return "result", (report.parent, result, exports)

        self.log = None
        self.start("Preparing reconstruction", "Starting the local engine.", job)

    def start(self, stage: str, detail: str, work: Callable[[], tuple[str, object]]) -> None:
        self.busy = True
        self.activity.set(stage)
        self.detail.set(detail)
        self.stage.configure(fg=BLUE)
        self.percent.set(0)
        self.refresh_controls()

        def worker() -> None:
            try:
                self.events.put(work())
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
                subprocess.SubprocessError,
            ) as error:
                self.events.put(("error", str(error)))

        threading.Thread(target=worker).start()

    def package_scene(self) -> None:
        result = self.output
        if result is None or self.busy:
            return
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="Save scene package",
            defaultextension=".zip",
            filetypes=[("Scene package", "*.zip")],
        )
        if path:
            self.log = None
            self.start(
                "Packaging scene",
                "Verifying Gaussian and sparse output checksums.",
                lambda: ("package", export_package(result, Path(path))),
            )

    def poll(self) -> None:
        while True:
            try:
                kind, value = self.events.get_nowait()
            except Empty:
                break
            if kind == "log":
                self.log = value
            else:
                self.finish(kind, value)
        if self.busy and self.log is not None:
            try:
                progress = progress_tail(self.log)
            except OSError:
                progress = None
            if progress:
                self.percent.set(progress[0])
                self.activity.set(progress[1])
                self.detail.set(f"{progress[0]:.1f}% · Native log available while the engine runs.")
        self.refresh_controls()
        self.root.after(250, self.poll)

    def finish(self, kind: str, value: object) -> None:
        self.busy = False
        if kind == "project":
            self.project, source, metadata, self.erp_available = value
            self.imported_source = source
            self.source.set(source)
            self.destination.set(str(self.project))
            self.active.set(f"Active project  ·  {self.project.name}")
            self.metadata.set(metadata)
            self.projection.set(next(iter(PROJECTIONS)))
            self.projection_hint.set(
                "Choose 360° only for a confirmed stitched panorama."
                if self.erp_available
                else "Perspective is selected for this video."
            )
            self.output = self.log = None
            self.has_preview = False
            self.result_text.set("Artifacts appear after a successful run.")
            self.activity.set("Source verified")
            self.detail.set("Choose Run reconstruction when ready.")
        elif kind == "result":
            self.output, report, exports = value
            self.has_preview = report.get("preview") == "preview.html"
            self.percent.set(100)
            self.stage.configure(fg=GREEN)
            self.activity.set("Export complete")
            registered = (
                f"{report['registeredViews']:,} of {report['candidateViews']:,} views registered."
            )
            warning = (
                " Limited coverage. Inspect the scene." if report["coverageNeedsReview"] else ""
            )
            self.detail.set(registered + warning)
            splats = exports["scene"]["vertices"]
            points = exports["points"]["vertices"]
            self.result_text.set(f"{splats:,} Gaussian splats\n{points:,} sparse XYZ/RGB points")
        elif kind == "package":
            self.percent.set(100)
            self.stage.configure(fg=GREEN)
            self.activity.set("Scene package saved")
            self.detail.set(str(value))
        else:
            self.stage.configure(fg=RED)
            self.activity.set("Action stopped")
            self.detail.set(str(value).splitlines()[0][:380] if value else "See the native log.")

    def refresh_controls(self) -> None:
        for widget in self.inputs:
            widget.state(["disabled"] if self.busy else ["!disabled"])
        can_import = not self.busy and (not self.installed or self.engine_probe is not None)
        self.import_button.state(["!disabled"] if can_import else ["disabled"])
        active = self.is_active_source()
        if self.busy or not active or not self.erp_available:
            self.projection_box.state(["disabled"])
        available = self.engine_root is not None and active and not self.busy
        self.run_button.state(["!disabled"] if available else ["disabled"])
        if self.project:
            self.active.set(
                f"Active project  ·  {self.project.name}"
                if active
                else "Import the selected video or reopen the active project."
            )
        self.log_button.state(["disabled"] if self.log is None else ["!disabled"])
        self.files_button.state(["disabled"] if self.output is None else ["!disabled"])
        self.project_button.state(["disabled"] if self.project is None else ["!disabled"])
        self.package_button.state(
            ["disabled"] if self.output is None or self.busy else ["!disabled"]
        )
        self.preview_button.state(["!disabled"] if self.has_preview else ["disabled"])

    def is_active_source(self) -> bool:
        return (
            self.project is not None
            and self.source.get() == self.imported_source
            and self.destination.get() == str(self.project)
        )

    def open_local(self, path: Path) -> None:
        try:
            os.startfile(local_path(path))  # noqa: S606 - explicit user action on local output
        except (OSError, ValueError) as error:
            messagebox.showerror("Cannot open file", str(error), parent=self.root)

    def show_output(self) -> None:
        if self.output:
            self.open_local(self.output)

    def show_project(self) -> None:
        if self.project:
            self.open_local(self.project)

    def show_preview(self) -> None:
        if self.output:
            self.open_local(self.output / "preview.html")

    def show_log(self) -> None:
        if self.log:
            self.open_local(self.log.parent)

    def close(self) -> None:
        if self.busy:
            messagebox.showinfo(
                "Local run active", "Wait for the current operation to finish.", parent=self.root
            )
        else:
            self.root.destroy()


def engine_root_for_launch(script: Path, development_root: str, *, installed: bool) -> str:
    if installed:
        return str(script.resolve().parents[2] / "backend")
    return development_root


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", default=os.getenv("SPLATVR_UPSTREAM", ""))
    parser.add_argument("--installed", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    root = tk.Tk()
    upstream = engine_root_for_launch(Path(__file__), args.upstream, installed=args.installed)
    CaseWorkspace(root, upstream, installed=args.installed)
    root.mainloop()


if __name__ == "__main__":
    main()
