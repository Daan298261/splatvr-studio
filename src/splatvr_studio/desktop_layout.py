"""Small Tk layout helpers for a resizable desktop workspace."""

import tkinter as tk
from tkinter import ttk


class ScrollColumn(ttk.Frame):
    """Fill the available width; scroll vertically only within this pane."""

    def __init__(self, parent: tk.Widget, background: str) -> None:
        super().__init__(parent)
        self.canvas = tk.Canvas(self, bg=background, borderwidth=0, highlightthickness=0)
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set, yscrollincrement=18)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")
        self.content = tk.Frame(self.canvas, bg=background)
        self.window = self.canvas.create_window(0, 0, window=self.content, anchor="nw")
        self.canvas.bind("<Configure>", self._size_content)
        self.content.bind("<Configure>", self._size_scroll_region)

        top = self.winfo_toplevel()
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            top.bind(sequence, self._wheel, add="+")
        top.bind("<FocusIn>", self._show_focused_control, add="+")

    def _size_content(self, event: tk.Event) -> None:
        self.canvas.itemconfigure(self.window, width=event.width)
        self._size_scroll_region()

    def _size_scroll_region(self, _event: tk.Event | None = None) -> None:
        height = max(self.canvas.winfo_height(), self.content.winfo_reqheight())
        self.canvas.configure(scrollregion=(0, 0, self.canvas.winfo_width(), height))

    def _contains(self, widget: tk.Misc) -> bool:
        return widget is self.canvas or str(widget).startswith(f"{self.content}.")

    def _wheel(self, event: tk.Event) -> str | None:
        if not self._contains(event.widget):
            return None
        first, last = self.canvas.yview()
        if first == 0 and last == 1:
            return None
        if event.num in (4, 5):
            steps = -3 if event.num == 4 else 3
        elif event.delta:
            steps = max(1, abs(event.delta) // 40) * (-1 if event.delta > 0 else 1)
        else:
            return None
        self.canvas.yview_scroll(steps, "units")
        return "break"

    def _show_focused_control(self, event: tk.Event) -> None:
        widget = event.widget
        if not self._contains(widget) or widget is self.canvas:
            return
        y = widget.winfo_rooty() - self.canvas.winfo_rooty()
        height = self.canvas.winfo_height()
        if y >= 0 and y + widget.winfo_height() <= height:
            return
        content_offset = widget.winfo_rooty() - self.content.winfo_rooty()
        bottom = content_offset + widget.winfo_height()
        target = content_offset if y < 0 else bottom - height
        self.canvas.yview_moveto(max(0, target) / max(1, self.content.winfo_reqheight()))


def wrap_to_width(label: tk.Label, padding: int = 0) -> None:
    """Reflow when its allocated width changes, without introducing resize loops."""

    def wrap(event: tk.Event) -> None:
        width = max(1, event.width - padding)
        if label.winfo_pixels(str(label.cget("wraplength"))) != width:
            label.configure(wraplength=width)

    label.bind("<Configure>", wrap, add="+")
