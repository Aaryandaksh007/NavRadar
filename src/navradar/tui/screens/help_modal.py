"""Keyboard shortcut overview."""

from rich.table import Table
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Static

from navradar.cli import ACCENT, MUTED

SHORTCUTS = (
    ("j / Down, k / Up", "Move selection down / up"),
    ("g / Home, G / End", "Jump to first / last row"),
    ("/", "Search name, path and branch"),
    ("Esc", "Leave search or close this help"),
    ("f", "Cycle filter"),
    ("a, d, u, h", "Show all / dirty / unhealthy / heavy"),
    ("s / S", "Cycle sort column / reverse order"),
    ("Enter", "Toggle detail panel"),
    ("r", "Rescan, ignoring the cache"),
    ("?", "Toggle this help"),
    ("q / Ctrl+C", "Quit"),
)


class HelpModal(ModalScreen[None]):
    BINDINGS = [
        Binding("escape,question_mark", "dismiss", "Close"),
        # A modal screen hides the app's own bindings.
        Binding("q", "app.quit", "Quit"),
    ]

    def compose(self) -> ComposeResult:
        table = Table.grid(padding=(0, 3))
        for keys, action in SHORTCUTS:
            table.add_row(Text(keys, style=ACCENT), action)
        with Vertical(id="help") as dialog:
            dialog.border_title = "Keyboard shortcuts"
            yield Static(table)
            yield Static(Text("\nDIRTY* means the repository has untracked files.", style=MUTED))
