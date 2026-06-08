from __future__ import annotations

import os


def _import_pyqt6() -> None:
    global QAction, QApplication, QCheckBox, QColor, QDialog, QDialogButtonBox, QEvent
    global QFormLayout, QFrame, QHBoxLayout, QIcon, QLabel, QLineEdit, QLinearGradient
    global QMenu, QMessageBox, QObject, QPainter, QPoint, QPixmap, QProgressBar, QPushButton
    global QSize, QSizePolicy, QSystemTrayIcon, QTimer, Qt, QUrl, QVBoxLayout, QWebChannel, QWebEngineScript
    global QWebEngineProfile, QWebEngineView, QWidget, pyqtSignal, pyqtSlot

    from PyQt6.QtCore import QEvent, QObject, QPoint, QSize, Qt, QTimer, QUrl, pyqtSignal, pyqtSlot
    from PyQt6.QtGui import QAction, QColor, QIcon, QLinearGradient, QPainter, QPixmap
    from PyQt6.QtWebChannel import QWebChannel
    from PyQt6.QtWebEngineCore import QWebEngineProfile, QWebEngineScript
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWidgets import (
        QApplication,
        QCheckBox,
        QDialog,
        QDialogButtonBox,
        QFormLayout,
        QFrame,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMenu,
        QMessageBox,
        QProgressBar,
        QPushButton,
        QSizePolicy,
        QSystemTrayIcon,
        QVBoxLayout,
        QWidget,
    )


def _configure_pyqt6() -> None:
    global QT_API, QT_ALIGN_CENTER, QT_ALIGN_RIGHT, QT_LEFT_BUTTON, QT_NO_PEN
    global QT_POINTING_HAND_CURSOR, QT_FRAMELESS_HINT, QT_STAYS_ON_TOP_HINT, QT_TOOL_HINT
    global QT_WA_TRANSLUCENT_BACKGROUND, QT_WA_NO_SYSTEM_BACKGROUND, QT_NO_CONTEXT_MENU
    global QT_TRANSPARENT, TRAY_TRIGGER, TRAY_DOUBLE_CLICK, TRAY_INFO, TRAY_WARNING
    global SCRIPT_DOCUMENT_CREATION, SCRIPT_MAIN_WORLD, DIALOG_ACCEPTED
    global EVENT_MOUSE_PRESS, EVENT_MOUSE_MOVE, EVENT_MOUSE_RELEASE, EVENT_CONTEXT_MENU
    global event_global_pos, exec_menu, dialog_exec
    QT_API = "pyqt6"
    QT_ALIGN_CENTER = Qt.AlignmentFlag.AlignCenter
    QT_ALIGN_RIGHT = Qt.AlignmentFlag.AlignRight
    QT_LEFT_BUTTON = Qt.MouseButton.LeftButton
    QT_NO_PEN = Qt.PenStyle.NoPen
    QT_POINTING_HAND_CURSOR = Qt.CursorShape.PointingHandCursor
    QT_FRAMELESS_HINT = Qt.WindowType.FramelessWindowHint
    QT_STAYS_ON_TOP_HINT = Qt.WindowType.WindowStaysOnTopHint
    QT_TOOL_HINT = Qt.WindowType.Tool
    QT_WA_TRANSLUCENT_BACKGROUND = Qt.WidgetAttribute.WA_TranslucentBackground
    QT_WA_NO_SYSTEM_BACKGROUND = Qt.WidgetAttribute.WA_NoSystemBackground
    QT_NO_CONTEXT_MENU = Qt.ContextMenuPolicy.NoContextMenu
    QT_TRANSPARENT = Qt.GlobalColor.transparent
    TRAY_TRIGGER = QSystemTrayIcon.ActivationReason.Trigger
    TRAY_DOUBLE_CLICK = QSystemTrayIcon.ActivationReason.DoubleClick
    TRAY_INFO = QSystemTrayIcon.MessageIcon.Information
    TRAY_WARNING = QSystemTrayIcon.MessageIcon.Warning
    SCRIPT_DOCUMENT_CREATION = QWebEngineScript.InjectionPoint.DocumentCreation
    SCRIPT_MAIN_WORLD = QWebEngineScript.ScriptWorldId.MainWorld
    DIALOG_ACCEPTED = QDialog.DialogCode.Accepted
    EVENT_MOUSE_PRESS = QEvent.Type.MouseButtonPress
    EVENT_MOUSE_MOVE = QEvent.Type.MouseMove
    EVENT_MOUSE_RELEASE = QEvent.Type.MouseButtonRelease
    EVENT_CONTEXT_MENU = QEvent.Type.ContextMenu

    def event_global_pos(event) -> QPoint:
        return event.globalPosition().toPoint()

    def exec_menu(menu: QMenu, pos: QPoint):
        return menu.exec(pos)

    def dialog_exec(dialog: QDialog) -> int:
        return dialog.exec()

def _import_pyqt5() -> None:
    global QAction, QApplication, QCheckBox, QColor, QDialog, QDialogButtonBox, QEvent
    global QFormLayout, QFrame, QHBoxLayout, QIcon, QLabel, QLineEdit, QLinearGradient
    global QMenu, QMessageBox, QObject, QPainter, QPoint, QPixmap, QProgressBar, QPushButton
    global QSize, QSizePolicy, QSystemTrayIcon, QTimer, Qt, QUrl, QVBoxLayout, QWebChannel, QWebEngineScript
    global QWebEngineProfile, QWebEngineView, QWidget, pyqtSignal, pyqtSlot

    from PyQt5.QtCore import QEvent, QObject, QPoint, QSize, Qt, QTimer, QUrl, pyqtSignal, pyqtSlot
    from PyQt5.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPixmap
    from PyQt5.QtWebChannel import QWebChannel
    from PyQt5.QtWebEngineWidgets import QWebEngineProfile, QWebEngineScript, QWebEngineView
    from PyQt5.QtWidgets import (
        QAction,
        QApplication,
        QCheckBox,
        QDialog,
        QDialogButtonBox,
        QFormLayout,
        QFrame,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMenu,
        QMessageBox,
        QProgressBar,
        QPushButton,
        QSizePolicy,
        QSystemTrayIcon,
        QVBoxLayout,
        QWidget,
    )


def _configure_pyqt5() -> None:
    global QT_API, QT_ALIGN_CENTER, QT_ALIGN_RIGHT, QT_LEFT_BUTTON, QT_NO_PEN
    global QT_POINTING_HAND_CURSOR, QT_FRAMELESS_HINT, QT_STAYS_ON_TOP_HINT, QT_TOOL_HINT
    global QT_WA_TRANSLUCENT_BACKGROUND, QT_WA_NO_SYSTEM_BACKGROUND, QT_NO_CONTEXT_MENU
    global QT_TRANSPARENT, TRAY_TRIGGER, TRAY_DOUBLE_CLICK, TRAY_INFO, TRAY_WARNING
    global SCRIPT_DOCUMENT_CREATION, SCRIPT_MAIN_WORLD, DIALOG_ACCEPTED
    global EVENT_MOUSE_PRESS, EVENT_MOUSE_MOVE, EVENT_MOUSE_RELEASE, EVENT_CONTEXT_MENU
    global event_global_pos, exec_menu, dialog_exec
    QT_API = "pyqt5"
    QT_ALIGN_CENTER = Qt.AlignCenter
    QT_ALIGN_RIGHT = Qt.AlignRight
    QT_LEFT_BUTTON = Qt.LeftButton
    QT_NO_PEN = Qt.NoPen
    QT_POINTING_HAND_CURSOR = Qt.PointingHandCursor
    QT_FRAMELESS_HINT = Qt.FramelessWindowHint
    QT_STAYS_ON_TOP_HINT = Qt.WindowStaysOnTopHint
    QT_TOOL_HINT = Qt.Tool
    QT_WA_TRANSLUCENT_BACKGROUND = Qt.WA_TranslucentBackground
    QT_WA_NO_SYSTEM_BACKGROUND = Qt.WA_NoSystemBackground
    QT_NO_CONTEXT_MENU = Qt.NoContextMenu
    QT_TRANSPARENT = Qt.transparent
    TRAY_TRIGGER = QSystemTrayIcon.Trigger
    TRAY_DOUBLE_CLICK = QSystemTrayIcon.DoubleClick
    TRAY_INFO = QSystemTrayIcon.Information
    TRAY_WARNING = QSystemTrayIcon.Warning
    SCRIPT_DOCUMENT_CREATION = QWebEngineScript.DocumentCreation
    SCRIPT_MAIN_WORLD = QWebEngineScript.MainWorld
    DIALOG_ACCEPTED = QDialog.Accepted
    EVENT_MOUSE_PRESS = QEvent.MouseButtonPress
    EVENT_MOUSE_MOVE = QEvent.MouseMove
    EVENT_MOUSE_RELEASE = QEvent.MouseButtonRelease
    EVENT_CONTEXT_MENU = QEvent.ContextMenu

    def event_global_pos(event) -> QPoint:
        return event.globalPos()

    def exec_menu(menu: QMenu, pos: QPoint):
        return menu.exec_(pos)

    def dialog_exec(dialog: QDialog) -> int:
        return dialog.exec_()


_preferred_api = os.getenv("MCP_QT_API", "").strip().lower()

if _preferred_api == "pyqt5":
    _import_pyqt5()
    _configure_pyqt5()
else:
    try:
        _import_pyqt6()
        _configure_pyqt6()
    except ImportError:
        _import_pyqt5()
        _configure_pyqt5()
