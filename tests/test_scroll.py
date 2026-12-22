"""How the window's pages follow the mouse wheel and touchpad (gui.WheelScroll)."""

import os
import sys

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("QT_QPA_PLATFORM") and sys.platform != "win32", reason="needs Qt")


@pytest.fixture
def area():
    pytest.importorskip("qfluentwidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QWidget
    from qfluentwidgets import SmoothScrollArea

    from farmbot import gui

    app = gui.create_app()
    scroll = SmoothScrollArea()
    scroll.wheel = gui.WheelScroll(scroll)
    body = QWidget()
    body.setFixedSize(400, 3000)
    scroll.setWidget(body)
    scroll.resize(420, 500)
    scroll.show()
    app.processEvents()
    yield scroll
    scroll.close()


def _wheel(area, turned=0, pixels=0):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication

    view = area.viewport()
    at = QPointF(view.width() / 2, view.height() / 2)
    event = QWheelEvent(at, view.mapToGlobal(at), QPoint(0, pixels), QPoint(0, turned), Qt.NoButton,
                        Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(view, event)
    return event.isAccepted()


def _settle(area):
    """Until the glide is done (however busy the computer: the tests run side by side)."""
    from PySide6.QtCore import QAbstractAnimation, QElapsedTimer
    from PySide6.QtWidgets import QApplication

    waited = QElapsedTimer()
    waited.start()
    while area.wheel.glide.state() == QAbstractAnimation.Running and waited.elapsed() < 5000:
        QApplication.processEvents()


def test_a_notch_goes_windows_lines_and_settles_quickly(area):
    from farmbot import gui

    bar = area.verticalScrollBar()
    _wheel(area, turned=-120)
    _settle(area)
    assert bar.value() == round(gui.WheelScroll.notch(bar.pageStep()))
    _wheel(area, turned=120)
    _settle(area)
    assert bar.value() == 0


def test_a_notch_goes_on_from_where_the_page_is_after_the_window_moved_it(area):
    bar = area.verticalScrollBar()
    _wheel(area, turned=-120)
    _settle(area)
    bar.setValue(600)  # (a card scrolled into view, Tab, the battle view)
    _wheel(area, turned=-120)
    _settle(area)
    assert 600 < bar.value() < 800  # Fluent's went back to where it last aimed: 240


def test_quick_notches_add_up(area):
    from farmbot import gui

    bar = area.verticalScrollBar()
    for _ in range(4):
        _wheel(area, turned=-120)
    _settle(area)
    assert bar.value() == round(4 * gui.WheelScroll.notch(bar.pageStep()))


def test_a_touchpad_is_followed_step_by_step(area):
    bar = area.verticalScrollBar()
    _wheel(area, pixels=-37)
    assert bar.value() == 37  # at once, no glide
    _wheel(area, turned=-30)  # (a touchpad that tells angles: a quarter notch)
    assert bar.value() > 37


def test_at_its_end_the_wheel_goes_to_what_is_around_it(area):
    assert not _wheel(area, turned=120)  # at the top already: not taken
    assert area.verticalScrollBar().value() == 0
