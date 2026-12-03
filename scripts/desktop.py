"""Offline Windows case workspace for the existing SplatVR pipeline."""

import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from queue import Empty, SimpleQueue
from tkinter import filedialog, messagebox, ttk
from typing import Any, cast

from reconstruct import ContinueCheck, RunInterrupted, continue_check, engine_tools, reconstruct

from splatvr_studio import dnd, lingbot, lingbot_v2
from splatvr_studio.checkpoints import RESUMABLE, attempts, set_aside_work
from splatvr_studio.frame_budget import ClipSpec, allocate_frame_budget, parse_frame_rate
from splatvr_studio.godot_viewer import launch as launch_godot
from splatvr_studio.godot_viewer import prepare_from_package
from splatvr_studio.local_files import local_path
from splatvr_studio.masking import (
    DESKTOP_MASK_CHOICES,
    DESKTOP_VALUES,
    MaskMode,
    parse_mask_settings,
    preview_overlay,
)
from splatvr_studio.method_card import describe as describe_methods
from splatvr_studio.native_process import NativeHung, NativeStopped, RunControl, run_supervised
from splatvr_studio.pose_diagnostics import explain as explain_registration
from splatvr_studio.pose_diagnostics import outcome_grade
from splatvr_studio.progress import (
    EtaTracker,
    duration,
    history_key,
    latest,
    load_history,
    tail,
    timing_history_path,
)
from splatvr_studio.reconstruction import (
    clips_support_erp,
    project_sources,
    sources_support_erp,
    supports_erp,
)
from splatvr_studio.resources import ResourceMonitor, Snapshot
from splatvr_studio.room_scale import parse_capture_height_cm
from splatvr_studio.run_queue import ordered_methods, run_queue
from splatvr_studio.scene_package import export_package
from splatvr_studio.sources import import_collection, revise_sources, scan_folder, source_inventory
from splatvr_studio.steamvr_dropin import write_dropin_from_result
from splatvr_studio.vive_package import export_vive_package, stage_vive_scene
from splatvr_studio.workspace import RunSummary, last_run, recent, remember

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
PRESETS = {
    "Quick": "fast",
    "Balanced": "balanced",
    "Quality": "high",
    "Ultra detail": "ultra",
}
# Reconstruction backends; a non-empty reason means the backend can't be chosen yet (ADR 0003).
# LingBot-Map is optional: available once installed (ADR 0008), otherwise it offers the install.
LINGBOT = "LingBot-Map (experimental) \u00b7 learned poses + Brush"
LINGBOT_NOTE = (
    "LingBot-Map (experimental, ADR 0008): learned camera poses and a predicted point cloud,"
    " then Brush splats. Perspective videos and/or photos (proportional frame budget up to 400"
    " frames). Its poses have no SfM evidence, so inspect the scene; OOOSplat stays the reference"
    " pipeline."
)
LINGBOT_INSTALL = (
    "LingBot-Map is not installed yet. Download it now? This is a one-time download of about"
    " 9 GB (PyTorch CUDA plus the 4.6 GB Apache-2.0 checkpoint, pinned by SHA-256) into your"
    " local app data. Afterwards it runs fully offline. Nothing is sent anywhere."
)
LINGBOT_V2 = "LingBot-Map v2 (experimental) \u00b7 learned poses + Brush"
LINGBOT_V2_NOTE = (
    "LingBot-Map v2 (experimental): a separate learned-pose model, then the same Brush publish"
    f" path. {lingbot_v2.LICENSE_NOTICE}"
)
LINGBOT_V2_INSTALL = (
    "LingBot-Map v2 is not installed yet. Download it now? "
    f"{lingbot_v2.LICENSE_NOTICE} Nothing is sent except this one-time download."
)
BACKENDS = {
    "OOOSplat \u00b7 COLMAP + Brush": "",
    LINGBOT: "",
    "Hybrid LingBot poses + Brush \u00b7 unavailable": (
        "Hybrid needs LingBot-Map first, plus validated pose alignment against COLMAP"
        " (ADR 0003). Until then OOOSplat makes both the point cloud and the splats."
    ),
    LINGBOT_V2: "",
}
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


def _stop_frame_extract(control: RunControl) -> None:
    if control.stop.is_set():
        raise lingbot.LingBotInterrupted("stopped", "Stopped")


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
    def __init__(
        self,
        root: tk.Tk,
        upstream: str,
        *,
        installed: bool = False,
        build: str = "development",
        monitor: ResourceMonitor | None = None,
    ) -> None:
        self.root = root
        self.monitor = monitor if monitor is not None else ResourceMonitor()
        self.monitor_done = threading.Event()
        self.resources = tk.StringVar(value="Measuring resource usage\u2026")
        self.installed = installed
        self.build = build
        root.title(f"SplatVR Studio {build}")
        root.geometry("1180x830")
        root.minsize(958, 760)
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
        self.pending_clips: tuple[str, ...] = ()
        self.selection_text = ""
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
        self.recursive = tk.BooleanVar(value=True)
        self.auto_budget = tk.BooleanVar(value=True)
        self.budget_hint = tk.StringVar(value="")
        self.mask_mode = tk.StringVar(value="Off")
        self.nadir_angle = tk.StringVar(value="22")
        self.mask_model = tk.StringVar(value="fast")
        self.mask_dilation = tk.StringVar(value="16")
        self.loaded_clip_specs: tuple[ClipSpec, ...] = ()
        self.loaded_photo_count = 0
        self.loaded_source_count = 0
        self.projection_hint = tk.StringVar()
        self.preset = tk.StringVar(value="Ultra detail")
        self.fps = tk.StringVar(value="3")
        self.preview = tk.BooleanVar(value=True)
        self.want_cloud = tk.BooleanVar(value=True)
        self.want_splats = tk.BooleanVar(value=True)
        self.backend = tk.StringVar(value=next(iter(BACKENDS)))
        self.backend_note = tk.StringVar(value="")
        self.method_card = tk.StringVar(value="")
        self.also_v1 = tk.BooleanVar(value=False)
        self.also_v2 = tk.BooleanVar(value=False)
        self.capture_height = tk.StringVar(value="165")
        self.result_lines: list[str] = []
        self.metadata = tk.StringVar(
            value="Select video clips or photos from the same static scene."
        )
        self.activity = tk.StringVar(value="Ready")
        self.active = tk.StringVar(value="No project loaded")
        self.detail = tk.StringVar(
            value="Choose videos or photos, or open an existing SplatVR project."
        )
        self.result_text = tk.StringVar(value="Artifacts appear after a successful run.")
        self.timing = tk.StringVar(value="")
        self.tracker: EtaTracker | None = None
        self.history_key = ""
        self.percent = tk.DoubleVar(value=0)
        self.project: Path | None = None
        self.imported_source: str | None = None
        self.log: Path | None = None
        self.output: Path | None = None
        self.has_preview = False
        self.has_pair = False
        self.has_gaussian = False
        self.clip_alignment: list[dict[str, object]] = []
        self.busy = False
        self.control: RunControl | None = None
        self.resumable = False
        self.closing = False
        self.events: SimpleQueue[tuple[str, object]] = SimpleQueue()
        self.inputs: list[ttk.Widget] = []
        self.project_title = tk.StringVar(value="No project loaded")
        self.project_state = tk.StringVar(
            value="Open an existing project, or start a new one from videos and photos."
        )
        self.start_banner = tk.StringVar()
        self.drop_hint = tk.StringVar()
        self.drop_enabled = False
        self.recent_empty = tk.StringVar()
        self.recent_rows: list[tuple[Path, RunSummary | None]] = []
        self.last_unfinished: Path | None = None
        self.summary: RunSummary | None = None
        self.continue_result: ContinueCheck | None = None
        self.continue_problems: tuple[str, ...] = ()
        self.continue_token: object | None = None
        self.auto_continue = False
        self.view = "start"
        self.layout()
        self.source.trace_add("write", lambda *_: self.refresh_controls())
        self.destination.trace_add("write", lambda *_: self.refresh_controls())
        self.preset.trace_add("write", lambda *_: self.update_budget_hint())
        self.preset.trace_add("write", lambda *_: self.refresh_method_card())
        self.projection.trace_add("write", lambda *_: self.refresh_method_card())
        self.also_v1.trace_add("write", lambda *_: self.refresh_method_card())
        self.also_v2.trace_add("write", lambda *_: self.refresh_method_card())
        self.backend.trace_add("write", lambda *_: self.refresh_method_card())
        self.refresh_method_card()
        self.auto_budget.trace_add("write", lambda *_: self.update_budget_hint())
        self.refresh_controls()
        self.show_start()
        self.root.after(250, self.poll)
        root.bind(
            "<Destroy>", lambda event: self.monitor_done.set() if event.widget is root else None
        )
        self.monitor_state: dict[str, object] = {"folder": Path.home(), "busy": False}
        threading.Thread(
            target=watch_resources,
            args=(self.monitor, self.events, self.monitor_done, self.monitor_state),
            daemon=True,
        ).start()
        # UX-03: drag-and-drop through the bundled tkdnd (ADR 0006); Browse stays available.
        self.drop_enabled = dnd.enable(root)
        if self.drop_enabled:
            dnd.register(root, self.on_drop)
            self.drop_hint.set(
                "Tip: drop videos, photos or folders of videos/photos onto this window."
            )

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
        badges = tk.Frame(header, bg=NAVY)
        badges.pack(side="right", padx=26)
        tk.Label(
            badges,
            text=f"LOCAL PROCESSING  \u00b7  {self.build.upper()}",
            bg=NAVY,
            fg="#a9cce9",
            font=(FONT, 10, "bold"),
        ).pack(anchor="e")
        self.resource_label = tk.Label(
            badges, textvariable=self.resources, bg=NAVY, fg="#a9cce9", font=(FONT, 9)
        )
        self.resource_label.pack(anchor="e")
        tk.Frame(self.root, bg="#2b76aa", height=3).pack(fill="x")
        page = tk.Frame(self.root, bg=SURFACE)
        page.pack(fill="both", expand=True, padx=24, pady=14)
        self.start_view = tk.Frame(page, bg=SURFACE)
        self.layout_start(self.start_view)
        self.work_view = tk.Frame(page, bg=SURFACE)
        bar = tk.Frame(self.work_view, bg=SURFACE)
        bar.pack(fill="x")
        titles = tk.Frame(bar, bg=SURFACE)
        titles.pack(side="left", fill="x", expand=True)
        tk.Label(
            titles, textvariable=self.project_title, bg=SURFACE, fg=INK, font=(FONT, 20, "bold")
        ).pack(anchor="w")
        tk.Label(
            titles,
            textvariable=self.project_state,
            bg=SURFACE,
            fg=MUTED,
            font=(FONT, 10),
            justify="left",
            wraplength=820,
        ).pack(anchor="w")
        self.switch_button = ttk.Button(bar, text="Projects\u2026", command=self.show_start)
        self.switch_button.pack(side="right", anchor="n")
        self.sources_button = ttk.Button(bar, text="Sources\u2026", command=self.show_sources)
        self.sources_button.pack(side="right", anchor="n", padx=(0, 7))
        self.sources_window: tk.Toplevel | None = None
        body = tk.Frame(self.work_view, bg=SURFACE)
        body.pack(fill="both", expand=True, pady=(11, 0))
        body.columnconfigure(0, weight=3, uniform="workspace")
        body.columnconfigure(1, weight=2, uniform="workspace")
        left = tk.Frame(body, bg=SURFACE)
        right = tk.Frame(body, bg=SURFACE)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        right.grid(row=0, column=1, sticky="nsew")
        source = section(left, "Source material")
        source.pack(fill="x", pady=(0, 12))
        form = tk.Frame(source, bg=PAPER)
        form.pack(fill="x", padx=20, pady=(0, 14))
        self.field(form, "Videos (MP4/MOV) or photos (JPEG/PNG)", self.source, self.choose_source)
        folder_row = tk.Frame(form, bg=PAPER)
        folder_row.pack(fill="x", pady=(0, 8))
        folder_button = ttk.Button(
            folder_row, text="Add folder (videos & photos)…", command=self.choose_folder
        )
        folder_button.pack(side="left")
        recursive = ttk.Checkbutton(folder_row, text="Include sub-folders", variable=self.recursive)
        recursive.pack(side="left", padx=(10, 0))
        self.inputs.extend((folder_button, recursive))
        self.field(form, "Project folder", self.destination, self.choose_destination)
        self.import_button = ttk.Button(form, text="Import sources", command=self.import_source)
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
        ).pack(anchor="w", pady=(0, 4))
        budget_row = tk.Frame(fields, bg=PAPER)
        budget_row.pack(fill="x", pady=(0, 6))
        self.auto_budget_check = ttk.Checkbutton(
            budget_row,
            text="Auto cross-clip frame budget",
            variable=self.auto_budget,
        )
        self.auto_budget_check.pack(side="left")
        self.inputs.append(self.auto_budget_check)
        tk.Label(
            budget_row,
            textvariable=self.budget_hint,
            bg=PAPER,
            fg=BLUE,
            font=(FONT, 9),
            justify="left",
            wraplength=340,
        ).pack(side="left", padx=(10, 0))
        mask_row = tk.Frame(fields, bg=PAPER)
        mask_row.pack(fill="x", pady=(0, 6))
        tk.Label(mask_row, text="Auto-mask people", bg=PAPER, fg=INK, font=(FONT, 10, "bold")).pack(
            side="left"
        )
        self.mask_box = ttk.Combobox(
            mask_row,
            textvariable=self.mask_mode,
            values=DESKTOP_MASK_CHOICES,
            state="readonly",
            width=28,
        )
        self.mask_box.pack(side="left", padx=(8, 0))
        self.mask_box.bind("<<ComboboxSelected>>", lambda _: self.refresh_mask_controls())
        self.nadir_spin = ttk.Spinbox(
            mask_row, from_=10, to=45, textvariable=self.nadir_angle, width=5, justify="center"
        )
        self.nadir_spin.pack(side="left", padx=(12, 0))
        tk.Label(mask_row, text="nadir °", bg=PAPER, fg=MUTED, font=(FONT, 9)).pack(side="left", padx=(4, 0))
        self.mask_preview = ttk.Button(
            mask_row, text="Preview sample mask", command=self.preview_mask_sample
        )
        self.mask_preview.pack(side="right")
        self.inputs.extend((self.mask_box, self.nadir_spin, self.mask_preview))
        export_choices = tk.Frame(fields, bg=PAPER)
        export_choices.pack(fill="x", pady=(0, 8))
        for label, value in (
            ("RGB point cloud", self.want_cloud),
            ("Gaussian splats", self.want_splats),
        ):
            option = ttk.Checkbutton(
                export_choices, text=label, variable=value, command=self.refresh_controls
            )
            option.pack(side="left", padx=(0, 12))
            self.inputs.append(option)
        self.backend_box = ttk.Combobox(
            export_choices,
            textvariable=self.backend,
            values=tuple(BACKENDS),
            state="readonly",
            width=34,
        )
        self.backend_box.pack(side="right")
        self.backend_box.bind("<<ComboboxSelected>>", lambda _: self.choose_backend())
        self.inputs.append(self.backend_box)
        tk.Label(export_choices, text="Backend", bg=PAPER, fg=INK, font=(FONT, 10, "bold")).pack(
            side="right", padx=(0, 6)
        )
        tk.Label(
            fields,
            textvariable=self.backend_note,
            bg=PAPER,
            fg=MUTED,
            font=(FONT, 9),
            justify="left",
            wraplength=560,
        ).pack(anchor="w", pady=(0, 6))
        also = tk.Frame(fields, bg=PAPER)
        also.pack(fill="x", pady=(0, 6))
        for label, variable in (
            ("Also run LingBot-Map", self.also_v1),
            ("Also run LingBot-Map v2", self.also_v2),
        ):
            option = ttk.Checkbutton(also, text=label, variable=variable)
            option.pack(side="left", padx=(0, 12))
            self.inputs.append(option)
        tk.Label(also, text="Camera height (cm)", bg=PAPER, fg=INK, font=(FONT, 10, "bold")).pack(
            side="left"
        )
        self.height_spin = ttk.Spinbox(
            also,
            from_=150,
            to=180,
            increment=1,
            textvariable=self.capture_height,
            width=6,
            justify="center",
        )
        self.height_spin.pack(side="left", padx=(8, 0))
        self.inputs.append(self.height_spin)
        tk.Label(
            fields,
            textvariable=self.method_card,
            bg=PAPER,
            fg=INK,
            font=(FONT, 9),
            justify="left",
            wraplength=560,
        ).pack(anchor="w", pady=(0, 6))
        self.preview_check = ttk.Checkbutton(
            fields, text="Include offline preview", variable=self.preview
        )
        self.preview_check.pack(side="left")
        self.run_button = ttk.Button(
            fields, text="Run reconstruction", style="Primary.TButton", command=self.run
        )
        self.run_button.pack(side="right")
        self.resume_button = ttk.Button(fields, text="Continue run", command=self.resume)
        self.resume_button.pack(side="right", padx=(0, 7))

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
        self.wrapped(activity, self.timing)
        controls = tk.Frame(activity, bg=PAPER)
        controls.pack(anchor="w", padx=20, pady=(0, 8))
        self.pause_button = ttk.Button(controls, text="Pause", command=self.pause)
        self.pause_button.pack(side="left", padx=(0, 7))
        self.stop_button = ttk.Button(controls, text="Stop", command=self.stop)
        self.stop_button.pack(side="left", padx=(0, 7))
        self.history_button = ttk.Button(controls, text="Run history…", command=self.show_history)
        self.history_button.pack(side="left")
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
        self.vive_button = ttk.Button(more, text="Package for Vive…", command=self.package_vive)
        self.vive_button.pack(side="left", padx=(7, 0))
        self.godot_button = ttk.Button(more, text="Open Godot viewer", command=self.open_godot)
        self.godot_button.pack(side="left", padx=(7, 0))
        self.dropin_button = ttk.Button(
            more, text="Save Vive folder…", command=self.save_vive_folder
        )
        self.dropin_button.pack(side="left", padx=(7, 0))
        self.alignment_button = ttk.Button(
            results, text="Clip alignment…", command=self.show_alignment
        )
        self.alignment_button.pack(anchor="w", padx=20, pady=(0, 12))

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

    def layout_start(self, view: tk.Frame) -> None:
        tk.Label(view, text="Start", bg=SURFACE, fg=INK, font=(FONT, 22, "bold")).pack(anchor="w")
        tk.Label(
            view,
            text="Open a project you already made, or create a new one from videos and photos.",
            bg=SURFACE,
            fg=MUTED,
            font=(FONT, 10),
        ).pack(anchor="w", pady=(2, 12))
        self.continue_card = section(view, "Continue where you left off")
        tk.Label(
            self.continue_card,
            textvariable=self.start_banner,
            bg=PAPER,
            fg=INK,
            font=(FONT, 11),
            justify="left",
            wraplength=980,
        ).pack(anchor="w", padx=20)
        row = tk.Frame(self.continue_card, bg=PAPER)
        row.pack(anchor="w", padx=20, pady=(8, 14))
        self.start_continue_button = ttk.Button(
            row, text="Continue run", style="Primary.TButton", command=self.continue_recent
        )
        self.start_continue_button.pack(side="left", padx=(0, 7))
        self.start_open_last_button = ttk.Button(
            row,
            text="Open project",
            command=self.open_last_unfinished,
        )
        self.start_open_last_button.pack(side="left")
        self.projects_card = section(view, "Projects")
        self.projects_card.pack(fill="both", expand=True)
        choices = tk.Frame(self.projects_card, bg=PAPER)
        choices.pack(anchor="w", padx=20, pady=(0, 12))
        self.open_button = ttk.Button(
            choices,
            text="Open existing project\u2026",
            style="Primary.TButton",
            command=self.choose_project,
        )
        self.open_button.pack(side="left", padx=(0, 7))
        self.new_button = ttk.Button(
            choices, text="New project from sources\u2026", command=self.new_project
        )
        self.new_button.pack(side="left")
        tk.Label(
            self.projects_card, textvariable=self.drop_hint, bg=PAPER, fg=MUTED, font=(FONT, 9)
        ).pack(anchor="w", padx=20)
        tk.Label(
            self.projects_card,
            text="Recent projects",
            bg=PAPER,
            fg=INK,
            font=(FONT, 10, "bold"),
        ).pack(anchor="w", padx=20)
        tk.Label(
            self.projects_card, textvariable=self.recent_empty, bg=PAPER, fg=MUTED, font=(FONT, 10)
        ).pack(anchor="w", padx=20)
        columns = ("project", "run", "folder")
        self.recent_table = ttk.Treeview(
            self.projects_card, columns=columns, show="headings", height=8, selectmode="browse"
        )
        for column, title, width in zip(
            columns, ("Project", "Last run", "Folder"), (200, 360, 420), strict=True
        ):
            self.recent_table.heading(column, text=title)
            self.recent_table.column(column, width=width)
        self.recent_table.pack(fill="both", expand=True, padx=20, pady=(4, 8))
        self.recent_table.bind("<Double-1>", lambda _event: self.open_selected())
        self.recent_table.bind("<Return>", lambda _event: self.open_selected())
        self.open_selected_button = ttk.Button(
            self.projects_card, text="Open selected", command=self.open_selected
        )
        self.open_selected_button.pack(anchor="e", padx=20, pady=(0, 12))

    def show_start(self) -> None:
        if self.busy:
            return
        self.refresh_start()
        self.work_view.pack_forget()
        self.start_view.pack(fill="both", expand=True)
        self.view = "start"

    def show_work(self) -> None:
        self.start_view.pack_forget()
        self.work_view.pack(fill="both", expand=True)
        self.view = "work"

    def refresh_start(self) -> None:
        self.recent_table.delete(*self.recent_table.get_children())
        self.recent_rows = []
        for project in recent():
            summary = last_run(project)
            self.recent_table.insert(
                "",
                "end",
                iid=str(len(self.recent_rows)),
                values=(
                    project.name,
                    summary.describe() if summary else "No runs yet",
                    str(project),
                ),
            )
            self.recent_rows.append((project, summary))
        self.recent_empty.set("" if self.recent_rows else "No recent projects yet.")
        first = self.recent_rows[0] if self.recent_rows else None
        self.last_unfinished = first[0] if first and first[1] and first[1].unfinished else None
        if first is not None and self.last_unfinished is not None and first[1] is not None:
            summary = first[1]
            self.start_banner.set(
                f"{first[0].name}: {summary.describe()}\n"
                f"Original settings: {summary.settings_text()}\n"
                "Continue run picks up from the last valid checkpoint."
            )
            self.continue_card.pack(fill="x", pady=(0, 12), before=self.projects_card)
        else:
            self.start_banner.set("")
            self.continue_card.pack_forget()

    def open_selected(self) -> None:
        selected = self.recent_table.selection()
        if selected:
            self.open_project(self.recent_rows[int(selected[0])][0])

    def open_last_unfinished(self) -> None:
        if self.last_unfinished is not None:
            self.open_project(self.last_unfinished)

    def continue_recent(self) -> None:
        if self.last_unfinished is not None:
            self.open_project(self.last_unfinished, auto_continue=True)

    def open_project(self, project: Path, *, auto_continue: bool = False) -> None:
        if self.busy:
            return
        self.auto_continue = auto_continue
        self.show_work()
        self.start(
            "Opening project",
            "Verifying the imported source checksum.",
            lambda: ("project", self.read_project(project)),
        )

    def new_project(self) -> None:
        if self.busy:
            return
        self.project = None
        self.imported_source = None
        self.pending_clips = ()
        self.source.set("")
        self.destination.set("")
        self.output = self.log = None
        self.has_preview = self.has_pair = self.has_gaussian = False
        self.clip_alignment = []
        self.summary = None
        self.resumable = False
        self.continue_result = None
        self.continue_problems = ()
        self.metadata.set("Select video clips or photos from the same static scene.")
        self.loaded_clip_specs = ()
        self.loaded_photo_count = 0
        self.loaded_source_count = 0
        self.budget_hint.set("")
        self.stage.configure(fg=BLUE)
        self.activity.set("Ready")
        self.percent.set(0)
        self.detail.set("Choose sources and a new project folder, then Import sources.")
        self.result_text.set("Artifacts appear after a successful run.")
        self.update_project_bar()
        self.show_work()

    def update_project_bar(self) -> None:
        if self.project is None:
            self.project_title.set("New project")
            self.project_state.set("Choose videos or photos and a new project folder.")
            return
        self.project_title.set(f"Project: {self.project.name}")
        run = f"Last run: {self.summary.describe()}" if self.summary else "No runs yet"
        self.project_state.set(f"{self.project}\n{run}")

    def check_continue(self) -> None:
        """Validate the unfinished run off the UI thread (hashes sources and engine)."""
        project, upstream = self.project, self.engine_root
        self.continue_result = None
        self.continue_problems = ()
        self.continue_token = token = object()
        if project is None or not self.resumable:
            self.show_continue()
            return
        if upstream is None:
            self.continue_problems = ("The reconstruction engine is unavailable.",)
            self.show_continue()
            return

        events = self.events  # Not self: see start().

        def work() -> None:
            result: ContinueCheck | None = None
            problems: tuple[str, ...] = ()
            try:
                result = continue_check(project, upstream)
            except (OSError, ValueError, KeyError) as error:
                problems = (str(error),)
            events.put(("continue", (token, result, problems)))

        threading.Thread(target=work, daemon=True).start()
        self.show_continue()

    def on_continue(self, value: object) -> None:
        token, result, problems = cast(tuple[object, ContinueCheck | None, tuple[str, ...]], value)
        if token is not self.continue_token or self.busy:
            return
        self.continue_result = result
        self.continue_problems = tuple(problems) or (result.problems if result else ())
        if result is None and not problems:
            self.resumable = False
        self.show_continue()
        if self.auto_continue:
            self.auto_continue = False
            if result is not None and result.can_continue:
                self.resume()

    def show_continue(self) -> None:
        summary = self.summary
        if self.busy:
            return
        if not (self.resumable and summary is not None and summary.unfinished):
            self.run_button.configure(text="Run reconstruction", style="Primary.TButton")
            self.resume_button.configure(style="TButton")
            return
        # The way forward that keeps the work done so far is the prominent one.
        blocked = bool(self.continue_problems)
        self.run_button.configure(
            text="Start new run", style="Primary.TButton" if blocked else "TButton"
        )
        self.resume_button.configure(style="TButton" if blocked else "Primary.TButton")
        self.stage.configure(fg=RED if self.continue_problems else BLUE)
        self.activity.set(f"Unfinished run \u00b7 {summary.status_label}")
        if summary.percent is not None:
            self.percent.set(summary.percent)
        where = summary.stage or "unknown stage"
        if summary.percent is not None:
            where += f" ({summary.percent:.0f}%)"
        lines = [f"Last stage: {where}", f"Original settings: {summary.settings_text()}"]
        if summary.detail and summary.status in {"failed", "hung"}:
            lines.append(f"Reason: {summary.detail}")
        if self.continue_problems:
            lines.append("This run can't continue: " + " ".join(self.continue_problems))
            lines.append("Choose Start new run to reconstruct again with the settings shown.")
        elif self.continue_result is None:
            lines.append("Checking the saved checkpoint\u2026")
        else:
            lines.append(
                "Continue run picks up from the last valid checkpoint with the original "
                "settings. Start new run uses the settings shown here instead."
            )
            if self.continue_result.training_step is not None:
                step, total = self.continue_result.training_step
                lines.append(
                    f"Splat training continues from step {step:,} of {total:,} "
                    "instead of starting over."
                )
        self.detail.set("\n".join(lines))

    def choose_source(self) -> None:
        paths = filedialog.askopenfilenames(
            parent=self.root,
            title="Select videos or photos of the same scene",
            filetypes=[
                ("Videos and photos", "*.mp4 *.mov *.jpg *.jpeg *.png"),
                ("Video", "*.mp4 *.mov"),
                ("Photos", "*.jpg *.jpeg *.png"),
            ],
        )
        if paths:
            self.set_pending(tuple(paths))

    def choose_folder(self) -> None:
        path = filedialog.askdirectory(
            parent=self.root, title="Add a folder of videos and/or photos"
        )
        if path:
            keep = self.pending_clips if self.source.get() == self.selection_text else ()
            self.set_pending((*keep, path))

    def set_pending(self, paths: tuple[str, ...]) -> None:
        self.pending_clips = paths
        folders = sum(1 for name in paths if Path(name).is_dir())
        photos = sum(1 for name in paths if Path(name).suffix.lower() in {".jpg", ".jpeg", ".png"})
        videos = len(paths) - folders - photos
        parts = [
            f"{count} {label}{'s' if count != 1 else ''}"
            for count, label in ((videos, "video"), (photos, "photo"), (folders, "folder"))
            if count
        ]
        self.selection_text = paths[0] if len(paths) == 1 else " + ".join(parts) + " selected"
        self.source.set(self.selection_text)
        if folders:
            found_videos = 0
            found_photos = 0
            ignored = 0
            for name in paths:
                candidate = Path(name)
                if candidate.is_dir():
                    with contextlib.suppress(OSError, ValueError):
                        scan = scan_folder(candidate, recursive=self.recursive.get())
                        found_videos += len(scan.videos)
                        found_photos += len(scan.images)
                        ignored += len(scan.ignored)
            summary_parts = []
            if found_videos:
                summary_parts.append(f"{found_videos} video(s)")
            if found_photos:
                summary_parts.append(f"{found_photos} photo(s)")
            if summary_parts:
                note = "Folder scan: " + " + ".join(summary_parts) + " ready to import"
                if ignored:
                    note += f" ({ignored} non-media file(s) ignored)"
                self.metadata.set(note + ".")

    def mask_settings_for_ui(self):
        mode = DESKTOP_VALUES.get(self.mask_mode.get(), MaskMode.OFF.value)
        return parse_mask_settings(
            mode=mode,
            nadir_angle=float(self.nadir_angle.get() or "22"),
            mask_model=self.mask_model.get(),
            dilation=int(self.mask_dilation.get() or "16"),
        )

    def refresh_mask_controls(self) -> None:
        mode = DESKTOP_VALUES.get(self.mask_mode.get(), MaskMode.OFF.value)
        needs_nadir = mode in {"filmer-cone", "filmer", "both"} and PROJECTIONS[self.projection.get()] == "equirectangular"
        state = "normal" if needs_nadir else "disabled"
        self.nadir_spin.configure(state=state)
        self.mask_preview.configure(
            state="normal" if mode != MaskMode.OFF.value else "disabled"
        )

    def preview_mask_sample(self) -> None:
        if self.project is None:
            messagebox.showinfo("Preview sample mask", "Open a project first.", parent=self.root)
            return
        try:
            settings = self.mask_settings_for_ui()
            if not settings.mode.active:
                messagebox.showinfo("Preview sample mask", "Choose an auto-mask mode first.", parent=self.root)
                return
            sources = project_sources(self.project)
            sample = next((path for path, _ in sources if path.is_file()), None)
            if sample is None:
                for path, _ in sources:
                    if path.is_dir():
                        images = sorted(p for p in path.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".png"})
                        sample = images[len(images) // 2] if images else None
                        break
            if sample is None:
                raise ValueError("No still frame or photo is available for a mask preview yet.")
            projection = PROJECTIONS[self.projection.get()]
            temp = Path(os.environ.get("TEMP", ".")) / "splatvr-mask-preview.png"
            preview_overlay(sample, settings, projection, temp)
            messagebox.showinfo(
                "Preview sample mask",
                f"Wrote overlay preview to\n{temp}",
                parent=self.root,
            )
        except (OSError, ValueError, RuntimeError) as error:
            messagebox.showerror("Preview sample mask", str(error), parent=self.root)

    def update_budget_hint(self) -> None:
        if self.loaded_source_count <= 1 or not self.loaded_clip_specs:
            self.budget_hint.set("")
            return
        if not self.auto_budget.get():
            self.budget_hint.set("Using fixed Sample FPS on every clip.")
            return
        quality = PRESETS.get(self.preset.get(), "balanced")
        plan = allocate_frame_budget(
            self.loaded_clip_specs,
            quality=quality,
            existing_photo_frames=self.loaded_photo_count,
        )
        self.budget_hint.set(plan.summary())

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
            self.open_project(Path(path))

    @staticmethod
    def _clip_specs_for_project(project: Path) -> tuple[tuple[ClipSpec, ...], int]:
        project = local_path(project)
        sources = project_sources(project)
        manifest = json.loads(local_path(project / "project.json").read_text("utf-8"))
        captures = manifest.get("captures")
        if not isinstance(captures, list) or len(captures) != len(sources):
            return (), 0
        specs: list[ClipSpec] = []
        photo_count = 0
        for idx, ((source, _), capture) in enumerate(zip(sources, captures, strict=True)):
            if not isinstance(capture, dict):
                continue
            if source.is_dir():
                photo_count += int(capture.get("imageCount") or 0)
            else:
                duration = capture.get("durationSeconds")
                frame_rate = capture.get("frameRate")
                specs.append(
                    ClipSpec(
                        index=idx,
                        name=source.name,
                        duration_s=float(duration) if duration is not None else 10.0,
                        fps=parse_frame_rate(frame_rate),
                        width=int(capture.get("width") or 0),
                        height=int(capture.get("height") or 0),
                        rotation=int(capture.get("rotationDegrees") or 0),
                    )
                )
        return tuple(specs), photo_count

    @staticmethod
    def read_project(project: Path) -> tuple[Path, str, str, bool, int]:
        project = local_path(project)
        sources = project_sources(project)
        manifest = json.loads(local_path(project / "project.json").read_text("utf-8"))
        if manifest.get("schemaVersion") == 3:
            sets = manifest["sources"]
            captures = list(manifest.get("captures", []))
            photos = sum(len(row.get("images", [])) for row in sets if row["type"] == "images")
            videos = sum(1 for row in sets if row["type"] == "video")
            image_sets = len(sets) - videos
            sizes = {
                size
                for row in captures
                for size in row.get("resolutions", [f"{row.get('width')}x{row.get('height')}"])
            }
            erp = sources_support_erp([source for source, _ in sources], captures)
            skipped = len(manifest.get("skippedDuplicates", []))
            parts = []
            if videos:
                parts.append(f"{videos} video(s)")
            if image_sets:
                parts.append(f"{photos} photos in {image_sets} set(s)")
            detail = " · ".join(parts) if parts else f"{len(sets)} source(s)"
            if erp and len(sets) > 1:
                detail += " · all 2:1 panoramas"
            if skipped:
                detail += f" · {skipped} duplicate(s) skipped"
            left_out = len(manifest.get("skippedImages", []))
            if left_out:
                detail += f" · {left_out} photo(s) left out (no other photo at that size)"
            detail += f" · {', '.join(sorted(sizes))}"
            return project, f"{len(sets)} verified source set(s)", detail, erp, len(sets)
        if len(sources) > 1:
            captures = list(manifest.get("captures", []))
            erp = clips_support_erp([source for source, _ in sources], captures)
            return (
                project,
                f"{len(sources)} verified clips",
                "Static scene · Multiple clips" + (" · all 2:1 panoramas" if erp else ""),
                erp,
                len(sources),
            )
        source, _ = sources[0]
        capture = manifest["capture"]
        resolution = f"{capture['width']} x {capture['height']}"
        duration = capture["durationSeconds"]
        runtime = "Unknown duration" if duration is None else f"{duration:.1f} s"
        codec = capture["codec"].upper()
        erp = supports_erp(source, capture["width"], capture["height"], capture["rotationDegrees"])
        return project, str(source), f"{resolution}   •   {codec}   •   {runtime}", erp, 1

    def import_source(self) -> None:
        if self.busy or (self.installed and self.engine_probe is None):
            return
        if not self.source.get().strip() or not self.destination.get().strip():
            messagebox.showerror(
                "Import sources",
                "Choose one or more original videos or photos and a new project folder.",
            )
            return
        source_text, project = self.source.get(), Path(self.destination.get())
        sources = (
            [Path(name) for name in self.pending_clips]
            if self.pending_clips and source_text == self.selection_text
            else [Path(source_text)]
        )

        def job() -> tuple[str, object]:
            probe = str(local_path(Path(self.engine_probe))) if self.engine_probe else None
            import_collection(sources, project, recursive=self.recursive.get(), executable=probe)
            return "project", self.read_project(project)

        self.start("Importing sources", "Copying sources and recording checksums.", job)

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
        cloud, splats = self.want_cloud.get(), self.want_splats.get()
        if not (cloud or splats):
            return
        outputs = "both" if cloud and splats else "cloud" if cloud else "splat"
        preview = splats and self.preview.get()
        try:
            self.capture_cm()
        except ValueError as error:
            messagebox.showerror("Camera height", str(error), parent=self.root)
            return
        learned = self.also_v1.get() or self.also_v2.get()
        learned = learned or self.backend.get() in {LINGBOT, LINGBOT_V2}
        methods = self.available_methods(self.chosen_methods(projection))
        if projection == "equirectangular" and learned:
            self.backend_note.set("360° runs use OOOSplat. LingBot-Map stays perspective only.")
        if not methods:
            if self.backend.get() in {LINGBOT, LINGBOT_V2}:
                self.backend.set(next(iter(BACKENDS)))
            return
        if (
            "ooosplat" in methods
            and self.resumable
            and self.summary is not None
            and self.summary.unfinished
            and not messagebox.askyesno(
                "Start new run",
                f"The unfinished run ({self.summary.describe()}) will no longer be offered "
                "for Continue. Its checkpoints stay on disk; you can move them in Run "
                "history. Start a new run with the settings shown?",
                parent=self.root,
            )
        ):
            return
        if methods == ["lingbot-map"]:
            self.run_lingbot(project, upstream, fps, quality, projection, preview=preview)
            return
        if methods == ["lingbot-map-v2"]:
            self.run_lingbot_v2(project, upstream, fps, quality, projection, preview=preview)
            return
        if methods == ["ooosplat"]:
            self.history_key = history_key(projection, quality)
            auto_budget = self.auto_budget.get()
            self.launch(
                "Preparing reconstruction",
                "Starting the local engine.",
                lambda control: reconstruct(
                    project,
                    upstream,
                    fps,
                    quality,
                    projection=projection,
                    outputs=outputs,
                    preview=preview,
                    on_log=lambda path: self.events.put(("log", path)),
                    control=control,
                    auto_budget=auto_budget,
                    mask_settings=self.mask_settings_for_ui(),
                ),
            )
            return
        self.run_selected(project, upstream, methods, fps, quality, projection, outputs, preview)

    def run_lingbot(
        self,
        project: Path,
        upstream: Path,
        fps: float,
        quality: str,
        projection: str,
        *,
        preview: bool = False,
    ) -> None:
        problem = lingbot.status()
        if problem:
            self.backend.set(next(iter(BACKENDS)))
            self.backend_note.set(problem)
            return
        scripts = Path(__file__).resolve().parent
        package = Path(lingbot.__file__).resolve().parents[1]

        def work(control: RunControl) -> Path:
            sources = project_sources(project)
            lingbot.check_request(sources, projection, fps)
            return lingbot.run(
                project,
                sources,
                engine_tools(upstream),
                fps,
                quality,
                projection=projection,
                preview=preview,
                upstream=upstream if preview else None,
                scripts=scripts,
                package=package,
                on_log=lambda path: self.events.put(("log", path)),
                control=control,
            )

        self.launch(
            "Preparing LingBot-Map",
            "Verifying sources and starting the local LingBot-Map backend (offline).",
            work,
        )

    def refresh_method_card(self) -> None:
        if not hasattr(self, "method_card"):
            return
        quality = PRESETS.get(self.preset.get(), "ultra")
        projection = PROJECTIONS.get(self.projection.get(), "perspective")
        self.method_card.set(describe_methods(self.chosen_methods(projection), quality))

    def capture_cm(self) -> float:
        return parse_capture_height_cm(self.capture_height.get())

    def chosen_methods(self, projection: str) -> list[str]:
        primary = {LINGBOT: "lingbot-map", LINGBOT_V2: "lingbot-map-v2"}.get(
            self.backend.get(), "ooosplat"
        )
        selected = [primary]
        if self.also_v1.get():
            selected.append("lingbot-map")
        if self.also_v2.get():
            selected.append("lingbot-map-v2")
        return ordered_methods(selected, equirectangular=projection == "equirectangular")

    def available_methods(self, methods: list[str]) -> list[str]:
        kept: list[str] = []
        notes: list[str] = []
        for name in methods:
            problem = ""
            if name == "lingbot-map":
                problem = lingbot.status()
            elif name == "lingbot-map-v2":
                problem = lingbot_v2.status()
            if problem:
                notes.append(problem)
            else:
                kept.append(name)
        if notes:
            self.backend_note.set(" ".join(notes))
        return kept

    def run_lingbot_v2(
        self,
        project: Path,
        upstream: Path,
        fps: float,
        quality: str,
        projection: str,
        *,
        preview: bool = False,
    ) -> None:
        problem = lingbot_v2.status()
        if problem:
            self.backend_note.set(problem)
            return

        def work(control: RunControl) -> Path:
            return self._lingbot_call(
                project,
                upstream,
                control,
                "lingbot-map-v2",
                None,
                preview,
                fps,
                quality,
                projection,
            )

        self.launch(
            "Preparing LingBot-Map v2",
            "Verifying sources and starting LingBot-Map v2 offline.",
            work,
        )

    def _lingbot_call(
        self,
        project: Path,
        upstream: Path,
        control: RunControl,
        backend: str,
        frames: Path | None,
        preview: bool,
        fps: float,
        quality: str,
        projection: str,
    ) -> Path:
        sources = project_sources(project)
        common: dict[str, object] = {
            "projection": projection,
            "preview": preview,
            "upstream": upstream if preview else None,
            "scripts": Path(__file__).resolve().parent,
            "package": Path(lingbot.__file__).resolve().parents[1],
            "on_log": lambda path: self.events.put(("log", path)),
            "control": control,
            "prepared_frames": frames,
        }
        if backend == "lingbot-map-v2":
            return lingbot.run(
                project,
                sources,
                engine_tools(upstream),
                fps,
                quality,
                installation=lingbot_v2.installation(),
                backend_name=lingbot_v2.BACKEND,
                coordinate_world=lingbot_v2.COORDINATES,
                job_prefix="lingbot-v2",
                infer_script="lingbot_v2_infer.py",
                status_check=lingbot_v2.status,
                **common,  # type: ignore[arg-type]
            )
        return lingbot.run(
            project,
            sources,
            engine_tools(upstream),
            fps,
            quality,
            **common,  # type: ignore[arg-type]
        )

    def run_selected(
        self,
        project: Path,
        upstream: Path,
        methods: list[str],
        fps: float,
        quality: str,
        projection: str,
        outputs: str,
        preview: bool,
    ) -> None:
        """Run the selected methods one after another and list each result as it validates."""
        self.history_key = history_key(projection, quality)
        self.result_lines = []
        auto_budget = self.auto_budget.get()
        mask_settings = self.mask_settings_for_ui()
        control = RunControl()
        holder: dict[str, Path | None] = {"frames": None}
        prep: threading.Thread | None = None
        if "ooosplat" in methods and any(name.startswith("lingbot") for name in methods):
            frames = project / "cache" / f"lingbot-frames-{time.time_ns()}"

            def prepare() -> None:
                try:

                    def step(command: list[str]) -> None:
                        _stop_frame_extract(control)
                        subprocess.run(command, check=True)

                    lingbot.stage_sources_frames(
                        project_sources(project),
                        frames,
                        fps,
                        engine_tools(upstream)["ffmpeg"],
                        step,
                        ffprobe=engine_tools(upstream).get("ffprobe"),
                        quality=quality,
                    )
                    holder["frames"] = frames
                except (
                    OSError,
                    ValueError,
                    subprocess.SubprocessError,
                    lingbot.LingBotInterrupted,
                ):
                    holder["frames"] = None

            prep = threading.Thread(target=prepare)
            prep.start()

        def publish(report: object) -> None:
            path = report if isinstance(report, Path) else Path(str(report))
            result = json.loads(path.read_text("utf-8"))
            exports = json.loads(path.with_name("exports.json").read_text("utf-8"))
            self.events.put(("published", (path.parent, result, exports)))

        def make_job(name: str):  # type: ignore[no-untyped-def]
            def work(active: RunControl) -> Path:
                if prep is not None and name != "ooosplat":
                    prep.join()
                if name == "ooosplat":
                    return reconstruct(
                        project,
                        upstream,
                        fps,
                        quality,
                        projection=projection,
                        outputs=outputs,
                        preview=preview,
                        on_log=lambda path: self.events.put(("log", path)),
                        control=active,
                        auto_budget=auto_budget,
                        mask_settings=mask_settings,
                    )
                return self._lingbot_call(
                    project,
                    upstream,
                    active,
                    name,
                    holder.get("frames"),
                    preview,
                    fps,
                    quality,
                    projection,
                )

            return work

        jobs = [make_job(name) for name in methods]

        def worker() -> tuple[str, object]:
            try:
                _published, failure = run_queue(jobs, control, publish)
            finally:
                if prep is not None:
                    prep.join()
            if isinstance(failure, (RunInterrupted, lingbot.LingBotInterrupted)):
                return "interrupted", (failure.status, str(failure))
            if failure is not None:
                return "error", str(failure)
            if control.stop.is_set():
                return "interrupted", ("stopped", "Stopped before the next method.")
            return "queue-done", len(methods)

        self.log = None
        self.control = control
        self.start(
            "Preparing reconstruction",
            "Running the selected methods one at a time on one GPU.",
            worker,
        )

    def resume(self) -> None:
        project, upstream = self.project, self.engine_root
        if self.busy or project is None or upstream is None or not self.resumable:
            return
        self.launch(
            "Resuming reconstruction",
            "Validating saved checkpoints before continuing.",
            lambda control: reconstruct(
                project,
                upstream,
                0.0,
                "fast",
                resume=True,
                on_log=lambda path: self.events.put(("log", path)),
                control=control,
            ),
        )

    def launch(self, stage: str, detail: str, run: Callable[[RunControl], Path]) -> None:
        control = RunControl()

        def job() -> tuple[str, object]:
            try:
                report = run(control)
            except (RunInterrupted, lingbot.LingBotInterrupted) as interrupted:
                return "interrupted", (interrupted.status, str(interrupted))
            result = json.loads(report.read_text("utf-8"))
            exports = json.loads(report.with_name("exports.json").read_text("utf-8"))
            return "result", (report.parent, result, exports)

        self.log = None
        self.control = control
        self.start(stage, detail, job)

    def pause(self) -> None:
        if self.control is not None and self.busy:
            self.control.request_pause()
            self.activity.set("Pausing after safe checkpoint")

    def stop(self) -> None:
        if self.control is not None and self.busy:
            self.control.request_stop()
            self.activity.set("Stopping")

    def start(self, stage: str, detail: str, work: Callable[[], tuple[str, object]]) -> None:
        self.busy = True
        self.activity.set(stage)
        self.detail.set(detail)
        self.stage.configure(fg=BLUE)
        self.percent.set(0)
        self.tracker = None
        self.timing.set("")
        self.refresh_controls()

        # The thread must not outlive its references to this window: if a Tk variable is
        # finalised on a worker thread after the window closed, Tcl state breaks for the next
        # window. So the job is dropped before its result is posted.
        events, jobs = self.events, [work]

        def worker() -> None:
            job = jobs.pop()
            try:
                result = job()
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
                subprocess.SubprocessError,
            ) as error:
                result = ("error", str(error))
            del job
            events.put(result)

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

    def package_vive(self) -> None:
        result = self.output
        if result is None or self.busy or not self.has_gaussian:
            return
        try:
            height = self.capture_cm()
        except ValueError as error:
            messagebox.showerror("Camera height", str(error), parent=self.root)
            return
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="Save Vive package",
            defaultextension=".zip",
            filetypes=[("Vive scene", "*.zip")],
        )
        if path:
            self.log = None
            self.start(
                "Packaging for Vive",
                "Baking a metric Gaussian scene for the two-base-station headset.",
                lambda: ("vive-package", export_vive_package(result, Path(path), height)),
            )

    def save_vive_folder(self) -> None:
        result = self.output
        if result is None or self.busy or not self.has_gaussian:
            return
        try:
            height = self.capture_cm()
        except ValueError as error:
            messagebox.showerror("Camera height", str(error), parent=self.root)
            return
        folder = filedialog.askdirectory(
            parent=self.root, title="Choose where to save the Vive folder"
        )
        if not folder:
            return
        destination = Path(folder) / "SplatVR-Room"
        index = 2
        while destination.exists():
            destination = Path(folder) / f"SplatVR-Room-{index}"
            index += 1

        def job() -> tuple[str, object]:
            return "vive-folder", write_dropin_from_result(result, destination, height)

        self.start(
            "Preparing Vive folder",
            "Writing a folder SteamVR can open on the Vive PC.",
            job,
        )

    def open_godot(self) -> None:
        result = self.output
        if result is None or self.busy or not self.has_gaussian:
            return
        try:
            height = self.capture_cm()
        except ValueError as error:
            messagebox.showerror("Camera height", str(error), parent=self.root)
            return

        def job() -> tuple[str, object]:
            scene = result / "vive-scene"
            index = 2
            while scene.exists():
                scene = result / f"vive-scene-{index}"
                index += 1
            stage_vive_scene(result, scene, height)
            project = scene.with_name(scene.name + "-godot")
            prepare_from_package(scene, project)
            process = launch_godot(project)
            return "godot", (str(project), process is not None)

        self.start(
            "Preparing Godot viewer",
            "Baking the metric scene into a local Godot project.",
            job,
        )

    def poll(self) -> None:
        while True:
            try:
                kind, value = self.events.get_nowait()
            except Empty:
                break
            if kind == "log":
                self.log = value
            elif kind == "continue":
                self.on_continue(value)
            elif kind == "resources":
                self.show_resources(cast(Snapshot, value))
            elif kind == "published":
                self.apply_result(value, final=False)
            else:
                self.finish(kind, value)
        if self.busy and self.log is not None:
            self.show_progress(self.log)
        self.monitor_state.update(folder=self.project or Path.home(), busy=self.busy)
        self.refresh_controls()
        self.root.after(250, self.poll)

    def show_progress(self, log: Path) -> None:
        try:
            progress = latest(tail(log))
        except OSError:
            progress = None
        if progress is None:
            return
        if self.tracker is None:
            self.tracker = EtaTracker(history=load_history(timing_history_path(), self.history_key))
        estimate = self.tracker.update(progress, time.monotonic())
        paused = self.control is not None and self.control.pause.is_set()
        if not paused and not (self.control and self.control.stop.is_set()):
            self.percent.set(progress.percent)
            self.activity.set(progress.label)
        stage_line, total_line = estimate.lines()
        finish_at = (
            time.strftime("%H:%M", time.localtime(time.time() + estimate.total_remaining_s))
            if estimate.total_remaining_s is not None
            else "—"
        )
        quiet = estimate.last_activity_s
        self.detail.set(
            f"{stage_line}\n{total_line} · estimated finish {finish_at}\n{progress.message}"
            + (
                f"\nNo new engine message for {duration(quiet)} (still running)"
                if quiet >= 60
                else ""
            )
        )
        done = " · ".join(
            f"{STAGES.get(name, name)} {duration(seconds)}"
            for name, seconds in estimate.completed.items()
        )
        self.timing.set(f"Completed stages: {done}" if done else "")

    def apply_result(self, value: object, *, final: bool) -> None:
        self.output, report, exports = cast(tuple[Path, dict[str, Any], dict[str, Any]], value)
        self.has_preview = report.get("preview") == "preview.html"
        learned = str(report.get("backend", "")).startswith("lingbot-map")
        self.has_gaussian = "scene" in exports
        # Scene packages need the COLMAP-aligned pair; LingBot output has its own frame.
        self.has_pair = "scene" in exports and "points" in exports and not learned
        self.clip_alignment = report.get("clipAlignment", []) if final else self.clip_alignment
        if final:
            self.percent.set(100)
            self.stage.configure(fg=GREEN)
            self.activity.set("Export complete")
        else:
            self.activity.set("Result ready — next method is still running")
        registered = (
            f"{report['registeredViews']:,} of {report['candidateViews']:,} views registered."
        )
        warning = " Limited coverage. Inspect the scene." if report["coverageNeedsReview"] else ""
        unaligned = sum(row["status"] == "unaligned" for row in self.clip_alignment)
        omitted = (
            f" {unaligned} of {len(self.clip_alignment)} clips did not align." if unaligned else ""
        )
        self.detail.set(registered + warning + omitted)
        grade = outcome_grade(
            int(report["registeredViews"]), int(report["candidateViews"]), unaligned
        )
        advice = " ".join(
            explain_registration(
                int(report["registeredViews"]), int(report["candidateViews"]), unaligned
            )
        )
        self.detail.set(f"{self.detail.get()}\nResult: {grade}. {advice}")
        if learned:
            self.detail.set(
                f"{report.get('backend', 'LingBot-Map')} estimated {report['registeredViews']:,}"
                " camera poses. Learned poses have no SfM evidence; inspect the scene."
            )
        lines = [str(report.get("backend", "reconstruction"))]
        if "scene" in exports:
            lines.append(f"{exports['scene']['vertices']:,} Gaussian splats")
        if "points" in exports:
            kind_text = (
                "predicted XYZ/RGB points"
                if learned
                else "sparse XYZ/RGB points"
            )
            lines.append(f"{exports['points']['vertices']:,} {kind_text}")
        entry = "\n".join(lines)
        if final and not self.result_lines:
            self.result_lines = [entry]
        elif not final:
            self.result_lines.append(entry)
        self.result_text.set("\n\n".join(self.result_lines))

    def finish(self, kind: str, value: object) -> None:
        self.busy = False
        self.control = None
        self.refresh_resumable()
        if self.closing:
            self.root.destroy()
            return
        if kind == "lingbot":
            self.backend.set(LINGBOT)
            self.backend_note.set(LINGBOT_NOTE)
            self.activity.set("LingBot-Map installed")
            self.detail.set(f"Installed in {value}. It now runs offline.")
            self.refresh_controls()
            return
        if kind == "lingbot-v2":
            self.backend.set(LINGBOT_V2)
            self.backend_note.set(LINGBOT_V2_NOTE)
            self.activity.set("LingBot-Map v2 installed")
            self.detail.set(f"Installed in {value}. It now runs offline.")
            self.refresh_controls()
            return
        if kind == "sources":
            self.open_sources_window(cast(list[dict[str, object]], value))
            self.activity.set("Sources verified")
            self.detail.set("Add or remove videos and photos in the Sources window.")
            self.refresh_controls()
            return
        if kind == "project":
            self.project, source, metadata, self.erp_available, clip_count = cast(
                tuple[Path, str, str, bool, int], value
            )
            self.loaded_source_count = clip_count
            self.loaded_clip_specs, self.loaded_photo_count = (
                self._clip_specs_for_project(self.project) if clip_count > 1 else ((), 0)
            )
            self.imported_source = source
            self.pending_clips = ()
            self.source.set(source)
            self.destination.set(str(self.project))
            self.active.set(f"Active project  ·  {self.project.name}")
            self.metadata.set(metadata)
            self.update_budget_hint()
            # A 2:1 stitched source defaults to 360°: the engine rejects Perspective for
            # confirmed ERP metadata (Preview18 run e3b4c1627657, INPUT_CHANGED).
            self.projection.set(
                "360° (stitched ERP)" if self.erp_available else next(iter(PROJECTIONS))
            )
            many_clips = clip_count > 1
            if self.erp_available and many_clips:
                hint = "Every clip is a stitched panorama; they share one 360° reconstruction."
            elif self.erp_available:
                hint = "Choose 360° only for a confirmed stitched panorama."
            elif many_clips:
                hint = "Use overlapping views of the same static scene."
            else:
                hint = "Perspective is selected for this video."
            self.projection_hint.set(hint)
            self.output = self.log = None
            self.has_preview = False
            self.has_pair = False
            self.has_gaussian = False
            self.result_lines = []
            self.clip_alignment = []
            self.result_text.set("Artifacts appear after a successful run.")
            self.activity.set("Source verified")
            self.detail.set("Choose Run reconstruction when ready.")
            self.refresh_resumable()
            opened = self.project
            with contextlib.suppress(OSError):  # The recent list is only a convenience.
                if opened is not None:
                    remember(opened)
        elif kind == "result":
            self.apply_result(value, final=True)
        elif kind == "queue-done":
            self.percent.set(100)
            self.stage.configure(fg=GREEN)
            self.activity.set("Exports complete")
            self.detail.set(f"{value} method(s) published.")
        elif kind == "vive-folder":
            self.percent.set(100)
            self.stage.configure(fg=GREEN)
            self.activity.set("Vive folder saved")
            self.detail.set(
                f"{value}. Copy that folder to the Vive PC and run Open-in-SteamVR.bat. "
                "SteamVR connects the headset. This is not a recorded headset pass."
            )
        elif kind == "vive-package":
            self.percent.set(100)
            self.stage.configure(fg=GREEN)
            self.activity.set("Vive package saved")
            self.detail.set(str(value))
        elif kind == "godot":
            folder, started = cast(tuple[str, bool], value)
            self.percent.set(100)
            self.stage.configure(fg=GREEN)
            self.activity.set("Godot viewer ready")
            if started:
                self.detail.set(f"Opened {folder}. A Vive pass is still required.")
            else:
                self.detail.set(
                    f"Godot was not found. Project: {folder}. Set SPLATVR_GODOT to a local binary."
                )
        elif kind == "interrupted":
            status, message = value  # type: ignore[misc]
            self.stage.configure(fg=BLUE if status in {"paused", "stopped"} else RED)
            self.activity.set(
                {"paused": "Paused", "stopped": "Stopped", "hung": "Engine unresponsive"}.get(
                    status, "Action stopped"
                )
            )
            self.detail.set(str(message).splitlines()[0][:380])
        elif kind == "package":
            self.percent.set(100)
            self.stage.configure(fg=GREEN)
            self.activity.set("Scene package saved")
            self.detail.set(str(value))
        else:
            self.stage.configure(fg=RED)
            self.activity.set("Action stopped")
            self.detail.set(str(value).splitlines()[0][:380] if value else "See the native log.")
        self.update_project_bar()
        if kind in {"project", "interrupted"}:
            self.check_continue()
        else:
            self.continue_token = None
            self.continue_problems = ()
            self.run_button.configure(text="Run reconstruction")

    def refresh_controls(self) -> None:
        for widget in self.inputs:
            widget.state(["disabled"] if self.busy else ["!disabled"])
        can_import = not self.busy and (not self.installed or self.engine_probe is not None)
        self.import_button.state(["!disabled"] if can_import else ["disabled"])
        active = self.is_active_source()
        if self.busy or not active or not self.erp_available:
            self.projection_box.state(["disabled"])
        available = (
            self.engine_root is not None
            and active
            and not self.busy
            and (self.want_cloud.get() or self.want_splats.get())
        )
        self.preview_check.state(
            ["!disabled"] if not self.busy and self.want_splats.get() else ["disabled"]
        )
        self.run_button.state(["!disabled"] if available else ["disabled"])
        can_resume = (
            self.engine_root is not None
            and active
            and not self.busy
            and self.resumable
            and not self.continue_problems
        )
        self.resume_button.state(["!disabled"] if can_resume else ["disabled"])
        running = self.busy and self.control is not None
        self.pause_button.state(["!disabled"] if running else ["disabled"])
        self.stop_button.state(["!disabled"] if running else ["disabled"])
        self.history_button.state(["disabled"] if self.project is None else ["!disabled"])
        self.sources_button.state(
            ["disabled"] if self.project is None or self.busy else ["!disabled"]
        )
        self.switch_button.state(["disabled"] if self.busy else ["!disabled"])
        if self.project:
            self.active.set(
                f"Active project  ·  {self.project.name}"
                if active
                else "Import the selected sources or reopen the active project."
            )
        self.log_button.state(["disabled"] if self.log is None else ["!disabled"])
        self.files_button.state(["disabled"] if self.output is None else ["!disabled"])
        self.project_button.state(["disabled"] if self.project is None else ["!disabled"])
        self.package_button.state(["disabled"] if not self.has_pair or self.busy else ["!disabled"])
        can_vive = self.has_gaussian and not self.busy
        self.vive_button.state(["!disabled"] if can_vive else ["disabled"])
        self.godot_button.state(["!disabled"] if can_vive else ["disabled"])
        self.dropin_button.state(["!disabled"] if can_vive else ["disabled"])
        self.preview_button.state(["!disabled"] if self.has_preview else ["disabled"])
        self.alignment_button.state(["!disabled"] if self.clip_alignment else ["disabled"])
        self.refresh_mask_controls()

    def choose_backend(self) -> None:
        if self.backend.get() == LINGBOT:
            problem = lingbot.status()
            if not problem:
                self.backend_note.set(LINGBOT_NOTE)
                return
            self.backend.set(next(iter(BACKENDS)))
            self.backend_note.set(problem)
            if not self.busy and messagebox.askyesno(
                "Install LingBot-Map", LINGBOT_INSTALL, parent=self.root
            ):
                self.install_lingbot()
            return
        if self.backend.get() == LINGBOT_V2:
            problem = lingbot_v2.status()
            if not problem:
                self.backend_note.set(LINGBOT_V2_NOTE)
                return
            self.backend.set(next(iter(BACKENDS)))
            self.backend_note.set(problem)
            if (
                problem != lingbot_v2.FLASHINFER_MISSING
                and not self.busy
                and messagebox.askyesno(
                    "Install LingBot-Map v2", LINGBOT_V2_INSTALL, parent=self.root
                )
            ):
                self.install_lingbot_v2()
            return
        reason = BACKENDS.get(self.backend.get(), "")
        if reason:
            self.backend.set(next(iter(BACKENDS)))
        self.backend_note.set(reason)

    def install_lingbot(self) -> None:
        if self.busy:
            return
        root = lingbot.home()
        script = Path(__file__).resolve().with_name("lingbot_install.py")
        python = Path(sys.executable)
        if python.name.lower() == "pythonw.exe" and python.with_name("python.exe").is_file():
            python = python.with_name("python.exe")

        events, control = self.events, RunControl()

        def job() -> tuple[str, object]:
            root.mkdir(parents=True, exist_ok=True)
            log = root / "install.log"
            log.write_text("", encoding="utf-8")
            events.put(("log", log))
            try:
                report = run_supervised(
                    [str(python), "-B", str(script), "--root", str(root)],
                    cwd=root,
                    env=lingbot.offline_env() | {"HF_HUB_OFFLINE": "0"},
                    log=log,
                    control=control,
                    idle_limit_s=1800,
                )
            except (NativeStopped, NativeHung) as error:
                return "interrupted", ("stopped", f"LingBot-Map install stopped: {error}")
            problem = lingbot.status()
            if report.outcome != "completed" or problem:
                return "error", f"LingBot-Map install failed. See {log}"
            return "lingbot", str(root)

        self.log = None
        self.control = control
        self.start("Installing LingBot-Map", "Downloading once; this can take a while.", job)

    def install_lingbot_v2(self) -> None:
        if self.busy:
            return
        root = lingbot_v2.home()
        script = Path(__file__).resolve().with_name("lingbot_v2_install.py")
        python = Path(sys.executable)
        if python.name.lower() == "pythonw.exe" and python.with_name("python.exe").is_file():
            python = python.with_name("python.exe")
        events, control = self.events, RunControl()

        def job() -> tuple[str, object]:
            root.mkdir(parents=True, exist_ok=True)
            log = root / "install.log"
            log.write_text("", encoding="utf-8")
            events.put(("log", log))
            try:
                report = run_supervised(
                    [
                        str(python),
                        "-B",
                        str(script),
                        "--root",
                        str(root),
                        "--accept-license",
                    ],
                    cwd=root,
                    env=lingbot.offline_env() | {"HF_HUB_OFFLINE": "0"},
                    log=log,
                    control=control,
                    idle_limit_s=1800,
                )
            except (NativeStopped, NativeHung) as error:
                return "interrupted", ("stopped", f"LingBot-Map v2 install stopped: {error}")
            problem = lingbot_v2.status()
            if report.outcome != "completed" or problem == lingbot_v2.NOT_INSTALLED:
                return "error", f"LingBot-Map v2 install failed. See {log}"
            if problem == lingbot_v2.FLASHINFER_MISSING:
                return "error", problem
            if problem:
                return "error", problem
            return "lingbot-v2", str(root)

        self.log = None
        self.control = control
        self.start(
            "Installing LingBot-Map v2",
            "Downloading once for internal educational use; this can take a while.",
            job,
        )

    def show_sources(self) -> None:
        project = self.project
        if self.busy or project is None:
            return
        self.start(
            "Checking sources",
            "Verifying the checksums of every source in this project.",
            lambda: ("sources", source_inventory(project)),
        )

    def open_sources_window(self, rows: list[dict[str, object]]) -> None:
        if self.sources_window is not None and self.sources_window.winfo_exists():
            self.sources_window.destroy()
        window = self.sources_window = tk.Toplevel(self.root)
        if self.drop_enabled:
            dnd.register(window, self.on_sources_drop)
        window.title(f"Sources \u00b7 {self.project.name if self.project else ''}")
        window.geometry("760x420")
        window.configure(bg=PAPER)
        tk.Label(
            window,
            text=(
                "Every source was re-verified. Adding or removing sources re-imports the project's"
                " sources; the previous ones are kept in the previous-sources folder. A run made"
                " with other sources can't be continued afterwards."
            ),
            bg=PAPER,
            fg=MUTED,
            font=(FONT, 10),
            justify="left",
            wraplength=720,
        ).pack(anchor="w", padx=16, pady=(12, 8))
        columns = ("index", "kind", "name", "detail")
        table = self.sources_table = ttk.Treeview(window, columns=columns, show="headings")
        for column, title, width in zip(
            columns, ("#", "Type", "Name", "Details"), (40, 80, 260, 340), strict=True
        ):
            table.heading(column, text=title)
            table.column(column, width=width, anchor="w")
        for row in rows:
            table.insert(
                "",
                "end",
                iid=str(row["index"]),
                values=(row["index"], row["kind"], row["name"], row["detail"]),
            )
        table.pack(fill="both", expand=True, padx=16)
        actions = tk.Frame(window, bg=PAPER)
        actions.pack(fill="x", padx=16, pady=12)
        ttk.Button(actions, text="Add videos or photos\u2026", command=self.add_source_files).pack(
            side="left", padx=(0, 7)
        )
        ttk.Button(
            actions,
            text="Add folder (videos & photos)\u2026",
            command=self.add_source_folder,
        ).pack(
            side="left", padx=(0, 7)
        )
        ttk.Button(actions, text="Remove selected", command=self.remove_selected_sources).pack(
            side="left"
        )
        ttk.Button(actions, text="Close", command=window.destroy).pack(side="right")

    def on_drop(self, paths: list[Path]) -> None:
        """Dropped on the main window: sources for a new project, or added to the open one."""
        if self.busy:
            return
        usable, refused = dnd.split_sources(paths)
        if refused:
            messagebox.showwarning("Drop sources", dnd.refusal_text(refused), parent=self.root)
        if not usable:
            return
        project = self.project
        if project is not None and self.view == "work":
            if messagebox.askyesno(
                "Add sources",
                f"Add {len(usable)} dropped source(s) to the project {project.name}?",
                parent=self.root,
            ):
                self.change_sources(add=tuple(usable))
            return
        if self.view != "work":
            self.new_project()
        self.set_pending(tuple(str(path) for path in usable))

    def on_sources_drop(self, paths: list[Path]) -> None:
        """Dropped on the Sources window: add them to the open project."""
        usable, refused = dnd.split_sources(paths)
        if refused:
            messagebox.showwarning(
                "Add sources", dnd.refusal_text(refused), parent=self.sources_window or self.root
            )
        if usable:
            self.change_sources(add=tuple(usable))

    def add_source_files(self) -> None:
        paths = filedialog.askopenfilenames(
            parent=self.sources_window or self.root,
            title="Add videos or photos of the same scene",
            filetypes=[("Videos and photos", "*.mp4 *.mov *.jpg *.jpeg *.png")],
        )
        if paths:
            self.change_sources(add=tuple(Path(path) for path in paths))

    def add_source_folder(self) -> None:
        path = filedialog.askdirectory(
            parent=self.sources_window or self.root,
            title="Add a folder of videos and/or photos",
        )
        if path:
            self.change_sources(add=(Path(path),))

    def remove_selected_sources(self) -> None:
        selected = {int(item) for item in self.sources_table.selection()}
        if selected:
            self.change_sources(remove=frozenset(selected))

    def change_sources(
        self, *, add: tuple[Path, ...] = (), remove: frozenset[int] = frozenset(), ask: bool = True
    ) -> None:
        project = self.project
        if self.busy or project is None or not (add or remove):
            return
        summary = self.summary
        if (
            ask
            and summary is not None
            and summary.unfinished
            and not messagebox.askyesno(
                "Change sources",
                "This project has an unfinished run. After changing its sources that run can't"
                " be continued; you can start a new run. Change the sources?",
                parent=self.sources_window or self.root,
            )
        ):
            return
        if self.sources_window is not None and self.sources_window.winfo_exists():
            self.sources_window.destroy()
        probe = str(local_path(Path(self.engine_probe))) if self.engine_probe else None
        recursive = self.recursive.get()

        def job() -> tuple[str, object]:
            revise_sources(project, add=add, remove=remove, recursive=recursive, executable=probe)
            return "project", self.read_project(project)

        self.start(
            "Updating sources",
            "Copying and verifying sources. The previous sources are kept in previous-sources.",
            job,
        )

    def show_alignment(self) -> None:
        window = tk.Toplevel(self.root)
        window.title("Clip alignment")
        window.geometry("650x360")
        columns = ("file", "status", "views", "shared")
        table = ttk.Treeview(window, columns=columns, show="headings")
        for column, title, width in zip(
            columns,
            ("Source clip", "Alignment", "Views", "Shared tracks"),
            (240, 115, 90, 100),
            strict=True,
        ):
            table.heading(column, text=title)
            table.column(column, width=width)
        scroll = ttk.Scrollbar(window, command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        table.pack(fill="both", expand=True)
        for index, row in enumerate(self.clip_alignment, 1):
            table.insert(
                "",
                "end",
                values=(
                    f"{index}. {row['clip']}",
                    str(row["status"]).capitalize(),
                    f"{row['registeredViews']} / {row['candidateViews']}",
                    row["crossClipTracks"],
                ),
            )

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

    def refresh_resumable(self) -> None:
        try:
            rows = attempts(self.project) if self.project else []
        except (OSError, ValueError):
            rows = []
        self.resumable = bool(rows) and rows[0].get("status") in RESUMABLE
        self.summary = last_run(self.project) if self.project else None

    def show_history(self) -> None:
        project = self.project
        if project is None:
            return
        window = tk.Toplevel(self.root)
        window.title("Run history")
        window.geometry("820x360")
        columns = ("run", "status", "started", "ended", "settings")
        table = ttk.Treeview(window, columns=columns, show="headings")
        for column, title, width in zip(
            columns,
            ("Run", "Status", "Started (UTC)", "Ended (UTC)", "Settings"),
            (110, 100, 170, 170, 250),
            strict=True,
        ):
            table.heading(column, text=title)
            table.column(column, width=width)
        for row in attempts(project):
            settings = row.get("settings", {})
            table.insert(
                "",
                "end",
                iid=str(row.get("runId")),
                values=(
                    row.get("runId"),
                    str(row.get("status", "")).capitalize(),
                    str(row.get("startedAt", ""))[:19].replace("T", " "),
                    str(row.get("endedAt", ""))[:19].replace("T", " "),
                    f"{settings.get('quality')} · {settings.get('projection')} · "
                    f"{settings.get('samplingFps')} FPS · {settings.get('requestedOutputs')}",
                ),
            )
        table.pack(fill="both", expand=True)

        def clear_cache() -> None:
            selected = table.selection()
            if not selected or self.busy:
                return
            if not messagebox.askyesno(
                "Move cache",
                "Move this run's intermediate cache to the project's 'delete this' folder? "
                "It will no longer be resumable. Nothing is deleted.",
                parent=window,
            ):
                return
            try:
                target = set_aside_work(project, selected[0])
            except (OSError, ValueError) as error:
                messagebox.showerror("Cannot move cache", str(error), parent=window)
                return
            messagebox.showinfo("Cache moved", str(target), parent=window)
            self.refresh_resumable()
            self.update_project_bar()
            self.check_continue()
            window.destroy()

        ttk.Button(window, text="Move selected cache to 'delete this'", command=clear_cache).pack(
            anchor="e", padx=10, pady=8
        )

    def show_resources(self, snapshot: Snapshot) -> None:
        self.resources.set(snapshot.text())
        self.resource_label.configure(fg="#ffb3b8" if snapshot.low_disk else "#a9cce9")

    def close(self) -> None:
        if not self.busy:
            self.root.destroy()
        elif self.control is not None and messagebox.askyesno(
            "Local run active",
            "Stop the reconstruction and close? Completed stages are kept for Resume.",
            parent=self.root,
        ):
            self.closing = True
            self.control.request_stop()
        elif self.control is None:
            messagebox.showinfo(
                "Local run active", "Wait for the current operation to finish.", parent=self.root
            )


def watch_resources(
    monitor: ResourceMonitor,
    events: SimpleQueue[tuple[str, object]],
    done: threading.Event,
    state: dict[str, object],
) -> None:
    """Sample CPU, RAM, GPU and disk off the UI thread (nvidia-smi can take a moment).

    Takes plain values instead of the window so no Tk object is ever released here.
    """
    while not done.is_set():
        try:
            snapshot = monitor.sample(cast(Path, state["folder"]))
        except Exception:  # noqa: BLE001 - the monitor must never take the app down.
            snapshot = Snapshot()
        events.put(("resources", snapshot))
        done.wait(2.0 if state["busy"] else 5.0)


def build_label(script: Path, *, installed: bool) -> str:
    """Visible build id: the installed folder's previewNN, or 'development'."""
    if not installed:
        return "development"
    folder = script.resolve().parents[2].name
    match = re.search(r"preview\d+", folder, re.IGNORECASE)
    return match.group(0).lower() if match else folder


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
    build = build_label(Path(__file__), installed=args.installed)
    CaseWorkspace(root, upstream, installed=args.installed, build=build)
    root.mainloop()


if __name__ == "__main__":
    main()
