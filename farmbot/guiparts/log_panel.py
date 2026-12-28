"""The window's log: its lines, the links in them, and how it's watched."""

from __future__ import annotations

import logging
import queue
from html import escape
from typing import Callable

from PySide6.QtCore import QEvent, QObject, Qt

from farmbot import diag
from farmbot.look import ACCENT


class _OneLineFormatter(logging.Formatter):
    """A record's line, without the traceback farmbot.log gets: the window
    shows what happened, the file how."""

    def format(self, record: logging.LogRecord) -> str:
        saved = record.exc_info, record.exc_text, record.stack_info
        record.exc_info = record.exc_text = record.stack_info = None
        try:
            return super().format(record)
        finally:
            record.exc_info, record.exc_text, record.stack_info = saved


class _QueueLogHandler(logging.Handler):
    """A window's log: its farm's lines (farm 1's window also shows the lines
    of no farm in particular)."""

    def __init__(self, events: queue.Queue, farm: int = 1):
        super().__init__()
        self.events = events
        self.farm = farm
        self.setFormatter(_OneLineFormatter("%(asctime)s  %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        if getattr(record, "file_only", False):  # details for farmbot.log, not the window
            return
        if (getattr(record, "farm", 0) or 1) != self.farm:  # another farm's
            return
        self.events.put(("log", (record.levelno, self.format(record), getattr(record, diag.SETTING_LINKS, ()))))


WATCH_MARGIN = 12  # px left above the panel scrolled to the top on Start
WATCH_HOLD_MS = 40  # drawing paused while the page settles after the status panel changes size
LOG_MIN = 80  # the step-by-step log's least height (on Start it grows to fill the window)
LOG_LINES = 5000  # lines the window's log keeps (the oldest go; the log files keep them all)


class _Watcher(QObject):
    """Calls ``callback`` when a watched widget gets one of ``kinds`` of event."""

    def __init__(self, parent: QObject, kinds: tuple, callback) -> None:
        super().__init__(parent)
        self.kinds, self.callback = kinds, callback

    def eventFilter(self, obj, event) -> bool:
        if event.type() in self.kinds:
            self.callback()
        return False


SETTING_HREF = "setting:"  # a link in the log to a setting: "setting:attack.no_loot_seconds"


def linked_log_line(line: str, links=()) -> str:
    """``line`` as HTML, each setting's title in it (``links``: (title,
    config path) each, see :func:`diag.links`) a link to that setting, the
    first time it's written."""
    spans = []
    for title, path in links:
        at = line.find(title)
        if at >= 0 and not any(at < end and start < at + len(title) for start, end, _ in spans):
            spans.append((at, at + len(title), path))
    out, done = [], 0
    for start, end, path in sorted(spans):
        out.append(escape(line[done:start]))
        out.append(f'<a href="{SETTING_HREF}{escape(path)}" style="color:{ACCENT}; text-decoration: underline;">'
                   f'{escape(line[start:end])}</a>')
        done = end
    out.append(escape(line[done:]))
    return "".join(out)


class _LogLinks(QObject):
    """The log's setting links: a pointing hand over one, and a click (not
    the end of a text selection) opens its setting with ``go``."""

    def __init__(self, view: QPlainTextEdit, go: Callable[[str], None]) -> None:
        super().__init__(view)
        self.view, self.go = view, go
        view.viewport().setMouseTracking(True)
        view.viewport().installEventFilter(self)

    def _href(self, event) -> str:
        href = self.view.anchorAt(event.position().toPoint())
        return href[len(SETTING_HREF):] if href.startswith(SETTING_HREF) else ""

    def eventFilter(self, obj, event) -> bool:
        kind = event.type()
        if kind == QEvent.MouseMove:
            obj.setCursor(Qt.PointingHandCursor if self._href(event) else Qt.IBeamCursor)
        elif kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            path = self._href(event)
            if path and not self.view.textCursor().hasSelection():
                self.go(path)
                return True
        return False
