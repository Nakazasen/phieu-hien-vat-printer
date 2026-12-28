"""Panedwindow whose panes are laid out once, when the sash is released.

ttk resizes both panes on every mouse move, and CustomTkinter then redraws every rounded
widget inside them (0.15-2 s per step on office PCs whose security agents hook every window).
While dragging, only a thin guide line moves. The guide is its own top-level window, so Windows
composites it without repainting the widgets underneath.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk


class DeferredSplitter(ttk.Panedwindow):
    """Horizontal two-pane splitter."""

    def __init__(self, master, **kwargs):
        super().__init__(master, orient="horizontal", **kwargs)
        self._guide: tk.Toplevel | None = None
        self._grab_offset = 0
        self._guide_x = 0
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Unmap>", self._cancel, add="+")

    def _on_press(self, event) -> str | None:
        if str(self.tk.call(self._w, "identify", "sash", event.x, event.y)) == "":
            return None
        self._guide_x = self.sashpos(0)
        self._grab_offset = event.x - self._guide_x
        self._guide = tk.Toplevel(self, background="#2FA572", cursor="sb_h_double_arrow")
        self._guide.withdraw()
        self._guide.overrideredirect(True)
        self._guide.attributes("-topmost", True)
        self._move_guide()
        self._guide.deiconify()
        return "break"

    def _move_guide(self) -> None:
        if self._guide is not None:
            x, y = self.winfo_rootx() + self._guide_x, self.winfo_rooty()
            self._guide.geometry(f"3x{self.winfo_height()}+{x}+{y}")

    def _on_drag(self, event) -> str | None:
        if self._guide is None:
            return None
        self._guide_x = min(max(event.x - self._grab_offset, 0), max(self.winfo_width() - 3, 0))
        self._move_guide()
        return "break"

    def _cancel(self, _event=None) -> None:
        """Never leave the guide floating when the window is minimized mid-drag."""
        if self._guide is not None:
            self._guide.destroy()
            self._guide = None

    def _on_release(self, _event) -> str | None:
        if self._guide is None:
            return None
        self._cancel()
        if self._guide_x != self.sashpos(0):
            self.sashpos(0, self._guide_x)
        return "break"
