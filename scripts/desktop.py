"""Offline SplatVR case workspace for the existing SplatVR pipeline."""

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

from reconstruct import (
    BACKENDS as BACKEND_REGISTRY,
)
from reconstruct import (
    DEFAULT_BACKEND,
    BackendRequest,
    ContinueCheck,
    RunInterrupted,
    continue_check,
    engine_tools,
    run_backend,
    supported_backends,
)

from splatvr_studio import dnd, lingbot, lingbot_v2, masking
from splatvr_studio.build_info import bundle_build
from splatvr_studio.checkpoints import RESUMABLE, attempts, set_aside_work
from splatvr_studio.desktop_layout import ScrollColumn, wrap_to_width
from splatvr_studio.frame_budget import ClipSpec, allocate_frame_budget, parse_frame_rate
from splatvr_studio.godot_viewer import launch as launch_godot
from splatvr_studio.godot_viewer import prepare_from_package
from splatvr_studio.local_files import local_path
from splatvr_studio.masking import (
    DESKTOP_MASK_CHOICES,
    DESKTOP_VALUES,
    MaskMode,
    MaskSettings,
    parse_mask_settings,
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
from splatvr_studio.stage_timing import (
    StageTimings,
    profile_path,
    read_measurements,
    save_measurements,
)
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
FONT = "Helvetica Neue" if sys.platform == "darwin" else "Segoe UI"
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
# Backend choices and execution share the same registry as the CLI.
BACKENDS = {backend.label: key for key, backend in BACKEND_REGISTRY.items()}
LINGBOT_KEY = "lingbot-map"
LINGBOT = BACKEND_REGISTRY[LINGBOT_KEY].label
LINGBOT_INSTALL = (
    "LingBot-Map is not installed yet. Download it now? This is a one-time download of about"
    " 9 GB (PyTorch CUDA plus the 4.6 GB Apache-2.0 checkpoint, pinned by SHA-256) into your"
    " local app data. Afterwards it runs fully offline. Nothing is sent anywhere."
)
LINGBOT_V2_KEY = "lingbot-map-v2"
LINGBOT_V2 = BACKEND_REGISTRY[LINGBOT_V2_KEY].label
LINGBOT_V2_NOTE = BACKEND_REGISTRY[LINGBOT_V2_KEY].note
LINGBOT_V2_INSTALL = (
    "LingBot-Map v2 is not installed yet. Download it now? "
    f"{lingbot_v2.LICENSE_NOTICE} Nothing is sent except this one-time download."
)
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


HELP_SECTIONS = (
    (
        "What SplatVR Studio does",
        "Turn overlapping photos or video of a real place into a local 3D scene. "
        "Gaussian splats render the appearance from new viewpoints. An RGB point cloud "
        "is a separate set of coloured 3D points for inspecting geometry. Neither is "
        "a walkthrough mesh or a survey-grade measurement. Reconstruction and the "
        "generated HTML preview run offline.",
    ),
    (
        "1. Record a scene with overlap",
        "Walk slowly while moving the camera through a static, textured scene. Keep "
        "the same surfaces in several views and avoid blur, moving people, large "
        "reflections and featureless walls. Rotating in place gives too little "
        "viewpoint change to estimate depth. Start with a short clip.",
    ),
    (
        "2. Create and import a project",
        "Choose New project from sources. Browse for MP4/MOV videos or JPEG/PNG "
        "photos, or add a folder. Use a new folder on a local disk with plenty of "
        "free space. Copy sources = Yes stores copies in the project. No uses the "
        "local originals where they are, saving disk space but making the project "
        "dependent on those files. If originals are moved or edited, restore the "
        "original files or re-add the sources before running again. Open existing "
        "project lets you return later.",
    ),
    (
        "3. Choose settings and run",
        "Pick Perspective for regular footage or photos. Use 360° (stitched ERP) "
        "for compatible, stitched monoscopic 2:1 MP4 footage, not raw dual-fisheye. "
        "Use Quick for a first check. Higher quality or sampling can take more "
        "time and memory and does not fix bad footage. Keep OOOSplat for your "
        "first run. Select at least one output, then Run reconstruction.",
    ),
    (
        "Optional: preview a mask",
        "Preview sample mask opens a local image showing which pixels will be ignored. "
        "For stitched 360° footage, choose 360° Filmer (nadir cone) to mask the area "
        "directly below the camera without an AI model. The AI and moving-people choices "
        "need the optional local model runtime; it is not included in the Intel Mac preview.",
    ),
    (
        "4. Review the result",
        "For a browser preview, select Gaussian splats and Include offline "
        "preview before running. Open offline preview opens the standalone HTML: "
        "drag to orbit, scroll to zoom, and press R to reset. Open exports shows "
        "the files. Check registered versus sampled views. If coverage is low, "
        "check Clip alignment and try new footage with steadier motion and overlap.",
    ),
    (
        "If a run stops or takes a while",
        "Run activity shows the current step. Time estimates can change. Pause "
        "waits for a checkpoint when supported; Stop requests a stop and keeps "
        "saved checkpoints. Continue run reuses a compatible checkpoint. If it is "
        "unavailable, start a new run. Run history and Open log folder help diagnose failures.",
    ),
    (
        "Taking the scene elsewhere",
        "The PLY and offline HTML exports can be copied to another computer. "
        "A scene package contains files and metadata for transfer, not a headset "
        "player. Vive exports are for supported Windows viewer setups; actual VR "
        "playback requires a compatible viewer and headset.",
    ),
)


COPY_SOURCES_HINT = (
    "Yes makes a self-contained copy of the input media. No uses the originals in place. "
    "Keep originals unchanged at the same local paths, or restore or re-add them later."
)


class HoverHelp:
    """One delayed, non-interactive hint shared across controls in a window."""

    def __init__(self, owner: tk.Misc) -> None:
        self.owner = owner
        self.pending: str | None = None
        self.popup: tk.Toplevel | None = None
        self.target: tk.Misc | None = None

    def add(self, widget: tk.Misc, message: str) -> None:
        for event_name in ("<Enter>", "<FocusIn>"):
            widget.bind(event_name, lambda event: self.schedule(event, message), add="+")
        for event_name in (
            "<Leave>",
            "<FocusOut>",
            "<ButtonPress>",
            "<KeyPress>",
            "<Unmap>",
            "<Destroy>",
        ):
            widget.bind(event_name, lambda event: self.dismiss(event.widget), add="+")

    def schedule(self, event: tk.Event, message: str) -> None:
        self.dismiss()
        self.target = event.widget
        anchor_x = event.x_root if event.type == tk.EventType.Enter else None
        self.pending = self.owner.after(550, self.show, event.widget, message, anchor_x)

    def dismiss(self, target: tk.Misc | None = None) -> None:
        if target is not None and target is not self.target:
            return
        if self.pending is not None:
            self.owner.after_cancel(self.pending)
            self.pending = None
        if self.popup is not None:
            self.popup.destroy()
            self.popup = None
        self.target = None

    def show(self, widget: tk.Misc, message: str, anchor_x: int | None = None) -> None:
        self.pending = None
        if self.target is not widget or not widget.winfo_viewable():
            return
        popup = self.popup = tk.Toplevel(self.owner)
        popup.withdraw()
        popup.overrideredirect(True)
        tk.Label(
            popup,
            text=message,
            bg="#fff6d8",
            fg=INK,
            justify="left",
            wraplength=320,
            relief="solid",
            borderwidth=1,
            padx=8,
            pady=5,
            font=(FONT, 10),
        ).pack()
        popup.update_idletasks()
        if self.popup is not popup:  # an unmap/destroy event may have dismissed it
            return
        left, top = widget.winfo_vrootx(), widget.winfo_vrooty()
        right = left + widget.winfo_vrootwidth()
        bottom = top + widget.winfo_vrootheight()
        x = (widget.winfo_rootx() if anchor_x is None else anchor_x) + 10
        x = max(left, min(x, right - popup.winfo_reqwidth()))
        y = widget.winfo_rooty() + widget.winfo_height() + 5
        if y + popup.winfo_reqheight() > bottom:
            y = max(top, widget.winfo_rooty() - popup.winfo_reqheight() - 5)
        popup.geometry(f"+{x}+{y}")
        popup.deiconify()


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
        root.minsize(958, 530)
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
        self.copy_sources = tk.StringVar(value="Yes")
        self.add_copy_sources = tk.StringVar(value="Yes")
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
        self.run_can_pause = False
        self.backend = tk.StringVar(value=BACKEND_REGISTRY[DEFAULT_BACKEND].label)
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
        self.step_timings: StageTimings | None = None
        self.engine_phase = False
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
        self.activity_started: float | None = None
        self.activity_strip_mode = "idle"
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
        self.help_window: tk.Toplevel | None = None
        self.tips = HoverHelp(root)
        self.layout()
        root.bind("<F1>", self.open_help_shortcut, add="+")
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
        self,
        parent: tk.Widget,
        label: str,
        value: tk.StringVar,
        browse: Callable[[], None],
        hint: str,
    ) -> None:
        tk.Label(parent, text=label, bg=PAPER, fg=INK, font=(FONT, 10, "bold")).pack(anchor="w")
        row = tk.Frame(parent, bg=PAPER)
        row.pack(fill="x", pady=(3, 7))
        field = ttk.Entry(row, textvariable=value, font=(FONT, 10))
        button = ttk.Button(row, text="Browse…", command=browse)
        field.pack(side="left", fill="x", expand=True, padx=(0, 8))
        button.pack(side="right")
        self.inputs.extend((field, button))
        self.tips.add(field, hint)
        self.tips.add(button, hint)

    def open_help_shortcut(self, _event: tk.Event) -> str:
        self.show_help()
        return "break"

    def show_help(self) -> None:
        self.tips.dismiss()
        if self.help_window is not None and self.help_window.winfo_exists():
            self.help_window.deiconify()
            self.help_window.lift()
            return
        window = self.help_window = tk.Toplevel(self.root)
        window.title("SplatVR Studio Help")
        window.transient(self.root)
        window.configure(bg=SURFACE)
        window.geometry("720x580")
        window.minsize(420, 325)
        window.bind("<Escape>", lambda _event: window.destroy())
        tk.Label(
            window, text="Using SplatVR Studio", bg=SURFACE, fg=INK, font=(FONT, 18, "bold")
        ).pack(anchor="w", padx=18, pady=(13, 9))
        body = tk.Frame(window, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=18)
        scrollbar = ttk.Scrollbar(body, orient="vertical")
        scrollbar.pack(side="right", fill="y")
        content = tk.Text(
            body,
            wrap="word",
            height=12,
            padx=14,
            pady=10,
            bg=PAPER,
            fg=INK,
            font=(FONT, 11),
            yscrollcommand=scrollbar.set,
            spacing3=8,
        )
        scrollbar.configure(command=content.yview)
        content.pack(side="left", fill="both", expand=True)
        content.tag_configure("section", font=(FONT, 12, "bold"), foreground=BLUE)
        for title, paragraph in HELP_SECTIONS:
            content.insert("end", title + "\n", "section")
            content.insert("end", paragraph + "\n")
        content.configure(state="disabled")
        ttk.Button(window, text="Close", command=window.destroy).pack(
            side="right", padx=18, pady=12
        )
        content.focus_set()

    def copy_selector(self, parent: tk.Frame, variable: tk.StringVar) -> ttk.Combobox:
        label = ttk.Label(parent, text="Copy sources:")
        label.pack(side="left", padx=(0, 5))
        selector = ttk.Combobox(
            parent, textvariable=variable, values=("Yes", "No"), state="readonly", width=4
        )
        selector.pack(side="left", padx=(0, 8))
        self.tips.add(label, COPY_SOURCES_HINT)
        self.tips.add(selector, COPY_SOURCES_HINT)
        return selector

    def layout(self) -> None:
        header = tk.Frame(self.root, bg=NAVY)
        header.pack(fill="x")
        tk.Label(header, text="SplatVR Studio", bg=NAVY, fg=PAPER, font=(FONT, 23, "bold")).pack(
            side="left", padx=26, pady=9
        )
        self.help_button = ttk.Button(header, text="Help (F1)", command=self.show_help)
        self.help_button.pack(side="right", padx=(0, 20))
        self.tips.add(
            self.help_button, "Open the offline quick-start guide. You can also press F1."
        )
        badges = tk.Frame(header, bg=NAVY)
        badges.pack(side="right", padx=26)
        self.build_badge = tk.Label(
            badges,
            text=f"Build {self.build}",
            bg=NAVY,
            fg=PAPER,
            font=(FONT, 10, "bold"),
        )
        self.build_badge.pack(anchor="e")
        self.resource_label = tk.Label(
            badges, textvariable=self.resources, bg=NAVY, fg="#a9cce9", font=(FONT, 9)
        )
        self.resource_label.pack(anchor="e")
        tk.Frame(self.root, bg="#2b76aa", height=3).pack(fill="x")
        self.layout_activity_strip()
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
        project_status = tk.Label(
            titles,
            textvariable=self.project_state,
            bg=SURFACE,
            fg=MUTED,
            font=(FONT, 10),
            justify="left",
            anchor="w",
            wraplength=500,
        )
        project_status.pack(fill="x")
        wrap_to_width(project_status)
        self.switch_button = ttk.Button(bar, text="Projects\u2026", command=self.show_start)
        self.switch_button.pack(side="right", anchor="n")
        self.sources_button = ttk.Button(bar, text="Sources\u2026", command=self.show_sources)
        self.sources_button.pack(side="right", anchor="n", padx=(0, 7))
        self.sources_window: tk.Toplevel | None = None
        body = tk.Frame(self.work_view, bg=SURFACE)
        body.pack(fill="both", expand=True, pady=(11, 0))
        body.columnconfigure(0, weight=3, uniform="workspace")
        body.columnconfigure(1, weight=2, uniform="workspace")
        body.rowconfigure(0, weight=1)
        self.sources_scroll = ScrollColumn(body, SURFACE)
        self.sources_scroll.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        left = self.sources_scroll.content
        right_column = tk.Frame(body, bg=SURFACE)
        right_column.grid(row=0, column=1, sticky="nsew")
        run_actions = section(right_column, "Reconstruction")
        run_actions.pack(fill="x", pady=(0, 12))
        self.run_button = ttk.Button(
            run_actions, text="Run reconstruction", style="Primary.TButton", command=self.run
        )
        self.run_button.pack(fill="x", padx=20, pady=(0, 6))
        self.resume_button = ttk.Button(run_actions, text="Continue run", command=self.resume)
        self.resume_button.pack(fill="x", padx=20, pady=(0, 14))
        self.activity_scroll = ScrollColumn(right_column, SURFACE)
        self.activity_scroll.pack(fill="both", expand=True)
        right = self.activity_scroll.content
        source = section(left, "Source material")
        source.pack(fill="x", pady=(0, 12))
        form = tk.Frame(source, bg=PAPER)
        form.pack(fill="x", padx=20, pady=(0, 14))
        self.field(
            form,
            "Videos (MP4/MOV) or photos (JPEG/PNG)",
            self.source,
            self.choose_source,
            "Select overlapping views of one static scene. You can select multiple media files.",
        )
        folder_row = tk.Frame(form, bg=PAPER)
        folder_row.pack(fill="x", pady=(0, 8))
        folder_button = ttk.Button(
            folder_row, text="Add folder (videos & photos)…", command=self.choose_folder
        )
        folder_button.pack(side="left")
        recursive = ttk.Checkbutton(folder_row, text="Include sub-folders", variable=self.recursive)
        recursive.pack(side="left", padx=(10, 0))
        self.inputs.extend((folder_button, recursive))
        self.tips.add(folder_button, "Collect supported photos and videos from one local folder.")
        self.tips.add(recursive, "Also search inside folders nested under the selected folder.")
        self.field(
            form,
            "Project folder",
            self.destination,
            self.choose_destination,
            "Choose a new folder on a local disk for copied sources and reconstruction results.",
        )
        import_row = tk.Frame(form, bg=PAPER)
        import_row.pack(fill="x")
        self.inputs.append(self.copy_selector(import_row, self.copy_sources))
        self.import_button = ttk.Button(
            import_row, text="Import sources", command=self.import_source
        )
        self.import_button.pack(side="right")
        self.tips.add(self.import_button, "Verify the selected media and create the project.")
        metadata = tk.Label(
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
        )
        metadata.pack(fill="x", padx=20, pady=(0, 11))
        wrap_to_width(metadata, padding=24)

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
                    "Engine unavailable. See docs/MACOS.md for the local engine setup."
                    if sys.platform == "darwin"
                    else (
                        "Engine unavailable. Reinstall SplatVR Studio."
                        if self.installed
                        else "Engine unavailable. Open the installed SplatVR Studio from Start."
                    )
                ),
                bg=PAPER,
                fg=RED,
                font=(FONT, 10),
                wraplength=420,
                justify="left",
            ).pack(anchor="w", pady=(0, 8))
        choices = tk.Frame(fields, bg=PAPER)
        choices.pack(fill="x", pady=(0, 8))
        for index, (label, value, options, width, hint) in enumerate(
            (
                (
                    "Projection",
                    self.projection,
                    tuple(PROJECTIONS),
                    23,
                    "Use Perspective for regular footage or photos. Use 360° for a compatible, "
                    "stitched monoscopic 2:1 MP4, not raw dual-fisheye.",
                ),
                (
                    "Quality",
                    self.preset,
                    tuple(PRESETS),
                    10,
                    "Quick is best for checking a capture. Higher settings can improve detail "
                    "but generally take more time and memory.",
                ),
                (
                    "Sample FPS",
                    self.fps,
                    (),
                    7,
                    "Target views sampled per second of video, not playback FPS. More views "
                    "can help coverage but take longer; this does not change photos.",
                ),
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
            self.tips.add(entry, hint)
        projection_hint = tk.Label(
            fields,
            textvariable=self.projection_hint,
            bg=PAPER,
            fg=MUTED,
            font=(FONT, 9),
            justify="left",
            wraplength=450,
            anchor="w",
        )
        projection_hint.pack(fill="x", pady=(0, 4))
        wrap_to_width(projection_hint)
        budget_row = tk.Frame(fields, bg=PAPER)
        budget_row.pack(fill="x", pady=(0, 6))
        self.auto_budget_check = ttk.Checkbutton(
            budget_row,
            text="Auto cross-clip frame budget",
            variable=self.auto_budget,
        )
        self.auto_budget_check.pack(anchor="w")
        self.inputs.append(self.auto_budget_check)
        self.tips.add(
            self.auto_budget_check,
            "Let the app divide the available frame budget among clips in a multi-clip project.",
        )
        budget_hint = tk.Label(
            budget_row,
            textvariable=self.budget_hint,
            bg=PAPER,
            fg=BLUE,
            font=(FONT, 9),
            justify="left",
            wraplength=340,
            anchor="w",
        )
        budget_hint.pack(fill="x")
        wrap_to_width(budget_hint)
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
        self.mask_box.pack(side="left", padx=(8, 0), fill="x", expand=True)
        self.mask_box.bind("<<ComboboxSelected>>", lambda _: self.refresh_mask_controls())
        mask_controls = tk.Frame(fields, bg=PAPER)
        mask_controls.pack(fill="x", pady=(0, 6))
        self.nadir_spin = ttk.Spinbox(
            mask_controls, from_=10, to=45, textvariable=self.nadir_angle, width=5, justify="center"
        )
        self.nadir_spin.pack(side="left")
        tk.Label(mask_controls, text="nadir °", bg=PAPER, fg=MUTED, font=(FONT, 9)).pack(
            side="left", padx=(4, 0)
        )
        self.mask_preview = ttk.Button(
            mask_controls, text="Preview sample mask", command=self.preview_mask_sample
        )
        self.mask_preview.pack(side="right")
        self.inputs.extend((self.mask_box, self.nadir_spin, self.mask_preview))
        self.tips.add(
            self.mask_box,
            "The 360° nadir cone works without an AI model. Other masking modes need "
            "an optional local model runtime. Leave Off for a first run.",
        )
        self.tips.add(
            self.nadir_spin, "Set the size in degrees of the mask below a stitched 360° camera."
        )
        self.tips.add(
            self.mask_preview,
            "Open a sample overlay from your video or photos without changing the source files.",
        )
        export_choices = tk.Frame(fields, bg=PAPER)
        export_choices.pack(fill="x", pady=(0, 8))
        for label, value, hint in (
            (
                "RGB point cloud",
                self.want_cloud,
                "Export geometry as coloured points. If selected alone, skip splat training.",
            ),
            (
                "Gaussian splats",
                self.want_splats,
                "Train a scene for viewing from new viewpoints. Required for the HTML preview.",
            ),
        ):
            option = ttk.Checkbutton(
                export_choices, text=label, variable=value, command=self.refresh_controls
            )
            option.pack(side="left", padx=(0, 12))
            self.inputs.append(option)
            self.tips.add(option, hint)
        backend_row = tk.Frame(fields, bg=PAPER)
        backend_row.pack(fill="x", pady=(0, 4))
        tk.Label(backend_row, text="Backend", bg=PAPER, fg=INK, font=(FONT, 10, "bold")).pack(
            side="left", padx=(0, 8)
        )
        self.backend_box = ttk.Combobox(
            backend_row,
            textvariable=self.backend,
            values=tuple(BACKEND_REGISTRY[key].label for key in supported_backends()),
            state="readonly",
            width=30,
        )
        self.backend_box.pack(side="left", fill="x", expand=True)
        self.backend_box.bind("<<ComboboxSelected>>", lambda _: self.choose_backend())
        self.inputs.append(self.backend_box)
        self.tips.add(
            self.backend_box,
            "Use OOOSplat for your first run. Other methods may need separately prepared "
            "local tools and do not support every input type.",
        )
        backend_note = tk.Label(
            fields,
            textvariable=self.backend_note,
            bg=PAPER,
            fg=MUTED,
            font=(FONT, 9),
            justify="left",
            anchor="w",
            wraplength=450,
        )
        backend_note.pack(fill="x", pady=(0, 6))
        wrap_to_width(backend_note)
        also = tk.Frame(fields, bg=PAPER)
        also.pack(fill="x", pady=(0, 6))
        toggles = (
            (LINGBOT_KEY, "Also run LingBot-Map", self.also_v1),
            (LINGBOT_V2_KEY, "Also run LingBot-Map v2", self.also_v2),
        )
        for key, label, variable in toggles:
            if key not in supported_backends():
                continue
            option = ttk.Checkbutton(also, text=label, variable=variable)
            option.pack(side="left", padx=(0, 12))
            self.inputs.append(option)
            self.tips.add(
                option, "Compare this optional local method on the same perspective inputs."
            )
        height_row = tk.Frame(fields, bg=PAPER)
        height_row.pack(fill="x", pady=(0, 6))
        tk.Label(
            height_row, text="Camera height (cm)", bg=PAPER, fg=INK, font=(FONT, 10, "bold")
        ).pack(side="left")
        self.height_spin = ttk.Spinbox(
            height_row,
            from_=150,
            to=180,
            increment=1,
            textvariable=self.capture_height,
            width=6,
            justify="center",
        )
        self.height_spin.pack(side="left", padx=(8, 0))
        self.inputs.append(self.height_spin)
        self.tips.add(
            self.height_spin,
            "Enter the camera's physical height in centimetres for the scale estimate.",
        )
        method_card = tk.Label(
            fields,
            textvariable=self.method_card,
            bg=PAPER,
            fg=INK,
            font=(FONT, 9),
            justify="left",
            anchor="w",
            wraplength=450,
        )
        method_card.pack(fill="x", pady=(0, 6))
        wrap_to_width(method_card)
        self.preview_check = ttk.Checkbutton(
            fields, text="Include offline preview", variable=self.preview
        )
        self.preview_check.pack(anchor="w")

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
        wrap_to_width(self.stage)
        progress_track = tk.Frame(activity, bg=PAPER)
        progress_track.pack(fill="x", padx=20, pady=(10, 9))
        self.measured_progress = ttk.Progressbar(progress_track, variable=self.percent, maximum=100)
        self.working_progress = ttk.Progressbar(progress_track, mode="indeterminate")
        self.measured_progress.pack(fill="x")
        self.working = False
        self.wrapped(activity, self.detail)
        self.wrapped(activity, self.timing)
        controls = tk.Frame(activity, bg=PAPER)
        controls.pack(fill="x", padx=20, pady=(0, 15))
        self.pause_button = ttk.Button(controls, text="Pause", command=self.pause)
        self.stop_button = ttk.Button(controls, text="Stop", command=self.stop)
        self.history_button = ttk.Button(controls, text="Run history…", command=self.show_history)
        self.log_button = ttk.Button(controls, text="Open log folder", command=self.show_log)
        self.button_grid(
            controls, (self.pause_button, self.stop_button, self.history_button, self.log_button)
        )

        results = section(right, "Reconstruction outputs")
        results.pack(fill="x")
        self.wrapped(results, self.result_text)
        actions = tk.Frame(results, bg=PAPER)
        actions.pack(fill="x", padx=20, pady=(0, 15))
        self.preview_button = ttk.Button(
            actions, text="Open offline preview", command=self.show_preview
        )
        self.files_button = ttk.Button(actions, text="Open exports", command=self.show_output)
        self.project_button = ttk.Button(
            actions, text="Open project folder", command=self.show_project
        )
        self.package_button = ttk.Button(actions, text="Package scene…", command=self.package_scene)
        self.vive_button = ttk.Button(actions, text="Package for Vive…", command=self.package_vive)
        self.godot_button = ttk.Button(actions, text="Open Godot viewer", command=self.open_godot)
        self.dropin_button = ttk.Button(
            actions, text="Save Vive folder…", command=self.save_vive_folder
        )
        self.alignment_button = ttk.Button(
            actions, text="Clip alignment…", command=self.show_alignment
        )
        result_buttons = [
            self.preview_button,
            self.files_button,
            self.project_button,
            self.package_button,
            self.vive_button,
            self.dropin_button,
            self.alignment_button,
        ]
        if sys.platform != "darwin":
            result_buttons.append(self.godot_button)
        self.button_grid(actions, tuple(result_buttons))
        for widget, hint in (
            (self.switch_button, "Return to the list of projects."),
            (self.sources_button, "View or change the media copied into this project."),
            (
                self.preview_check,
                "Build a self-contained HTML viewer when exporting Gaussian splats.",
            ),
            (
                self.run_button,
                "Start a new local reconstruction using the selected settings and outputs.",
            ),
            (
                self.resume_button,
                "Continue the newest unfinished run if its checkpoint is compatible.",
            ),
            (self.pause_button, "Pause after a supported checkpoint has been saved."),
            (self.stop_button, "Request a stop and retain any checkpoints already saved."),
            (self.history_button, "See previous attempts and their status for this project."),
            (self.log_button, "Open diagnostic files for the current attempt."),
            (
                self.preview_button,
                "Open the generated 3D scene in your browser without uploading it.",
            ),
            (
                self.files_button,
                "Open this run's output folder, including its selected PLY exports.",
            ),
            (self.project_button, "Open the project folder containing sources and runs."),
            (self.package_button, "Bundle the result and supporting metadata for transfer."),
            (self.vive_button, "Export for a compatible Windows Vive viewer setup."),
            (self.dropin_button, "Save a folder for a compatible Windows SteamVR setup."),
            (self.godot_button, "Open the local viewer if it is available on this system."),
            (
                self.alignment_button,
                "See which source views registered and which clips contributed geometry.",
            ),
        ):
            self.tips.add(widget, hint)

    @staticmethod
    def button_grid(frame: tk.Frame, buttons: tuple[ttk.Button, ...]) -> None:
        """Use one column when two button labels would no longer fit."""

        columns = 0

        def arrange(event: tk.Event) -> None:
            nonlocal columns
            available = event.width
            pairs = zip(buttons[::2], buttons[1::2], strict=False)
            minimum = max(
                (a.winfo_reqwidth() + b.winfo_reqwidth() + 8 for a, b in pairs), default=0
            )
            requested = 2 if available >= minimum else 1
            if columns == requested:
                return
            columns = requested
            frame.columnconfigure(0, weight=1)
            frame.columnconfigure(1, weight=int(columns == 2))
            for index, button in enumerate(buttons):
                button.grid(
                    row=index // columns,
                    column=index % columns,
                    sticky="ew",
                    padx=(0, 8 if columns == 2 and index % 2 == 0 else 0),
                    pady=(0, 6),
                )

        # Pack frames need an initial requested height before the first Configure.
        for index, button in enumerate(buttons):
            button.grid(row=index, column=0, sticky="ew", pady=(0, 6))
        frame.bind("<Configure>", arrange, add="+")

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
        wrap_to_width(label, padding=4)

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
        for widget, hint in (
            (
                self.start_continue_button,
                "Reuse a compatible checkpoint from your unfinished project.",
            ),
            (
                self.start_open_last_button,
                "Open the unfinished project without resuming automatically.",
            ),
            (self.open_button, "Choose an existing SplatVR project folder."),
            (self.new_button, "Set up a project from local clips or photos of one scene."),
            (self.open_selected_button, "Open the highlighted recent project."),
        ):
            self.tips.add(widget, hint)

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
        self.copy_sources.set("Yes")
        self.output = self.log = None
        self.has_preview = self.has_pair = self.has_gaussian = False
        self.clip_alignment = []
        self.summary = None
        self.resumable = False
        self.continue_result = None
        self.continue_problems = ()
        self.continue_token = None
        self.show_working(False)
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
            self.show_working(False)
            self.show_continue()
            return
        if upstream is None:
            self.continue_problems = ("The reconstruction engine is unavailable.",)
            self.show_working(False)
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
        self.show_working(True)
        self.show_continue()

    def on_continue(self, value: object) -> None:
        token, result, problems = cast(tuple[object, ContinueCheck | None, tuple[str, ...]], value)
        if token is not self.continue_token or self.busy:
            return
        self.show_working(False)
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
            recursive = self.recursive.get()

            def work() -> tuple[str, object]:
                found_videos = found_photos = ignored = 0
                for name in paths:
                    candidate = Path(name)
                    if candidate.is_dir():
                        scan = scan_folder(candidate, recursive=recursive)
                        found_videos += len(scan.videos)
                        found_photos += len(scan.images)
                        ignored += len(scan.ignored)
                parts = [
                    f"{count} {label}"
                    for count, label in ((found_videos, "video(s)"), (found_photos, "photo(s)"))
                    if count
                ]
                note = (
                    " + ".join(parts) + " ready to import"
                    if parts
                    else "No supported media in the selected folders"
                )
                if ignored:
                    note += f" ({ignored} non-media file(s) ignored)"
                return "folder-scan", f"Folder scan: {note}."

            self.start("Scanning folders", "Looking for supported photos and videos.", work)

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
        needs_nadir = (
            mode in {"filmer-cone", "filmer", "both"}
            and PROJECTIONS[self.projection.get()] == "equirectangular"
        )
        state = "normal" if needs_nadir else "disabled"
        self.nadir_spin.configure(state=state)
        self.mask_preview.configure(state="normal" if mode != MaskMode.OFF.value else "disabled")

    def preview_mask_sample(self) -> None:
        if self.busy:
            return
        project = self.project
        if project is None:
            messagebox.showinfo("Preview sample mask", "Open a project first.", parent=self.root)
            return
        try:
            settings = self.mask_settings_for_ui()
        except ValueError as error:
            messagebox.showerror("Preview sample mask", str(error), parent=self.root)
            return
        if not settings.mode.active:
            messagebox.showinfo(
                "Preview sample mask", "Choose an auto-mask mode first.", parent=self.root
            )
            return
        projection = PROJECTIONS[self.projection.get()]

        upstream = self.engine_root

        def work() -> tuple[str, object]:
            ffmpeg = engine_tools(upstream).get("ffmpeg") if upstream is not None else None
            try:
                target = masking.preview_project_mask(
                    project_sources(project), settings, projection, ffmpeg=ffmpeg
                )
            except RuntimeError as error:
                return "error", str(error)
            return "mask-preview", target

        self.start("Creating mask preview", "Checking sources and masking a sample frame.", work)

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
        # These are display hints from the manifest verified by the worker.
        # Do not read and hash linked 8K source files again on the Tk thread.
        manifest = json.loads(local_path(project / "project.json").read_text("utf-8"))
        captures, sources = manifest.get("captures"), manifest.get("sources")
        if not isinstance(captures, list) or not isinstance(sources, list):
            return (), 0
        if len(captures) != len(sources):
            return (), 0
        specs: list[ClipSpec] = []
        photo_count = 0
        for idx, (source, capture) in enumerate(zip(sources, captures, strict=True)):
            if not isinstance(capture, dict) or not isinstance(source, dict):
                continue
            if source.get("type") == "images":
                photo_count += int(capture.get("imageCount") or 0)
            else:
                duration = capture.get("durationSeconds")
                frame_rate = capture.get("frameRate")
                specs.append(
                    ClipSpec(
                        index=idx,
                        name=Path(str(source.get("relativePath", "local clip"))).name,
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
        if manifest.get("schemaVersion") in (3, 4):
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
            if any(row.get("storage") == "reference" for row in sets):
                detail += " · Uses local originals"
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

        probe = self.engine_probe
        recursive = self.recursive.get()
        copy_sources = self.copy_sources.get() == "Yes"

        def job() -> tuple[str, object]:
            executable = str(local_path(Path(probe))) if probe else None
            import_collection(
                sources,
                project,
                recursive=recursive,
                executable=executable,
                copy_sources=copy_sources,
            )
            return "project", self.read_project(project)

        action = (
            "Copying sources" if copy_sources else "Referencing local originals without copying"
        )
        self.start("Importing sources", f"{action} and recording checksums.", job)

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
        if projection == "equirectangular" and (
            learned or BACKENDS[self.backend.get()] == "spirula"
        ):
            self.backend_note.set(
                "360\u00b0 runs use OOOSplat. Other methods are perspective only."
            )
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
        if len(methods) == 1:
            key = methods[0]
            self.history_key = history_key(projection, quality)
            auto_budget = self.auto_budget.get()
            mask_settings = self.mask_settings_for_ui()
            self.launch(
                "Preparing reconstruction",
                BACKEND_REGISTRY[key].note or "Checking the project before launching the engine.",
                lambda control: self._run_method(
                    key,
                    project,
                    upstream,
                    fps,
                    quality,
                    projection,
                    outputs,
                    preview,
                    control,
                    auto_budget,
                    mask_settings,
                ),
                can_pause=BACKEND_REGISTRY[key].can_pause,
            )
            return
        self.run_selected(project, upstream, methods, fps, quality, projection, outputs, preview)

    def _run_method(
        self,
        key: str,
        project: Path,
        upstream: Path,
        fps: float,
        quality: str,
        projection: str,
        outputs: str,
        preview: bool,
        control: RunControl,
        auto_budget: bool,
        mask_settings: MaskSettings | None,
        frames: Path | None = None,
    ) -> Path:
        learned = key.startswith("lingbot")
        measured = key == DEFAULT_BACKEND
        collector = StageTimings(output=outputs)
        profile = (
            profile_path(
                project,
                (
                    self.build,
                    key,
                    fps,
                    quality,
                    projection,
                    outputs,
                    preview,
                    auto_budget,
                    mask_settings,
                ),
            )
            if measured
            else None
        )
        if measured:
            self.events.put(
                ("stage-plan", StageTimings(previous=read_measurements(profile), output=outputs))
            )

        def phase(name: str, message: str) -> None:
            now = time.monotonic()
            collector.begin(name, now)
            self.events.put(("stage-phase", (name, message, now)))

        def native_timings(times: dict[str, float]) -> None:
            # The worker does not see native subphases; only the supervisor can time launch.
            collector.observed.pop("start_engine", None)
            collector.observed.update(times)

        result = run_backend(
            key,
            BackendRequest(
                project,
                upstream,
                fps,
                quality,
                projection=projection,
                outputs=outputs,
                preview=preview,
                control=control,
                on_log=lambda path: self.events.put(("log", path)),
                on_phase=phase if measured else None,
                on_native_timings=native_timings if measured else None,
                auto_budget=True if learned else auto_budget,
                mask_settings=None if learned else mask_settings,
                prepared_frames=frames if learned else None,
            ),
        )
        if measured:
            collector.finish(time.monotonic())
            with contextlib.suppress(OSError):
                save_measurements(profile, collector.observed)
            self.events.put(("stage-completed", dict(collector.observed)))
        return result

    def refresh_method_card(self) -> None:
        if not hasattr(self, "method_card"):
            return
        quality = PRESETS.get(self.preset.get(), "ultra")
        projection = PROJECTIONS.get(self.projection.get(), "perspective")
        self.method_card.set(describe_methods(self.chosen_methods(projection), quality))

    def capture_cm(self) -> float:
        return parse_capture_height_cm(self.capture_height.get())

    def chosen_methods(self, projection: str) -> list[str]:
        primary = BACKENDS[self.backend.get()]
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
            elif name == "spirula":
                problem = BACKEND_REGISTRY[name].availability()
            if problem:
                notes.append(problem)
            else:
                kept.append(name)
        if notes:
            self.backend_note.set(" ".join(notes))
        return kept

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
                        project=project,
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
                return self._run_method(
                    name,
                    project,
                    upstream,
                    fps,
                    quality,
                    projection,
                    outputs,
                    preview,
                    active,
                    auto_budget,
                    mask_settings,
                    holder.get("frames"),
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
        self.run_can_pause = all(BACKEND_REGISTRY[key].can_pause for key in methods)
        self.start(
            "Preparing reconstruction",
            "Running the selected methods one at a time on one GPU.",
            worker,
        )

    def _resume_with_timings(self, project: Path, upstream: Path, control: RunControl) -> Path:
        self.events.put(("stage-plan", StageTimings(resumed=True)))
        return run_backend(
            DEFAULT_BACKEND,
            BackendRequest(
                project,
                upstream,
                0.0,
                "fast",
                resume=True,
                on_log=lambda path: self.events.put(("log", path)),
                on_phase=lambda code, message: self.events.put(
                    ("stage-phase", (code, message, time.monotonic()))
                ),
                on_native_timings=lambda times: self.events.put(("stage-observed", times)),
                control=control,
            ),
        )

    def resume(self) -> None:
        project, upstream = self.project, self.engine_root
        if self.busy or project is None or upstream is None or not self.resumable:
            return
        self.launch(
            "Resuming reconstruction",
            "Validating saved checkpoints before continuing.",
            lambda control: self._resume_with_timings(project, upstream, control),
        )

    def launch(
        self,
        stage: str,
        detail: str,
        run: Callable[[RunControl], Path],
        *,
        can_pause: bool = True,
    ) -> None:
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
        self.run_can_pause = can_pause
        self.start(stage, detail, job)

    def pause(self) -> None:
        if self.control is not None and self.busy and self.run_can_pause:
            self.control.request_pause()
            self.activity.set("Pausing after safe checkpoint")

    def stop(self) -> None:
        if self.control is not None and self.busy:
            self.control.request_stop()
            self.activity.set("Stopping")

    def layout_activity_strip(self) -> None:
        """Place feedback above both views, independent of the scrolling workspace."""
        strip = tk.Frame(self.root, bg=PAPER)
        strip.pack(fill="x")
        ttk.Style(strip).configure(
            "Pending.Horizontal.TProgressbar", background="#a45b09", troughcolor=EDGE
        )
        self.activity_meter = ttk.Progressbar(strip, length=140, maximum=100)
        self.activity_meter.pack(side="right", padx=(12, 24), pady=8)
        self.activity_elapsed = tk.Label(
            strip, text="", bg=PAPER, fg=MUTED, font=(FONT, 10), anchor="e"
        )
        self.activity_elapsed.pack(side="right", padx=(6, 0), pady=5)
        self.activity_phase = tk.Label(
            strip, text="Ready", bg=PAPER, fg=INK, font=(FONT, 10, "bold"), anchor="w"
        )
        self.activity_phase.pack(side="left", fill="x", expand=True, padx=24, pady=5)
        self.activity_meter.pack_forget()

    def sync_activity_strip(self) -> None:
        """Use measured engine progress when available; otherwise animate without a percentage."""
        active = self.busy or self.working
        mode = "measured" if self.busy and not self.working else "waiting" if active else "idle"
        if mode != self.activity_strip_mode:
            self.activity_strip_mode = mode
            self.activity_meter.stop()
            if mode == "idle":
                self.activity_meter.pack_forget()
            else:
                self.activity_meter.configure(
                    mode="indeterminate" if mode == "waiting" else "determinate",
                    style=(
                        "Pending.Horizontal.TProgressbar"
                        if mode == "waiting"
                        else "Horizontal.TProgressbar"
                    ),
                    value=0,
                )
                if not self.activity_meter.winfo_manager():
                    self.activity_meter.pack(
                        side="right", before=self.activity_elapsed, padx=(12, 24)
                    )
                if mode == "waiting":
                    self.activity_meter.start(45)
        if not active:
            self.activity_started = None
            self.activity_phase.configure(text="Ready", fg=INK)
            self.activity_elapsed.configure(text="")
            return
        now = time.monotonic()
        if self.activity_started is None:
            self.activity_started = now
        phase = self.activity.get() if self.busy else "Checking run checkpoint"
        if mode == "measured":
            percent = self.percent.get()
            phase = f"{phase}  ·  {percent:.1f}%"
            self.activity_meter.configure(value=percent)
        self.activity_phase.configure(text=phase, fg=BLUE if mode == "measured" else "#80511a")
        self.activity_elapsed.configure(text=f"Elapsed: {duration(now - self.activity_started)}")

    def show_working(self, working: bool) -> None:
        """Animate only when there is no measured percentage to display."""
        if self.working == working:
            return
        self.working = working
        if working:
            self.measured_progress.pack_forget()
            self.working_progress.pack(fill="x")
            self.working_progress.start(45)
        else:
            self.working_progress.stop()
            self.working_progress.pack_forget()
            self.measured_progress.pack(fill="x")

    def start(self, stage: str, detail: str, work: Callable[[], tuple[str, object]]) -> None:
        self.busy = True
        self.show_working(True)
        self.activity.set(stage)
        self.detail.set(detail)
        self.stage.configure(fg=BLUE)
        self.percent.set(0)
        self.tracker = None
        self.step_timings = None
        self.engine_phase = False
        self.timing.set("")
        self.sync_activity_strip()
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
            elif kind == "stage-plan":
                self.step_timings = cast(StageTimings, value)
                self.engine_phase = False
            elif kind == "stage-phase":
                name, message, started = cast(tuple[str, str, float], value)
                self.engine_phase = name == "start_engine"
                if self.step_timings is not None:
                    self.step_timings.begin(name, started)
                self.show_working(True)
                control = self.control
                if control is None or (not control.pause.is_set() and not control.stop.is_set()):
                    self.activity.set(message)
                    self.detail.set(message)
            elif kind in {"stage-observed", "stage-completed"}:
                if self.step_timings is not None:
                    if kind == "stage-completed":
                        self.step_timings.finish(time.monotonic())
                    self.step_timings.observed.update(cast(dict[str, float], value))
                    self.refresh_step_timings()
            elif kind == "resources":
                self.show_resources(cast(Snapshot, value))
            elif kind == "published":
                self.apply_result(value, final=False)
                self.log = None
                self.tracker = None
                self.step_timings = None
                self.engine_phase = False
                self.show_working(True)
            else:
                self.finish(kind, value)
                if self.closing:
                    return
        if (
            self.busy
            and self.control is not None
            and self.log is not None
            and (self.step_timings is None or self.engine_phase)
        ):
            self.show_progress(self.log)
        elif self.busy and self.step_timings is not None:
            self.refresh_step_timings()
        self.sync_activity_strip()
        self.monitor_state.update(folder=self.project or Path.home(), busy=self.busy)
        self.refresh_controls()
        self.root.after(250, self.poll)

    def refresh_step_timings(self, live_remaining: float | None = None) -> None:
        if self.step_timings is None:
            return
        text = self.step_timings.lines(time.monotonic(), live_remaining=live_remaining)
        if self.timing.get() != text:
            self.timing.set(text)

    def show_progress(self, log: Path) -> None:
        try:
            progress = latest(tail(log))
        except OSError:
            progress = None
        if progress is None:
            return
        if self.tracker is None:
            history = (
                self.step_timings.previous
                if self.step_timings is not None
                else load_history(timing_history_path(), self.history_key)
            )
            self.tracker = EtaTracker(history=history)
        estimate = self.tracker.update(progress, time.monotonic())
        paused = self.control is not None and self.control.pause.is_set()
        if not paused and not (self.control and self.control.stop.is_set()):
            self.show_working(False)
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
        if self.step_timings is not None:
            self.step_timings.begin(progress.stage, time.monotonic())
            self.refresh_step_timings(
                estimate.stage_remaining_s
                if progress.counter
                and progress.label in {STAGES.get(progress.stage), "Gaussian training"}
                else None
            )
            return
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
            kind_text = "predicted XYZ/RGB points" if learned else "sparse XYZ/RGB points"
            lines.append(f"{exports['points']['vertices']:,} {kind_text}")
        entry = "\n".join(lines)
        if final and not self.result_lines:
            self.result_lines = [entry]
        elif not final:
            self.result_lines.append(entry)
        self.result_text.set("\n\n".join(self.result_lines))

    def finish(self, kind: str, value: object) -> None:
        self.busy = False
        if self.step_timings is not None and self.step_timings.current:
            if kind in {"result", "queue-done"}:
                self.step_timings.finish(time.monotonic())
            else:
                self.step_timings.interrupt(time.monotonic())
            self.refresh_step_timings()
        self.show_working(False)
        self.sync_activity_strip()
        self.control = None
        self.refresh_resumable()
        if self.closing:
            self.root.destroy()
            return
        if kind == "lingbot":
            self.backend.set(LINGBOT)
            self.backend_note.set(BACKEND_REGISTRY[LINGBOT_KEY].note)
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
        if kind == "mask-preview":
            self.percent.set(100)
            self.stage.configure(fg=GREEN)
            self.activity.set("Sample mask ready")
            self.detail.set(f"Saved overlay preview to {value}")
            self.open_local(cast(Path, value))
            self.refresh_controls()
            return
        if kind == "folder-scan":
            self.metadata.set(str(value))
            self.percent.set(100)
            self.stage.configure(fg=GREEN)
            self.activity.set("Folder scan complete")
            self.detail.set("Choose a project folder, then Import sources.")
            self.refresh_controls()
            return
        if kind == "sources":
            self.open_sources_window(cast(list[dict[str, object]], value))
            self.percent.set(100)
            self.stage.configure(fg=GREEN)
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
            self.percent.set(100)
            self.stage.configure(fg=GREEN)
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
        self.pause_button.state(["!disabled"] if running and self.run_can_pause else ["disabled"])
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
        key = BACKENDS[self.backend.get()]
        backend = BACKEND_REGISTRY[key]
        problem = backend.availability()
        self.backend_note.set(problem or backend.note)
        if not backend.selectable:
            self.backend.set(BACKEND_REGISTRY[DEFAULT_BACKEND].label)
        if problem and key == LINGBOT_KEY:
            self.backend.set(BACKEND_REGISTRY[DEFAULT_BACKEND].label)
            if not self.busy and messagebox.askyesno(
                "Install LingBot-Map", LINGBOT_INSTALL, parent=self.root
            ):
                self.install_lingbot()
            return
        if problem and key == LINGBOT_V2_KEY:
            self.backend.set(BACKEND_REGISTRY[DEFAULT_BACKEND].label)
            if not self.busy and messagebox.askyesno(
                "Install LingBot-Map v2", LINGBOT_V2_INSTALL, parent=self.root
            ):
                self.install_lingbot_v2()
        self.refresh_method_card()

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
        columns = ("index", "kind", "name", "storage", "detail")
        table = self.sources_table = ttk.Treeview(window, columns=columns, show="headings")
        for column, title, width in zip(
            columns,
            ("#", "Type", "Name", "Storage", "Details"),
            (38, 72, 198, 76, 336),
            strict=True,
        ):
            table.heading(column, text=title)
            table.column(column, width=width, anchor="w")
        for row in rows:
            table.insert(
                "",
                "end",
                iid=str(row["index"]),
                values=(
                    row["index"],
                    row["kind"],
                    row["name"],
                    row.get("storage", "Copied"),
                    row["detail"],
                ),
            )
        table.pack(fill="both", expand=True, padx=16)
        storage = tk.Frame(window, bg=PAPER)
        storage.pack(fill="x", padx=16, pady=(10, 0))
        self.copy_selector(storage, self.add_copy_sources)
        ttk.Label(storage, text="For newly added sources only").pack(side="left")
        actions = tk.Frame(window, bg=PAPER)
        actions.pack(fill="x", padx=16, pady=12)
        ttk.Button(actions, text="Add videos or photos\u2026", command=self.add_source_files).pack(
            side="left", padx=(0, 7)
        )
        ttk.Button(
            actions,
            text="Add folder (videos & photos)\u2026",
            command=self.add_source_folder,
        ).pack(side="left", padx=(0, 7))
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
        copy_sources = self.add_copy_sources.get() == "Yes"

        def job() -> tuple[str, object]:
            revise_sources(
                project,
                add=add,
                remove=remove,
                recursive=recursive,
                executable=probe,
                copy_sources=copy_sources,
            )
            return "project", self.read_project(project)

        self.start(
            "Updating sources",
            "Verifying the source list; newly added media use the selected copy option.",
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
            target = local_path(path)
            if sys.platform == "darwin":
                subprocess.run(["/usr/bin/open", str(target)], check=True, timeout=10)
            elif sys.platform == "win32":
                os.startfile(target)  # noqa: S606 - explicit user action on local output
            else:
                messagebox.showinfo("Local output", str(target), parent=self.root)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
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
    """Use the package build number; keep Windows preview folders compatible."""
    bundled = bundle_build(script)
    if bundled is not None:
        return bundled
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
