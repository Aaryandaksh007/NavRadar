"""The main repository table."""

from pathlib import Path

from rich.text import Text
from textual import events
from textual.binding import Binding
from textual.widgets import DataTable

from navradar.cli import (
    GREEN,
    MUTED,
    RED,
    YELLOW,
    branch_label,
    format_age,
    format_size,
    status_label,
)
from navradar.models import RepoInfo

_STATUS_COLORS = {"CLEAN": GREEN, "BARE": MUTED, "ERROR": RED}
# Label, width and alignment. The width of None is filled with the free space.
_COLUMNS: tuple[tuple[str, int | None, bool], ...] = (
    ("", 2, False),  # health
    ("REPO", None, False),
    ("BRANCH", 16, False),
    ("STATUS", 10, False),
    ("↑↓", 7, True),
    ("SIZE", 9, True),
    ("LAST COMMIT", 11, True),
)
_MIN_REPO_WIDTH = 12


class RepoTable(DataTable[Text]):
    """Repositories, one per row, with vim-style navigation."""

    BINDINGS = [
        Binding("j", "cursor_down", "Down"),
        Binding("k", "cursor_up", "Up"),
        Binding("g,home", "first_row", "First", show=False),
        Binding("G,end", "last_row", "Last", show=False),
    ]

    def __init__(self) -> None:
        # "renderable" keeps the health and status colors in the selected row.
        super().__init__(cursor_type="row", cursor_foreground_priority="renderable")
        self._repos: list[RepoInfo] = []
        self._built_width = -1

    @property
    def selected_repo(self) -> RepoInfo | None:
        if 0 <= self.cursor_row < len(self._repos):
            return self._repos[self.cursor_row]
        return None

    def show_repos(self, repos: list[RepoInfo]) -> None:
        """Replace the rows, keeping the same repository selected if possible."""
        selected = self.selected_repo
        self._repos = repos
        self._rebuild(selected.path if selected is not None else None)

    def on_resize(self, event: events.Resize) -> None:
        # DataTable has no flexible columns, so they are rebuilt to fit.
        if self.scrollable_content_region.width != self._built_width:
            selected = self.selected_repo
            self._rebuild(selected.path if selected is not None else None)

    def _rebuild(self, selected: Path | None) -> None:
        self._built_width = self.scrollable_content_region.width
        padding = 2 * self.cell_padding * len(_COLUMNS)
        fixed = sum(width for _, width, _ in _COLUMNS if width is not None)
        repo_width = max(_MIN_REPO_WIDTH, self._built_width - fixed - padding)

        self.clear(columns=True)
        for label, width, right in _COLUMNS:
            self.add_column(
                Text(label, justify="right" if right else "left"),
                width=repo_width if width is None else width,
            )
        cursor = 0
        for index, repo in enumerate(self._repos):
            self.add_row(*_cells(repo), key=str(repo.path))
            if repo.path == selected:
                cursor = index
        self.move_cursor(row=cursor)

    def action_first_row(self) -> None:
        self.move_cursor(row=0)

    def action_last_row(self) -> None:
        self.move_cursor(row=self.row_count - 1)


def _cells(repo: RepoInfo) -> list[Text]:
    score = repo.health.score
    status = status_label(repo)
    git = repo.git
    tracking = (
        Text(f"↑{git.ahead} ↓{git.behind}", justify="right")
        if git.ahead or git.behind
        else Text("·", style=MUTED, justify="right")
    )
    return [
        Text("●", style=GREEN if score == 100 else YELLOW if score >= 50 else RED),
        Text(repo.name, no_wrap=True, overflow="ellipsis"),
        Text(branch_label(repo), no_wrap=True, overflow="ellipsis"),
        Text(status, style=_STATUS_COLORS.get(status, YELLOW)),
        tracking,
        Text(format_size(repo.disk.total_bytes), justify="right"),
        Text(format_age(git.last_commit_at), justify="right"),
    ]
