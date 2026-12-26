"""Temporal annotation viewer, derived from the manual X-AnyLabeling Canvas and Shape tools."""

import math

import cv2
import numpy as np
from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PyQt6.QtWidgets import QSizePolicy, QWidget
from shapely import affinity
from shapely.geometry import MultiPolygon, Polygon
from shapely.ops import unary_union

from anylabeling.views.labeling.shape import Shape
from anylabeling.views.labeling.widgets.canvas import Canvas

from .project import polys

B = Qt.MouseButton
K = Qt.KeyboardModifier
CUR = Qt.CursorShape
NONE = Qt.BrushStyle.NoBrush


def pen(c, w=1, dash=False):
    a = QPen(QColor(c))
    a.setWidthF(w)
    a.setCosmetic(True)
    a.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    a.setCapStyle(Qt.PenCapStyle.RoundCap)
    if dash:
        a.setStyle(Qt.PenStyle.DashLine)
    return a


def to_shape(coords, key):
    a = Shape(label="target", shape_type="polygon", group_id=key)
    a.points = [QPointF(x, y) for x, y in coords]
    a.close()
    return a


def outline(g):
    path = QPainterPath()
    for poly in polys(g):
        for ring in (poly.exterior, *poly.interiors):
            path.addPolygon(QPolygonF([QPointF(x, y) for x, y in ring.coords]))
            path.closeSubpath()
    return path


class EditRing:
    """Only adjacent edges are replaced. Keep every untouched pixel corner."""

    def __init__(self, coords, ident, ip, ir, exact):
        self.raw = list(coords)[:-1]
        self.ip, self.ir = ip, ir
        self.indices = list(range(len(self.raw)))
        if not exact and len(self.raw) > 5:
            pts = np.asarray(self.raw, dtype=np.float32)
            simple = cv2.approxPolyDP(pts, 0.94, True).reshape(-1, 2)
            selected = {tuple(a) for a in simple}

            # Also retain manually inserted, non-grid or collinear points.
            def retained(i):
                x, y = self.raw[i]
                a, b = self.raw[i - 1]
                c, d = self.raw[(i + 1) % len(self.raw)]
                return x % 1 != 0 or y % 1 != 0 or abs((x - a) * (d - y) - (y - b) * (c - x)) < 1e-9

            ix = [i for i, v in enumerate(pts) if tuple(v) in selected or retained(i)]
            if len(ix) >= 3:
                self.indices = ix
        self.shape = to_shape([self.raw[i] for i in self.indices], ident)

    def remodel(self, g, idx, how):
        # idx is the next vertex for an edge insertion.
        inds = self.indices
        left = inds[idx - 1]
        right = inds[(idx + (0 if how == "insert" else 1)) % len(inds)]
        if how == "remove" and len(inds) <= 3:
            raise ValueError("至少保留三个顶点。需要抹掉一整块时请用扣除或删除。")
        mid = [] if how == "remove" else [(self.shape[idx].x(), self.shape[idx].y())]
        keep = self.raw[right : left + 1] if right <= left else self.raw[right:] + self.raw[: left + 1]
        ring = keep + mid
        parts = polys(g)
        poly = parts[self.ip]
        allrings = [list(v.coords)[:-1] for v in (poly.exterior, *poly.interiors)]
        allrings[self.ir] = ring
        parts[self.ip] = Polygon(allrings[0], allrings[1:])
        return parts[0] if len(parts) == 1 else MultiPolygon(parts)


class PairCanvas(Canvas):
    changed = pyqtSignal()
    info = pyqtSignal(str)
    picked = pyqtSignal(int)
    zoomed = pyqtSignal(float)
    at = pyqtSignal(str)
    tool_changed = pyqtSignal(str)

    def __init__(self, parent):
        super().__init__(parent=parent, epsilon=8, num_backups=1, double_click_edit_label=False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.project = self.bank = None
        self.cx = self.cy = 0.0
        self.z = 1.0
        self.view_mode = "split"
        self.date = 1
        self.kind = "auto"
        self.swipe = 0.5
        self.labels = True
        self.fill_overlay = False
        self.exact = True
        self.show_diff = False
        self.delta = None
        self.ident = 0
        self.rings = []
        self.paths = {}
        self.gesture = None
        self.ghost = None
        self.hover = None
        self.pointer = None
        self.tool = "edit"
        self.draft = Shape(label="target", shape_type="polygon")
        self.blink = QTimer(self)
        self.blink.setInterval(690)
        self.blink.timeout.connect(self.flash)

    def enterEvent(self, event):
        self.setCursor(CUR.ArrowCursor)

    def leaveEvent(self, event):
        if not self.gesture:
            self.pointer = None
            self.hover = None
            self.update()

    def focusOutEvent(self, event):
        QWidget.focusOutEvent(self, event)

    def sizeHint(self):
        return QSize(1000, 730)

    def minimumSizeHint(self):
        return QSize(360, 260)

    def keyPressEvent(self, event):
        event.ignore()

    def keyReleaseEvent(self, event):
        event.ignore()

    def out_off_pixmap(self, p):
        return not (0 <= p.x() <= self.project.w and 0 <= p.y() <= self.project.h)

    def attach(self, bank):
        self.bank = bank
        bank.updated.connect(self.update)
        bank.failed.connect(self.info)

    def activate(self, scene, index, ref, dates):
        self.project = scene.layers[index]
        self.reference = scene.layers[ref] if ref is not None else None
        self.ref_paths = (
            {k: (r.geom, outline(r.geom)) for k, r in self.reference.regions.items()}
            if self.reference
            else {}
        )
        self.source_indexes = [index, ref]
        self.dates = dates
        self.date = 1
        self.pointer = None
        self.ident = 0
        self.paths.clear()
        self.set_tool("new")
        self.cache()
        self.select(0)

    def differences(self):
        self.delta = None
        if self.show_diff and self.reference and self.reference.ready and self.project.ready:
            a, b = [
                unary_union([r.geom for r in layer.regions.values()])
                for layer in [self.project, self.reference]
            ]
            self.delta = outline(a.symmetric_difference(b))
        self.update()

    def cache(self):
        self.paths = {
            k: (
                self.paths[k] if k in self.paths and self.paths[k][0] is r.geom else (r.geom, outline(r.geom))
            )
            for k, r in self.project.regions.items()
        }
        self.differences()

    def rebuild(self):
        self.rings = []
        r = self.project.regions.get(self.ident)
        if r:
            for ip, poly in enumerate(polys(r.geom)):
                for ir, ring in enumerate((poly.exterior, *poly.interiors)):
                    self.rings.append(EditRing(ring.coords, self.ident, ip, ir, self.exact))
        self.shapes = [ring.shape for ring in self.rings]
        self.selected_shapes = self.shapes[:]
        self.select_shapes(self.selected_shapes)
        self.hover = None
        self.update()

    def select(self, i):
        self.ident = i if i in self.project.regions else 0
        self.rebuild()
        self.picked.emit(self.ident)

    def refresh(self, i):
        self.cache()
        self.select(i)
        self.changed.emit()

    def set_tool(self, name):
        if name in ("plus", "minus") and (not self.ident):
            self.info.emit("先点选一个轮廓，再补入或扣除局部。")
            return
        self.gesture = self.ghost = self.hover = None
        self.tool = name
        self.mode = self.EDIT if name == "edit" else self.CREATE
        self.draft = Shape(label="target", shape_type="polygon")
        self.current = self.draft if name != "edit" else None
        self.tool_changed.emit(name)
        self.setCursor(CUR.ArrowCursor if name == "edit" else CUR.CrossCursor)
        self.update()

    def flash(self):
        self.date = 3 - self.date
        self.update()

    def set_view(self, mode):
        self.blink.stop()
        self.date = 1
        self.view_mode = mode
        if mode == "blink":
            self.blink.start()
        self.update()

    def pane_width(self):
        return self.width() / (2 if self.view_mode == "split" else 1)

    def world(self, p):
        w = self.pane_width()
        u = p.x() - (w if self.view_mode == "split" and p.x() >= w else 0)
        return QPointF(self.cx + (u - w / 2) / self.z, self.cy + (p.y() - self.height() / 2) / self.z)

    def screen(self, x, y, side=0):
        w = self.pane_width()
        return QPointF((x - self.cx) * self.z + w * (side + 0.5), (y - self.cy) * self.z + self.height() / 2)

    def frame(self, x, y, width, height=None):
        self.pointer = None
        self.cx, self.cy = x, y
        self.z = max(
            0.00001,
            min(45.0, min(self.pane_width() / max(1, width), self.height() / max(1, height or width))),
        )
        self.zoomed.emit(self.z)
        self.update()

    def magnify(self, factor, p=None):
        if self.gesture and self.gesture[0] != "pan":
            return
        if p is not None:
            q = self.world(p)
        self.z = min(70, max(0.00001, self.z * factor))
        if p is not None:
            d = q - self.world(p)
            self.cx += d.x()
            self.cy += d.y()
        self.zoomed.emit(self.z)
        self.update()

    def wheelEvent(self, e):
        d = e.angleDelta().y() or e.pixelDelta().y()
        self.magnify(1.22 ** (max(-4, min(4, d / 120))), e.position())
        e.accept()

    def _badge(self, p, x, y, text, fg="#eefaf7", bg="#dd101d26"):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(bg))
        a = QRectF(x, y, p.fontMetrics().horizontalAdvance(text) + 24, 30)
        p.drawRoundedRect(a, 6, 6)
        p.setPen(QColor(fg))
        p.drawText(a, Qt.AlignmentFlag.AlignCenter, text)

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.fillRect(self.rect(), QColor("#141c24"))
            if not self.bank:
                return
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            width = self.pane_width()
            h = self.height()
            v = self.view_mode
            if v == "split":
                self.render_scene(p, 1, 0, width, 0, width)
                self.render_scene(p, 2, width, width, width, width)
            elif v == "swipe":
                m = self.swipe * width
                self.render_scene(p, 1, 0, width, 0, m)
                self.render_scene(p, 2, 0, width, m, width - m)
            else:
                self.render_scene(p, 1 if v == "t1" else 2 if v == "t2" else self.date, 0, width, 0, width)
            p.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold))
            if v in ("split", "swipe"):
                m = width if v == "split" else width * self.swipe
                p.setPen(pen("#c0d2d7", 1.6))
                p.drawLine(QPointF(m, 0), QPointF(m, h))
                if v == "swipe":
                    self._badge(p, m - 22, h / 2 - 15, " ↔ ")
            for idx, image in enumerate(self.dates):
                if (
                    v in ("split", "swipe")
                    or (v == "blink" and self.date == idx + 1)
                    or v == "t" + str(idx + 1)
                ):
                    text = ("编辑   " if idx == 0 else "对照   ") + image
                    text = p.fontMetrics().elidedText(
                        text, Qt.TextElideMode.ElideRight, max(72, self.width() // 2 - 60)
                    )
                    x = (
                        14
                        if idx == 0 or v not in ("split", "swipe")
                        else self.width() - 38 - p.fontMetrics().horizontalAdvance(text)
                    )
                    self._badge(p, x, 13, text, "#9cf4c8" if idx == 0 else "#a6dfff")
            if self.tool != "edit":
                self._badge(
                    p,
                    14,
                    h - 45,
                    dict(new="绘制目标", plus="补入选中范围", minus="扣除选中范围")[self.tool]
                    + f"   ·   {len(self.draft.points)} 点    回车完成    Esc 取消",
                    "#ffda88",
                )
            elif not self.labels:
                self._badge(p, 14, h - 45, "原图   ·   H 显示标注")
            else:
                pixels = 100 / self.z
                base = 10 ** math.floor(math.log10(pixels))
                step = min((1, 2, 5, 10), key=lambda i: abs(i * base - pixels)) * base
                end = 28 + step * self.z
                self._badge(p, 14, h - 47, f"{step:g} px  " + ("   " if end > 120 else ""))
                for c, size in [("#1c2731", 4), ("#eff8f9", 2)]:
                    p.setPen(pen(c, size))
                    p.drawLine(QPointF(24, h - 14), QPointF(end - 4, h - 14))
        finally:
            p.end()

    def render_scene(self, p, date, x, width, clip, span):
        p.save()
        try:
            h = self.height()
            p.setClipRect(QRectF(clip, 0, span, h))
            p.translate(x + width * 0.5 - self.cx * self.z, h * 0.5 - self.cy * self.z)
            p.scale(self.z, self.z)
            view = QRectF(
                self.cx - width / (2 * self.z), self.cy - h / (2 * self.z), width / self.z, h / self.z
            )
            self.bank.paint(p, self.source_indexes[date - 1], self.kind, view, self.z)
            if self.labels:
                if self.delta is not None:
                    p.setPen(pen("#ff9c5e", 1.5))
                    p.setBrush(QColor("#66ff9652"))
                    p.drawPath(self.delta)
                paths = self.paths if date == 1 else self.ref_paths
                color = "#4affae" if date == 1 else "#77caff"
                for i, (_, path) in paths.items():
                    if (date == 1 and i == self.ident) or not view.intersects(path.boundingRect()):
                        continue
                    p.setPen(pen("#97101e25", 2.6 if self.z > 0.5 else 1.7))
                    p.setBrush(
                        QColor("#384cefa3" if date == 1 else "#385faaff") if self.fill_overlay else NONE
                    )
                    p.drawPath(path)
                    p.setBrush(NONE)
                    p.setPen(pen(color, 1.5))
                    p.drawPath(path)
                r = self.project.regions.get(self.ident) if date == 1 else None
                if r:
                    path = self.ghost if self.ghost is not None else self.paths[self.ident][1]
                    p.setPen(pen("#a70a201d", 3.6))
                    p.setBrush(QColor("#37ffe778" if self.fill_overlay else "#0effea91"))
                    p.drawPath(path)
                    p.setPen(pen("#ffe169", 1.9))
                    p.setBrush(NONE)
                    p.drawPath(path)
                    if self.tool == "edit" and self.ghost is None and self.z > 0.38:
                        for a in self.rings:
                            last = None
                            for idx, q in enumerate(a.shape.points):
                                if not view.contains(q):
                                    continue
                                hot = self.hover == ("move", a, idx)
                                if not hot and last is not None and (q - last).manhattanLength() * self.z < 7:
                                    continue
                                p.setBrush(QColor("#ff9b4e" if hot else "#ffed98"))
                                p.setPen(pen("#26323b", 1.3))
                                sz = (5.6 if hot else 3.3) / self.z
                                p.drawEllipse(q, sz, sz)
                                last = q
                    if self.ghost is not None and self.pointer:
                        p.setPen(pen("#15232c", 1.5))
                        p.setBrush(QColor("#fff4a6"))
                        p.drawEllipse(self.pointer, 4 / self.z, 4 / self.z)
            if date == 1 and self.tool != "edit" and self.draft.points:
                pts = self.draft.points + ([self.pointer] if self.pointer else [])
                p.setBrush(QColor("#45fc7d65" if self.tool == "minus" else "#3bffe586"))
                p.setPen(pen("#ff855b" if self.tool == "minus" else "#ffec74", 2))
                p.drawPolygon(QPolygonF(pts))
                p.setBrush(QColor("#fff4be"))
                for q in self.draft.points:
                    p.drawEllipse(q, 3 / self.z, 3 / self.z)
            if (
                date == 1
                and self.pointer
                and self.hover
                and self.hover[0] == "insert"
                and self.gesture is None
                and self.labels
            ):
                p.setPen(pen("#24323e", 1.1))
                p.setBrush(QColor("#f8ffff"))
                p.drawEllipse(self.pointer, 4.2 / self.z, 4.2 / self.z)
            if self.pointer and self.view_mode == "split" and self.gesture is None:
                q = self.pointer
                p.setPen(pen("#ddf1fcff", 1))
                for k in (-1, 1):
                    p.drawLine(q + QPointF(k * 7 / self.z, 0), q + QPointF(k * 15 / self.z, 0))
                    p.drawLine(q + QPointF(0, k * 7 / self.z), q + QPointF(0, k * 15 / self.z))
        finally:
            p.restore()

    def hit(self, q):
        def match():
            for i, r in self.project.regions.items():
                path = self.paths[i][1]
                if path.boundingRect().contains(q) and path.contains(q):
                    yield i

        return min(match(), key=lambda i: self.project.regions[i].geom.area, default=0)

    def near(self, q):
        if not self.ident or not self.labels or self.z <= 0.38:
            return None
        nearest = None
        best = 8 / self.z
        for a in self.rings:
            k = a.shape.nearest_vertex(q, best)
            if k is not None:
                best = math.hypot((q - a.shape[k]).x(), (q - a.shape[k]).y())
                nearest = ("move", a, k)
        if nearest:
            return nearest
        for a in self.rings:
            k = a.shape.nearest_edge(q, 5.5 / self.z)
            if k is not None:
                return ("insert", a, k)
        return None

    def commit_ring(self, obj, idx, how):
        self.ghost = None
        try:
            g = obj.remodel(self.project.regions[self.ident].geom, idx, how)
            self.project.update(self.ident, g)
            self.shape_moved.emit()
            self.refresh(self.ident)
        except Exception as e:
            self.rebuild()
            self.info.emit(str(e))

    def finish(self):
        if self.tool == "edit":
            return
        if len(self.draft.points) < 3:
            self.info.emit("请至少落三个点。")
            return
        try:
            g = Polygon([(a.x(), a.y()) for a in self.draft.points])
            i = self.project.stroke(g, self.tool, self.ident)
            self.draft.close()
            self.new_shape.emit()
            self.set_tool("new" if self.tool == "new" else "edit")
            self.refresh(i)
        except Exception as e:
            self.info.emit(str(e))

    def remove_last(self):
        if self.draft.points:
            self.draft.pop_point()
            self.update()

    def cancel(self):
        if self.tool == "edit" and self.gesture is None:
            self.select(0)
        self.set_tool("edit")
        self.rebuild()

    def begin_vertex(self, hit, pos, q, force=False):
        how, ring, idx = hit
        self.h_shape, self.h_vertex = ring.shape, idx
        if how == "insert":
            self.prev_h_shape = ring.shape
            self.prev_h_edge = idx
            self.prev_move_point = q
            self.add_point_to_edge()
            self._pending_edge_point = None
            self.moving_shape = False
        self.gesture = (how, pos, ring, idx, force)

    def read_only(self, pos):
        v = self.view_mode
        return (
            v == "blink"
            or v == "t2"
            or (v == "split" and pos.x() >= self.pane_width())
            or (v == "swipe" and pos.x() >= self.swipe * self.width())
        )

    def mousePressEvent(self, e):
        if not self.project:
            return
        self.setFocus()
        pos = e.position()
        q = self.world(pos)
        self.pointer = q
        if e.button() == B.MiddleButton:
            self.gesture = ("pan", pos, self.cx, self.cy)
            return
        if (
            e.button() == B.LeftButton
            and self.view_mode == "swipe"
            and abs(pos.x() - self.width() * self.swipe) < 10
        ):
            self.gesture = ("swipe", pos)
            return
        if self.read_only(pos):
            self.info.emit(
                "闪烁中暂停编辑，请切回并排或单幅。"
                if self.view_mode == "blink"
                else "对照画面只读，按空格交换编辑时相。"
            )
            self.gesture = ("refpan", pos, self.cx, self.cy)
            return
        if e.button() == B.RightButton:
            if self.tool != "edit":
                self.remove_last()
            elif (hit := self.near(q)) and hit[0] == "move":
                _, a, k = hit
                a.shape.remove_point(k)
                self.commit_ring(a, k, "remove")
            else:
                self.select(0)
            return
        if e.button() != B.LeftButton:
            return
        if self.tool != "edit":
            if self.out_off_pixmap(q):
                self.info.emit("请在影像内落点。")
                return
            if len(self.draft.points) > 2 and (q - self.draft[0]).manhattanLength() * self.z < 8:
                self.finish()
            elif not self.draft.points or (q - self.draft[-1]).manhattanLength() * self.z > 1.5:
                self.draft.add_point(q)
            self.update()
            return
        if self.labels:
            if (e.modifiers() & K.ShiftModifier) and self.ident and self.paths[self.ident][1].contains(q):
                self.gesture = ("translate", pos, q)
                return
            hit = self.near(q)
            if hit:
                self.begin_vertex(hit, pos, q, bool(e.modifiers() & K.ControlModifier))
                return
            found = self.hit(q)
            if found and found != self.ident:
                self.select(found)
        self.gesture = ("pan", pos, self.cx, self.cy)

    def mouseMoveEvent(self, e):
        if not self.project:
            return
        pos = e.position()
        q = self.world(pos)
        if self.gesture and self.gesture[0] in ("move", "insert", "translate") and self.view_mode == "split":
            start = self.gesture[1]
            q = self.world(start) + (pos - start) / self.z
        self.pointer = q
        self.at.emit(f"列 {int(q.x())}    行 {int(q.y())}" if not self.out_off_pixmap(q) else "")
        if self.gesture:
            how = self.gesture[0]
            d = (pos - self.gesture[1]) / self.z
            if how == "swipe":
                self.swipe = max(0.01, min(0.99, pos.x() / self.width()))
            elif how in ("pan", "refpan"):
                self.cx = max(0, min(self.project.w, self.gesture[2] - d.x()))
                self.cy = max(0, min(self.project.h, self.gesture[3] - d.y()))
            elif how == "translate":
                self.ghost = self.paths[self.ident][1].translated(d.x(), d.y())
            else:
                a, idx = self.gesture[2:4]
                q = QPointF(max(0, min(self.project.w, q.x())), max(0, min(self.project.h, q.y())))
                self.bounded_move_vertex(q)
                g = a.remodel(self.project.regions[self.ident].geom, idx, how)
                self.ghost = outline(g)
        else:
            self.hover = self.near(q) if self.tool == "edit" and not self.read_only(pos) else None
            cur = CUR.ArrowCursor
            if self.view_mode == "swipe" and abs(pos.x() - self.swipe * self.width()) < 10:
                cur = CUR.SizeHorCursor
            elif self.read_only(pos):
                cur = CUR.OpenHandCursor
            elif self.tool != "edit":
                cur = CUR.CrossCursor
            elif self.hover:
                cur = CUR.SizeAllCursor if self.hover[0] == "move" else CUR.CrossCursor
            self.setCursor(cur)
        self.update()

    def mouseReleaseEvent(self, e):
        if not self.gesture:
            return
        info = self.gesture
        how = info[0]
        pos = e.position()
        moved = (pos - info[1]).manhattanLength() > 2
        if moved and how in ("move", "insert", "translate"):
            self.mouseMoveEvent(e)
        self.gesture = None
        self.ghost = None
        if how == "pan" and not moved and e.button() == B.LeftButton and self.labels:
            self.select(self.hit(self.world(pos)))
        elif how in ("move", "insert"):
            if moved or info[4]:
                self.commit_ring(info[2], info[3], how)
            else:
                self.rebuild()
        elif how == "translate" and moved:
            d = (pos - info[1]) / self.z
            try:
                self.project.update(
                    self.ident, affinity.translate(self.project.regions[self.ident].geom, d.x(), d.y())
                )
                self.refresh(self.ident)
            except Exception as e:
                self.info.emit(str(e))
        self.update()

    def mouseDoubleClickEvent(self, e):
        if not self.project or self.read_only(e.position()) or e.button() != B.LeftButton:
            return
        if self.tool != "edit":
            self.finish()
        elif e.button() == B.LeftButton:
            q = self.world(e.position())
            hit = self.near(q)
            if hit and hit[0] == "insert":
                self.begin_vertex(hit, e.position(), q, True)
            elif not hit:
                self.magnify(1.8, e.position())
