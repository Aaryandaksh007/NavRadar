"""The NavRadar Textual application."""

from pathlib import Path

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.message import Message
from textual.screen import Screen
from textual.theme import Theme
from textual.widgets import Footer, Static
from textual.worker import get_current_worker

from navradar.cli import (
    ACCENT,
    BACKGROUND,
    BORDER,
    FOREGROUND,
    GREEN,
    MUTED,
    RED,
    YELLOW,
    SortField,
    sort_repos,
)
from navradar.config import NavRadarConfig
from navradar.models import ScanSummary
from navradar.scanner import scan_workspace
from navradar.tui.screens.help_modal import HelpModal
from navradar.tui.widgets.detail_panel import DetailPanel
from navradar.tui.widgets.filter_bar import FilterBar, FilterMode
from navradar.tui.widgets.header_bar import HeaderBar
from navradar.tui.widgets.repo_table import RepoTable

THEME = Theme(
    name="navradar",
    primary=ACCENT,
    accent=ACCENT,
    success=GREEN,
    warning=YELLOW,
    error=RED,
    foreground=FOREGROUND,
    background=BACKGROUND,
    surface=BACKGROUND,
    panel=BACKGROUND,
    variables={
        "border": BORDER,
        "text-muted": MUTED,
        "footer-key-foreground": ACCENT,
        "footer-description-foreground": MUTED,
    },
)


class ScanProgressed(Message):
    def __init__(self, done: int, total: int) -> None:
        super().__init__()
        self.done = done
        self.total = total


class ScanFinished(Message):
    def __init__(self, summary: ScanSummary) -> None:
        super().__init__()
        self.summary = summary


class _ScanCancelled(Exception):
    """Raised inside a running scan to abandon it."""


class NavRadarApp(App[None]):
    TITLE = "NavRadar"
    CSS_PATH = "styles.tcss"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [
        Binding("slash", "search", "Search", key_display="/"),
        Binding("f", "cycle_filter", "Filter"),
        Binding("a", "set_filter('all')", "All", show=False),
        Binding("d", "set_filter('dirty')", "Dirty", show=False),
        Binding("u", "set_filter('unhealthy')", "Unhealthy", show=False),
        Binding("h", "set_filter('heavy')", "Heavy", show=False),
        Binding("s", "cycle_sort", "Sort"),
        Binding("S", "toggle_sort_direction", "Reverse", key_display="S"),
        Binding("r", "rescan", "Rescan"),
        Binding("question_mark", "help", "Help", key_display="?"),
        Binding("q", "quit", "Quit"),
        # Textual's own ctrl+c binding only shows a hint on how to quit.
        Binding("ctrl+c", "quit", "Quit", show=False, priority=True),
    ]

    def __init__(self, roots: list[Path], config: NavRadarConfig, use_cache: bool = True) -> None:
        super().__init__()
        self._roots = roots
        self._config = config
        self._use_cache = use_cache
        self._scanning = False
        self._sort_field = SortField(config.ui.default_sort)
        self._sort_descending = config.ui.sort_descending
        self.summary: ScanSummary | None = None

    def compose(self) -> ComposeResult:
        yield HeaderBar()
        yield FilterBar(self._config.storage.heavy_threshold_mb)
        yield Static("Scanning...", id="message")
        with Horizontal():
            yield RepoTable()
            yield DetailPanel()
        yield Footer()

    def on_mount(self) -> None:
        self.register_theme(THEME)
        self.theme = THEME.name
        self._main.query_one(RepoTable).focus()
        self._main.query_one(DetailPanel).display = self._config.ui.show_detail_panel
        self._main.query_one(DetailPanel).show_repo(None)
        self._show_sort_order()
        self._start_scan(self._use_cache)

    @property
    def _main(self) -> Screen[object]:
        """The dashboard screen, even while the help is open on top of it."""
        return self.screen_stack[0]

    def _start_scan(self, use_cache: bool) -> None:
        self._scanning = True
        self._scan(use_cache)

    @work(thread=True, exclusive=True)
    def _scan(self, use_cache: bool) -> None:
        worker = get_current_worker()

        def on_progress(done: int, total: int) -> None:
            # Without this, quitting would wait for the whole scan to finish.
            if worker.is_cancelled:
                raise _ScanCancelled
            self.post_message(ScanProgressed(done, total))

        try:
            summary = scan_workspace(
                self._roots, self._config, use_cache=use_cache, on_progress=on_progress
            )
        except _ScanCancelled:
            return
        if not worker.is_cancelled:
            self.post_message(ScanFinished(summary))

    def on_scan_progressed(self, message: ScanProgressed) -> None:
        self._main.query_one(HeaderBar).show_progress(message.done, message.total)

    def on_scan_finished(self, message: ScanFinished) -> None:
        self._scanning = False
        self.summary = message.summary
        self._main.query_one(HeaderBar).show_summary(message.summary)
        self._refresh_table()

    def on_filter_bar_changed(self) -> None:
        self._refresh_table()

    def on_search_input_left(self) -> None:
        self._main.query_one(RepoTable).focus()

    def on_data_table_row_highlighted(self) -> None:
        self._show_details()

    def _show_details(self) -> None:
        self._main.query_one(DetailPanel).show_repo(self._main.query_one(RepoTable).selected_repo)

    def action_toggle_detail(self) -> None:
        panel = self._main.query_one(DetailPanel)
        panel.display = not panel.display

    def action_rescan(self) -> None:
        # The current results stay on screen until the new ones are complete.
        if not self._scanning:
            self._start_scan(use_cache=False)

    def action_help(self) -> None:
        self.push_screen(HelpModal())

    def action_search(self) -> None:
        self._main.query_one(FilterBar).focus_search()

    def action_cycle_filter(self) -> None:
        self._main.query_one(FilterBar).cycle_mode()

    def action_set_filter(self, mode: str) -> None:
        self._main.query_one(FilterBar).set_mode(FilterMode(mode))

    def action_cycle_sort(self) -> None:
        fields = list(SortField)
        self._sort_field = fields[(fields.index(self._sort_field) + 1) % len(fields)]
        self._refresh_table()

    def action_toggle_sort_direction(self) -> None:
        self._sort_descending = not self._sort_descending
        self._refresh_table()

    def _refresh_table(self) -> None:
        self._show_sort_order()
        if self.summary is None:
            return
        visible = self._main.query_one(FilterBar).apply(self.summary.repos)
        self._main.query_one(RepoTable).show_repos(
            sort_repos(visible, self._sort_field, self._sort_descending)
        )
        # Covers changes that do not move the cursor, such as an empty result.
        self._show_details()
        message = self._main.query_one("#message", Static)
        message.display = not visible
        message.update(
            "No repositories match the filter."
            if self.summary.repos
            else "No Git repositories found."
        )

    def _show_sort_order(self) -> None:
        arrow = "▼" if self._sort_descending else "▲"
        self._main.query_one(RepoTable).border_subtitle = f"sort: {self._sort_field} {arrow}"
