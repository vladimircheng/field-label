from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPixmap, QPolygonF
from PyQt6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
)

from .canvas import pen

STYLE = """
QWidget{background:#151e26;color:#e3eced;font-family:"Microsoft YaHei UI";font-size:13px}
QMainWindow{background:#0e171d}
QFrame#top{background:#121c24;border-bottom:1px solid #31404a}
QFrame#bar{background:#19252e;border-bottom:1px solid #36414b}
QFrame#bottom{background:#101922;border-top:1px solid #34434b}
QFrame#panel{background:#1c2832;border-left:1px solid #35444d}
QFrame#section{background:#1c2832;border-bottom:1px solid #34424c}
QLabel{background:transparent;border:none}
QLabel#brand{font-size:17px;font-weight:700;color:#fbffff}
QLabel#name{font-size:14px;font-weight:600}
QLabel#soft{color:#a8bcc8;font-size:12px}
QLabel#good{color:#7cd9b9;font-size:12px}
QLabel#focus{color:#ffe596;font-weight:600;font-size:14px}
QLabel#warn{color:#f4cb81;font-size:12px}
QPushButton,QComboBox,QLineEdit{background:#24323d;border:1px solid #3b4b58;border-radius:6px;padding:6px 9px;min-height:18px;selection-background-color:#39756a}
QComboBox{padding-right:16px}
QComboBox QAbstractItemView{background:#192630;selection-background-color:#356055;padding:4px;outline:none}
QPushButton:hover,QComboBox:hover{border-color:#7795a4;background:#2a3e4b}
QPushButton:checked{background:#1f493f;color:#a4f8cf;border-color:#498872}
QPushButton#primary{background:#8de6bc;border-color:#8de6bc;color:#112822;font-weight:600;padding:6px 14px}
QPushButton#primary:hover{background:#b6f5d5}
QPushButton#danger{color:#ffac9d}
QPushButton:disabled,QPushButton#danger:disabled,QPushButton#primary:disabled{color:#758998;background:#202c36;border-color:#34414b}
QPushButton#bare{background:transparent;border:1px solid #35454f}
QPushButton#bare:hover{background:#263743}
QProgressBar{background:#324551;height:5px;border:0;border-radius:2px}
QProgressBar::chunk{background:#77dbb1;border-radius:2px}
QScrollArea{border:none;background:#1c2832}
QScrollBar:vertical{background:#18242d;width:8px}
QScrollBar::handle:vertical{background:#455b67;border-radius:4px;min-height:18px}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0}
QToolTip{background:#172a34;color:#fff;border:1px solid #44645d;padding:6px}
QWidget#sheet{background:#1c2832}
QFrame#card{background:#1c2832;border:1px solid #344651;border-radius:10px}
QLabel#title{font-size:21px;font-weight:700;color:#f4faf9}
QLabel#tag{color:#97e8c2;font-weight:600;font-size:13px}
QPushButton#mode{font-size:16px;font-weight:600;min-height:35px;border-radius:8px}
QPushButton#mode:checked{background:#1f493f;color:#b0fedd;border-color:#58bd95}
QCheckBox{background:transparent;color:#bfd3db;spacing:7px}
QSpinBox{background:#24323d;border:1px solid #3b4b58;border-radius:6px;padding:6px}
QPlainTextEdit{background:#101a22;border:1px solid #3b4b58;border-radius:6px;padding:8px}
QPushButton#tool{min-height:25px}
QPushButton#tool:checked{background:#1f493f;color:#b0fedd;border-color:#58bd95}
QPushButton#muted{border:none;background:transparent;color:#9ed5c0}
QPushButton#muted:hover{color:#fff}
"""


def logo():
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#8de6bc"))
    p.drawRoundedRect(0, 0, 64, 64, 14, 14)
    p.setPen(pen("#11352c", 3.5))
    pts = [QPointF(x, y) for x, y in [(14, 20), (42, 12), (51, 36), (32, 51), (13, 43)]]
    p.drawPolygon(QPolygonF(pts))
    for q in pts:
        p.drawEllipse(q, 3, 3)
    p.end()
    return QIcon(pm)


def row(space=6):
    l = QHBoxLayout()
    l.setSpacing(space)
    return l


def label(s="", style="soft", wrap=False):
    w = QLabel(s)
    w.setObjectName(style)
    w.setWordWrap(wrap)
    if wrap:
        w.setMinimumWidth(50)
    return w


def button(s, func, tip="", style="", toggle=False):
    a = QPushButton(s)
    a.setObjectName(style)
    a.setToolTip(tip)
    a.setCheckable(toggle)
    a.setCursor(Qt.CursorShape.PointingHandCursor)
    a.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    a.clicked.connect(lambda checked=False: func())
    return a


def boxrow(parent, role, pad=10):
    a = QFrame()
    a.setObjectName(role)
    parent.addWidget(a)
    line = row(7)
    line.setContentsMargins(13, pad, 13, pad)
    a.setLayout(line)
    return line


def combo():
    c = QComboBox()
    c.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    c.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    c.setMinimumContentsLength(3)
    c.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
    return c
