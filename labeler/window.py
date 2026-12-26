"""Field Label desktop editor for one target over one or more dates."""

from PyQt6.QtCore import (
    QLockFile,
    QSettings,
    QSignalBlocker,
    Qt,
    QTimer,
    QUrl,
    pyqtSignal,
)
from PyQt6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QComboBox,
    QCompleter,
    QFrame,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .canvas import PairCanvas
from .catalog import load_json, phase, write_json
from .jobs import Writer
from .project import Scene
from .tiles import TileBank
from .ui import boxrow, button, combo, label, logo, row


def section(parent, title):
    f = QFrame()
    f.setObjectName("section")
    l = QVBoxLayout(f)
    l.setContentsMargins(13, 12, 13, 13)
    l.setSpacing(8)
    l.addWidget(label(title, "name"))
    parent.addWidget(f)
    return l


def set_index(w, i):
    with QSignalBlocker(w):
        w.setCurrentIndex(i)


class Editor(QMainWindow):
    finished = pyqtSignal()
    closed = False
    switch = False
    closing = False
    unsaved = False
    bank = None
    scene = None

    def __init__(self, cat):
        super().__init__()
        self.lock = QLockFile(str(cat.root / ".field-label.lock"))
        self.lock.setStaleLockTime(0)
        if not self.lock.tryLock(0):
            raise ValueError("该工程已在另一个窗口打开，或目录无法写入。")
        try:
            self.build(cat)
        except Exception:
            self.lock.unlock()
            raise

    def build(self, cat):
        self.cat = cat
        self.setWindowTitle("影像标注台   /   " + cat.root.name + "   ·   Field Label")
        self.resize(1440, 900)
        self.change = cat.change
        self.writer = Writer(cat, self)
        self.writer.state.connect(self.show_state)
        self.a, self.b = 0, 1 if cat.change else None
        self.mode_name = "变化检测" if cat.change else "语义分割"
        self.total = cat.count * (cat.count - 1) // 2
        state = {}
        if cat.state.exists():
            try:
                state = load_json(cat.state)
            except (OSError, ValueError):
                pass
        initial = state.get("index", 0)
        if initial not in range(len(cat.scenes)):
            initial = 0
        a, b = state.get("phase", 0), state.get("compare", 1)
        if cat.change and a in range(cat.count) and b in range(cat.count) and a != b:
            self.a, self.b = a, b
        base = QWidget()
        self.setCentralWidget(base)
        root = QVBoxLayout(base)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        top = boxrow(root, "top", 9)
        mark = label()
        mark.setPixmap(logo().pixmap(29, 29))
        top.addWidget(mark)
        top.addWidget(label("影像标注台   ", "brand"))
        top.addWidget(label(self.mode_name + "   /  ", "soft"))
        target = label(cat.target, "tag")
        target.setTextFormat(Qt.TextFormat.PlainText)
        target.setToolTip(cat.target)
        target.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(target, 1)
        self.save_state = label("", "good")
        top.addWidget(self.save_state)
        top.addWidget(button("切换工程", self.switch_project, style="bare"))
        top.addWidget(button("打开成果", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(cat.root)))))
        top.addWidget(button("重新导出", self.reexport, "强制重建当前组的全部可用掩膜   Ctrl + E"))
        top.addWidget(button("保存", self.save, "保存轮廓并自动刷新掩膜   Ctrl + S", style="primary"))
        top.addWidget(button("帮助", self.help))
        bar = boxrow(root, "bar", 7)
        self.canvas = PairCanvas(self)
        self.views = {}
        if cat.change:
            for name, text in [("split", "并排"), ("swipe", "卷帘"), ("blink", "闪烁"), ("t1", "单幅")]:
                btn = button(text, lambda k=name: self.view(k), toggle=True)
                self.views[name] = btn
                bar.addWidget(btn)
            bar.addWidget(button("交换时相", self.swap, "空格  ·  对调编辑和对照时相"))
        self.channels = combo()
        self.channels.setMaximumWidth(154)
        self.channels.setMinimumWidth(106)
        self.channels.addItems(["自动波段", "RGB  1/2/3", "RGB  3/2/1", "灰度  1"])
        self.channels.currentIndexChanged.connect(self.channel)
        bar.addWidget(self.channels)
        self.hide_lines = button("隐藏轮廓", self.toggle_hide, "H", toggle=True)
        self.fill = button("填色", self.toggle_fill, toggle=True)
        bar.addWidget(self.hide_lines)
        bar.addWidget(self.fill)
        bar.addStretch()
        self.zoom = label("100%", "good")
        self.zoom.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom.setMinimumWidth(49)
        bar.addWidget(button("全景", self.fit, "0"))
        bar.addWidget(button("−", lambda: self.canvas.magnify(0.75)))
        bar.addWidget(self.zoom)
        bar.addWidget(button("＋", lambda: self.canvas.magnify(4 / 3)))
        main = row(0)
        root.addLayout(main, 1)
        main.addWidget(self.canvas, 1)
        right = QScrollArea()
        right.setFixedWidth(310)
        right.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        right.setWidgetResizable(True)
        panel = QFrame()
        panel.setObjectName("panel")
        right.setWidget(panel)
        main.addWidget(right)
        side = QVBoxLayout(panel)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(0)
        page = section(side, "影像组" if cat.change else "影像")
        self.file = combo()
        self.file.addItems([s["id"] for s in cat.scenes])
        self.file.setMaxVisibleItems(18)
        self.file.setEditable(True)
        self.file.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.file.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.file.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.file.activated.connect(self.go)
        self.file.lineEdit().editingFinished.connect(self.restore_file_name)
        page.addWidget(self.file)
        nav = row()
        self.prev = button(
            "上一组" if cat.change else "上一张", lambda: self.go(self.scene.idx - 1), "Page Up"
        )
        self.next = button(
            "下一组" if cat.change else "下一张", lambda: self.go(self.scene.idx + 1), "Page Down"
        )
        self.count = label()
        nav.addWidget(self.prev)
        nav.addStretch()
        nav.addWidget(self.count)
        nav.addStretch()
        nav.addWidget(self.next)
        page.addLayout(nav)
        self.phase_list = []
        if cat.change:
            s = section(side, "时相对照")
            for i, title in enumerate(["编辑", "对照"]):
                l = row(10)
                l.addWidget(label(title, "tag" if not i else "soft"))
                c = combo()
                c.activated.connect(lambda idx, i=i: self.pick_phase(i, idx))
                self.phase_list.append(c)
                l.addWidget(c, 1)
                s.addLayout(l)
            self.completion = QProgressBar()
            self.completion.setTextVisible(False)
            self.completion.setFixedHeight(5)
            self.completion.setRange(0, cat.count)
            s.addWidget(self.completion)
            self.phase_status = label()
            s.addWidget(self.phase_status)
            actions = row()
            self.clone = button("复制对照轮廓", self.copy_reference, "仅在编辑期没有轮廓时可用")
            self.diff = button(
                "变化预览", self.toggle_delta, "橙色为两期轮廓的差异。导出时还会排除无效区。", toggle=True
            )
            actions.addWidget(self.clone, 1)
            actions.addWidget(self.diff, 1)
            s.addLayout(actions)
        controls = section(side, "目标轮廓")
        self.tools = {}
        for items in [
            [("new", "画多边形   N"), ("edit", "调整轮廓   E")],
            [("plus", "补入范围   A"), ("minus", "扣除范围   D")],
        ]:
            l = row()
            for key, name in items:
                btn = button(name, lambda k=key: self.set_tool(k), style="tool", toggle=True)
                l.addWidget(btn, 1)
                self.tools[key] = btn
            controls.addLayout(l)
        self.tips = label("", "soft", True)
        self.tips.setMinimumHeight(40)
        controls.addWidget(self.tips)
        self.regions = combo()
        self.regions.activated.connect(self.pick_region)
        controls.addWidget(self.regions)
        l = row()
        self.undo = button("撤销", lambda: self.travel(True), "Ctrl + Z")
        self.redo = button("重做", lambda: self.travel(False), "Ctrl + Y")
        self.delete = button("删除", self.remove, "Delete", style="danger")
        for w in (self.undo, self.redo, self.delete):
            l.addWidget(w, 1)
        controls.addLayout(l)
        self.empty = button(
            "本期无目标" if cat.change else "本图无目标",
            self.mark_empty,
            "确认为全背景，再按一次取消确认",
            toggle=True,
        )
        controls.addWidget(self.empty)
        result = section(side, "掩膜与保存")
        self.summary_label = label("", "good", True)
        result.addWidget(self.summary_label)
        self.error = label("", "warn", True)
        self.error.hide()
        result.addWidget(self.error)
        result.addWidget(
            label(
                "每次闭合或调整后自动保存。未画的时相请核实后点「本期无目标」。"
                if cat.change
                else "闭合后自动保存。没有目标的影像请点「本图无目标」。",
                "soft",
                True,
            )
        )
        side.addStretch()
        bottom = boxrow(root, "bottom", 6)
        self.message = label()
        self.message.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.position = label("", "good")
        bottom.addWidget(self.message, 1)
        bottom.addWidget(self.position)
        self.canvas.info.connect(self.tell)
        self.canvas.at.connect(self.position.setText)
        self.canvas.zoomed.connect(
            lambda z: self.zoom.setText(f"{z * 100:.1f}%" if z < 0.1 else f"{z * 100:.0f}%")
        )
        self.canvas.tool_changed.connect(self.sync_tool)
        self.canvas.picked.connect(self.selected)
        self.canvas.changed.connect(self.edited)
        self.shortcuts()
        self.view("split" if cat.change else "t1")
        idxs = [initial] + [i for i in range(len(cat.scenes)) if i != initial]
        errors = []
        for i in idxs:
            try:
                scene = Scene(cat, i)
                break
            except Exception as e:
                errors.append(f"{cat.scenes[i]['id']}   {e}")
                if len(errors) >= 50:
                    break
        if len(errors) == len(idxs) or len(errors) >= 50:
            raise ValueError("无法打开影像组，请检查输入影像。\n" + errors[0])
        self.set_scene(scene)
        if errors:
            self.tell(f"已跳过 {len(errors)} 组不兼容影像。" + errors[0])
        QTimer.singleShot(0, self.fit)
        QSettings("FieldLabel", "FieldLabel").setValue("last", str(cat.file))

    def shortcuts(self):
        keys = {
            "Ctrl+S": self.save,
            "Ctrl+E": self.reexport,
            "Ctrl+Z": lambda: self.travel(True),
            "Ctrl+Y": lambda: self.travel(False),
            "PgUp": lambda: self.go(self.scene.idx - 1),
            "PgDown": lambda: self.go(self.scene.idx + 1),
            "H": self.hide_lines.click,
            "N": self.tools["new"].click,
            "E": self.tools["edit"].click,
            "A": self.tools["plus"].click,
            "D": self.tools["minus"].click,
            "0": self.fit,
            "Delete": self.remove,
            "F1": self.help,
            "Escape": self.canvas.cancel,
            "Return": self.canvas.finish,
            "Enter": self.canvas.finish,
            "Backspace": self.canvas.remove_last,
        }
        if self.change:
            keys["Space"] = self.swap
        for key, fn in keys.items():
            sc = QShortcut(QKeySequence(key), self)
            sc.setAutoRepeat(False)
            sc.activated.connect(fn)

    def tell(self, msg):
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setText(msg.replace("\n", "  "))
        self.message.setToolTip(msg)

    def safe(self, switching=False):
        if self.canvas.draft.points or self.canvas.gesture:
            self.tell("先按回车完成多边形，或按 Esc 取消草图。")
            return False
        if switching and self.unsaved:
            self.save()
            if self.unsaved:
                return False
        return True

    def view(self, mode):
        if mode == "blink" and self.canvas.draft.points:
            self.tell("请先完成多边形，再使用闪烁。")
            mode = self.canvas.view_mode
        self.canvas.set_view(mode)
        for key, w in self.views.items():
            w.setChecked(key == mode)

    def fit(self):
        if self.scene and not self.closed:
            s = self.scene
            self.canvas.frame(s.w / 2, s.h / 2, s.w * 1.025, s.h * 1.025)

    def toggle_hide(self):
        self.canvas.labels = not self.hide_lines.isChecked()
        self.canvas.update()

    def toggle_fill(self):
        self.canvas.fill_overlay = self.fill.isChecked()
        self.canvas.update()

    def toggle_delta(self):
        self.canvas.show_diff = self.diff.isChecked()
        self.canvas.differences()
        if self.canvas.show_diff:
            self.tell("橙色为两期目标轮廓差异预览，导出时仅使用共同有效区。")

    def channel(self, idx):
        self.canvas.kind = ["auto", "rgb", "bgr", "gray"][idx]
        self.canvas.update()

    def remember(self):
        try:
            write_json(self.cat.state, dict(index=self.scene.idx, phase=self.a, compare=self.b))
        except Exception as e:
            self.tell("未能保存浏览位置  " + str(e))

    def restore_file_name(self):
        # A search string is never a scene ID until the user chooses a result.
        if self.scene and self.file.currentText() != self.scene.key:
            self.file.setEditText(self.scene.key)

    def go(self, idx):
        if not 0 <= idx < len(self.cat.scenes) or not self.safe(True):
            set_index(self.file, self.scene.idx)
            return
        if idx == self.scene.idx:
            self.canvas.setFocus()
            return
        try:
            scene = Scene(self.cat, idx)
        except Exception as e:
            set_index(self.file, self.scene.idx)
            QMessageBox.warning(self, "无法打开这一组", str(e) + "\n可从列表选择其他影像。")
            return
        self.set_scene(scene)
        self.canvas.setFocus()
        self.fit()

    def set_scene(self, scene):
        if self.bank:
            self.bank.stop()
            self.bank.deleteLater()
        self.scene = scene
        self.bank = TileBank(scene)
        self.canvas.attach(self.bank)
        set_index(self.file, scene.idx)
        self.file.setToolTip("\n".join(str(p) for p in scene.files))
        self.count.setText(f"{scene.idx + 1} / {len(self.cat.scenes)}")
        self.prev.setEnabled(scene.idx > 0)
        self.next.setEnabled(scene.idx < len(self.cat.scenes) - 1)
        self.activate()
        self.show_state()
        if scene.rev:
            self.writer.add(scene.idx, load_json(self.cat.labels(scene.idx)))

    def activate(self):
        s = self.scene
        self.layer = s.layers[self.a]
        self.ref = s.layers[self.b] if self.change else None
        dates = [phase(i) + "   " + self.cat.names[i] for i in (self.a, self.b) if i is not None]
        if not self.change:
            dates = [s.key]
        self.canvas.activate(s, self.a, self.b, dates)
        self.canvas.setFocus()
        self.update_lists()
        self.remember()
        self.tell(
            "绿色为编辑期，蓝色为对照期。空格交换时相，中键平移，滚轮缩放。"
            if self.change
            else "单击落点，双击或回车完成。中键平移，滚轮缩放。"
        )

    def swap(self):
        if self.change:
            self.pick_phase(0, self.b)

    def pick_phase(self, which, idx):
        if not self.safe():
            self.update_lists()
            return
        if (self.a, self.b)[which] == idx:
            return
        if idx in (self.a, self.b):
            self.a, self.b = self.b, self.a
        elif which:
            self.b = idx
        else:
            self.a = idx
        self.activate()

    def update_lists(self):
        if self.change:
            done = sum(a.ready for a in self.scene.layers)
            for box, idx in zip(self.phase_list, [self.a, self.b]):
                with QSignalBlocker(box):
                    box.clear()
                    for j, (name, layer) in enumerate(zip(self.cat.names, self.scene.layers)):
                        state = (
                            "无目标" if layer.empty else f"{len(layer.regions)} 面" if layer.ready else "待标"
                        )
                        box.addItem(f"{phase(j)}  {name}   ·   {state}")
                    box.setCurrentIndex(idx)
                    box.setToolTip(str(self.scene.files[idx]))
            self.completion.setValue(done)
            self.phase_status.setText(
                f"已有标注 {done}/{self.cat.count} 期     可对比 {done * (done - 1) // 2}/{self.total} 组"
            )
            self.clone.setEnabled(not self.layer.regions and bool(self.ref.regions))
            both = self.layer.ready and self.ref.ready
            self.diff.setEnabled(both)
            if not both:
                self.diff.setChecked(False)
                self.canvas.show_diff = False
        self.undo.setEnabled(bool(self.layer.undo))
        self.redo.setEnabled(bool(self.layer.redo))
        self.empty.setChecked(self.layer.empty)
        self.empty.setEnabled(not self.layer.regions)
        self.regions.clear()
        self.regions.addItem(
            f"本期共 {len(self.layer.regions)} 个轮廓"
            if self.change
            else f"共 {len(self.layer.regions)} 个轮廓",
            0,
        )
        for i, r in self.layer.regions.items():
            self.regions.addItem(f"轮廓  {i}     ·     {r.geom.area:,.1f} px²", i)
        self.selected(self.canvas.ident)
        self.summary_label.setText(
            (
                "已确认无目标"
                if self.layer.empty
                else f"目标 {len(self.layer.regions)} 面"
                if self.layer.ready
                else "等待标注"
            )
            + "   ·   目标 1  /  其他 0"
        )

    def pick_region(self, idx):
        if not self.safe():
            self.selected(self.canvas.ident)
            return
        self.set_tool("edit")
        i = self.regions.itemData(idx)
        self.canvas.select(i)
        if i:
            x, y, r, b = self.layer.regions[i].geom.bounds
            self.canvas.frame((x + r) / 2, (y + b) / 2, max(52, (r - x) * 1.8), max(52, (b - y) * 1.8))

    def selected(self, idx):
        if not hasattr(self, "layer"):
            return
        self.regions.setCurrentIndex(max(0, self.regions.findData(idx)))
        for w in [self.tools["plus"], self.tools["minus"], self.delete]:
            w.setEnabled(idx in self.layer.regions)

    def set_tool(self, name):
        if not self.safe():
            self.sync_tool(self.canvas.tool)
            return
        if self.canvas.view_mode == "blink":
            self.view("split")
        if self.hide_lines.isChecked():
            self.hide_lines.click()
        self.canvas.setFocus()
        self.canvas.set_tool(name)

    def sync_tool(self, name):
        for key, b in self.tools.items():
            b.setChecked(name == key)
        self.tips.setText(
            dict(
                new="单击落点，双击、点起点或回车闭合。右键退一点，Esc 退出绘制。",
                edit="点击轮廓并拖动顶点。拖边加点，右键删点，Shift 拖动整体。",
                plus="沿需要扩大的区域画面，跨过原边界并闭合。",
                minus="围住要去掉的部分并闭合。可以在面内挖孔。",
            )[name]
        )

    def redraw(self, idx=0):
        self.canvas.set_tool("edit" if self.layer.regions else "new")
        self.canvas.refresh(idx)

    def copy_reference(self):
        if self.safe() and self.ref and self.ref.regions and not self.layer.regions:
            self.layer.copy_from(self.ref)
            self.redraw()
            self.tell("已复制到当前时相。请核实目标并增删轮廓，对照期保持原样。")

    def mark_empty(self):
        self.empty.setChecked(self.layer.empty)
        if not self.safe() or self.layer.regions:
            return
        self.layer.replace({}, not self.layer.empty)
        self.redraw()

    def travel(self, back):
        if self.canvas.draft.points:
            if back:
                self.canvas.remove_last()
            return
        if self.safe() and self.layer.travel(back):
            self.redraw(self.canvas.ident)

    def remove(self):
        if self.safe() and self.canvas.ident in self.layer.regions:
            self.layer.delete(self.canvas.ident)
            self.redraw()

    def edited(self):
        self.update_lists()
        self.unsaved = True
        self.save()

    def save(self, force=False):
        if self.canvas.draft.points:
            self.tell("草图尚未闭合，按回车完成后会自动保存。")
            return
        try:
            data = self.scene.save()
        except Exception as e:
            self.unsaved = True
            self.save_state.setText("轮廓未保存")
            self.error.setText(str(e))
            self.error.show()
            return
        self.unsaved = False
        self.writer.add(self.scene.idx, data, force)
        self.tell("已保存多边形，正在更新掩膜。")

    def reexport(self):
        self.save(True)

    def show_state(self):
        if self.unsaved:
            return
        err = self.writer.errors
        self.error.setVisible(bool(err))
        if err:
            idx = next(iter(err))
            msg = f"第 {idx + 1} 组导出失败  {err[idx]}"
            self.error.setTextFormat(Qt.TextFormat.PlainText)
            self.error.setText(msg[:140])
            self.error.setToolTip(msg)
            self.save_state.setText("掩膜导出异常")
        elif self.writer.busy:
            self.save_state.setText("正在更新掩膜…")
        else:
            ready = sum(a.ready for a in self.scene.layers)
            if self.change and ready:
                status = f"已保存   ·   {ready * (ready - 1) // 2}/{self.total} 张变化掩膜"
            else:
                status = "已保存目标掩膜" if ready else "尚未标注"
            self.save_state.setText(status)
            if self.scene.rev:
                self.tell("掩膜已更新，已通过二值与有效区回读检查。" if ready else "等待绘制或确认无目标。")
        if self.closing and not self.writer.busy:
            self.closing = False
            self.setEnabled(True)
            QTimer.singleShot(0, self.close)

    def switch_project(self):
        self.switch = True
        self.close()

    def closeEvent(self, event):
        if self.canvas.draft.points:
            answer = QMessageBox.question(
                self,
                "未闭合的草图",
                "丢弃当前未闭合的草图并退出？已完成的轮廓会保留。",
                defaultButton=QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.switch = False
                event.ignore()
                return
            self.canvas.cancel()
        if self.unsaved:
            self.save()
            if self.unsaved:
                self.switch = False
                QMessageBox.warning(self, "轮廓未保存", "请检查磁盘空间和工程目录的写入权限，保存后再退出。")
                event.ignore()
                return
        if self.writer.busy:
            self.closing = True
            self.setEnabled(False)
            self.tell("正在完成掩膜写入，结束后自动关闭。")
            self.writer.next()
            event.ignore()
            return
        if self.writer.errors:
            text = "轮廓已保存，部分掩膜导出失败。请重新打开相应影像并重新导出。\n\n"
            text += "\n".join(f"第 {i + 1} 组   {e}" for i, e in list(self.writer.errors.items())[:5])
            if (
                QMessageBox.question(
                    self, "导出未完成", text + "\n\n仍然退出？", defaultButton=QMessageBox.StandardButton.No
                )
                != QMessageBox.StandardButton.Yes
            ):
                event.ignore()
                self.switch = False
                return
        self.closed = True
        self.remember()
        self.writer.pool.waitForDone()
        self.canvas.blink.stop()
        self.bank.stop()
        self.lock.unlock()
        event.accept()
        self.finished.emit()

    def help(self):
        text = (
            "逐期标出同一种目标。绿色为编辑期，蓝色为对照期。按空格交换；闪烁时暂停落点。\n"
            "每两期取异或。仅一期有目标为变化 1，两期相同为未变 0。橙色为轮廓差异预览，掩膜仅统计共同有效区。\n\n"
            if self.change
            else ""
        )
        QMessageBox.information(
            self,
            "影像标注台  /  Field Label",
            text
            + "N 连续画面，双击、点起点或回车完成。右键回退一点，Esc 取消。\n"
            + "E 选面，拖顶点移动，拖边加点，右键删点。Shift 拖动整体。A 补入，D 扣除，Delete 删除。\n"
            "中键平移，滚轮缩放，0 全景，H 隐藏标注，PgUp / PgDown 切换影像。\n"
            "Ctrl+Z 撤销，Ctrl+Y 重做。闭合即保存，未画且未确认无目标的影像不生成掩膜。\n\n"
            "基于 X-AnyLabeling 手工标注组件   ·   GPL-3.0",
        )
