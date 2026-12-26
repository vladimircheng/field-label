"""Choose one binary target and identify corresponding images before annotating."""

from pathlib import Path

from PyQt6.QtCore import (
    QObject,
    QRunnable,
    QSettings,
    QStandardPaths,
    Qt,
    QThreadPool,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .catalog import Catalog, phase, scan_folders
from .ui import button, label, logo, row


class ScanResult(QObject):
    done = pyqtSignal(int, object, str)


class ScanJob(QRunnable):
    def __init__(self, token, folders, strip):
        super().__init__()
        self.token, self.folders, self.strip = token, folders, strip
        self.result = ScanResult()

    def run(self):
        try:
            scan = scan_folders(self.folders, self.strip)
        except Exception as e:
            self.result.done.emit(self.token, None, str(e))
        else:
            self.result.done.emit(self.token, scan, "")


class Setup(QDialog):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("影像标注台  /  Field Label")
        self.resize(790, 644)
        self.setMinimumSize(650, 530)
        self.catalog = self.scan = None
        self.serial = 0
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.scan_now)
        self.change = False
        self.entries = []
        self.settings = QSettings("FieldLabel", "FieldLabel")
        recent = self.settings.value("last", "")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 19, 24, 19)
        outer.setSpacing(13)
        bar = row(10)
        mark = label()
        mark.setPixmap(logo().pixmap(34, 34))
        bar.addWidget(mark)
        bar.addWidget(label("影像标注台", "title"))
        bar.addWidget(label("  Field Label"))
        bar.addStretch()
        if recent and Path(recent).is_file():
            bar.addWidget(button("继续上次", lambda: self.open_file(recent), str(Path(recent).parent)))
        bar.addWidget(button("打开工程…", self.open_file))
        outer.addLayout(bar)

        line = row(10)
        self.semantic = button("语义分割", lambda: self.mode(False), style="mode", toggle=True)
        self.temporal = button("变化检测", lambda: self.mode(True), style="mode", toggle=True)
        line.addWidget(self.semantic, 1)
        line.addWidget(self.temporal, 1)
        outer.addLayout(line)
        self.desc = label("", "soft", True)
        outer.addWidget(self.desc)
        line = row(10)
        line.addWidget(label("目标类别", "name"))
        self.target = QLineEdit()
        self.target.setMaxLength(60)
        self.target.setPlaceholderText("例如 建筑、水体或光伏板，只填一类")
        self.target.textChanged.connect(self.validate)
        line.addWidget(self.target, 1)
        line.addWidget(label("框内为目标，其他为背景   "))
        self.count_label = label("时相数", "name")
        line.addWidget(self.count_label)
        self.count = QSpinBox()
        self.count.setRange(2, 99)
        self.count.setMinimumWidth(74)
        self.count.valueChanged.connect(self.rows)
        line.addWidget(self.count)
        outer.addLayout(line)
        card = QFrame()
        card.setObjectName("card")
        box = QVBoxLayout(card)
        box.setContentsMargins(14, 10, 14, 10)
        box.setSpacing(8)
        head = row()
        self.sources = label("", "name")
        head.addWidget(self.sources)
        head.addStretch()
        self.strip = QCheckBox("匹配时忽略文件名首尾的日期或 T 编号")
        self.strip.toggled.connect(self.schedule)
        head.addWidget(self.strip)
        box.addLayout(head)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        data = QWidget()
        data.setObjectName("sheet")
        self.lines = QVBoxLayout(data)
        self.lines.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.lines.setContentsMargins(0, 2, 4, 2)
        self.lines.setSpacing(7)
        scroll.setWidget(data)
        scroll.setMinimumHeight(88)
        box.addWidget(scroll, 1)
        result = row(8)
        self.status = label("", "good", True)
        self.detail = button("查看匹配", self.details, style="bare")
        result.addWidget(self.status, 1)
        result.addWidget(self.detail)
        box.addLayout(result)
        outer.addWidget(card, 1)
        line = row(10)
        line.addWidget(label("保存位置", "name"))
        self.output = QLineEdit()
        self.output.setPlaceholderText("自动创建独立工程目录")
        self.output.setText(
            str(
                Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation))
                / "影像标注"
            )
        )
        self.output.textChanged.connect(self.validate)
        line.addWidget(self.output, 1)
        line.addWidget(button("选择目录…", self.choose_output))
        outer.addLayout(line)
        bottom = row()
        self.hint = label("", "soft", True)
        bottom.addWidget(self.hint, 1)
        self.start = button("开始标注   →", self.create, style="primary")
        self.start.setMinimumSize(145, 42)
        bottom.addWidget(self.start)
        outer.addLayout(bottom)
        self.mode(False)
        for b in self.findChildren(type(self.start)):
            b.setAutoDefault(False)

    def mode(self, change):
        self.change = change
        self.semantic.setChecked(not change)
        self.temporal.setChecked(change)
        for widget in (self.count_label, self.count, self.strip):
            widget.setVisible(change)
        self.desc.setText(
            "依次选取已配准的各期影像。逐期圈出同一类目标，自动生成每两期之间的变化掩膜。"
            if change
            else "选择一组影像。逐张圈出目标多边形，自动保存与原图等大的二值掩膜。"
        )
        self.rows()

    def size_count(self):
        return self.count.value() if self.change else 1

    def rows(self):
        n = self.size_count()
        self.sources.setText("时相名称与影像文件夹" if self.change else "影像文件夹")
        self.hint.setText(
            f"每组 {n} 张目标掩膜，另生成 {n * (n - 1) // 2} 张变化掩膜。"
            if self.change
            else "生成目标掩膜和可继续编辑的多边形。"
        )
        while len(self.entries) < n:
            i = len(self.entries)
            wrap = QWidget()
            wrap.setObjectName("sheet")
            l = row(8)
            l.setContentsMargins(0, 0, 0, 0)
            wrap.setLayout(l)
            tag = label(phase(i), "tag")
            name = QLineEdit(f"时相 {i + 1}")
            name.setFixedWidth(114)
            name.setMaxLength(50)
            name.setPlaceholderText("时相名称")
            name.textChanged.connect(self.validate)
            path = QLineEdit()
            path.setPlaceholderText("选择文件夹，自动搜索子目录")
            path.textChanged.connect(self.schedule)
            l.addWidget(tag)
            l.addWidget(name)
            l.addWidget(path, 1)
            b = button("浏览…", lambda i=i: self.choose(i))
            b.setAutoDefault(False)
            l.addWidget(b)
            self.entries.append((wrap, tag, name, path))
            self.lines.addWidget(wrap)
        for i, (wrap, tag, name, _) in enumerate(self.entries):
            wrap.setVisible(i < n)
            name.setVisible(self.change)
            tag.setVisible(self.change)
        self.schedule()

    def choose(self, i):
        _, _, name, path = self.entries[i]
        initial = path.text().strip() or (str(Path(self.entries[i - 1][3].text()).parent) if i else "")
        folder = QFileDialog.getExistingDirectory(self, "选择影像文件夹", initial)
        if folder:
            if not name.isModified() and Path(folder).name:
                other = [w[2].text() for j, w in enumerate(self.entries) if j != i]
                if Path(folder).name not in other:
                    name.setText(Path(folder).name)
            path.setText(folder)

    def choose_output(self):
        folder = QFileDialog.getExistingDirectory(self, "选择成果的上级目录", self.output.text())
        if folder:
            self.output.setText(folder)

    def folders(self):
        return [r[3].text().strip().strip('"') for r in self.entries[: self.size_count()]]

    def names(self):
        return [r[2].text().strip() for r in self.entries[: self.size_count()]] if self.change else ["影像"]

    def schedule(self):
        self.timer.stop()
        self.serial += 1
        self.scan = None
        self.detail.setEnabled(False)
        self.validate()
        if not all(self.folders()):
            self.status.setText(
                "选齐文件夹后自动匹配同名影像。" if self.change else "支持 TIFF、PNG、JPEG、BMP 和 JP2。"
            )
        else:
            self.status.setText("正在识别影像…")
            self.timer.start(250)

    def scan_now(self):
        job = ScanJob(self.serial, self.folders(), self.change and self.strip.isChecked())
        job.result.done.connect(self.scanned)
        QThreadPool.globalInstance().start(job)

    def scanned(self, token, scan, error):
        if token != self.serial:
            return
        self.scan = scan
        self.detail.setEnabled(scan is not None)
        if error:
            self.status.setText(error[:165])
        elif self.change:
            self.status.setText(
                f"匹配 {len(scan.scenes)} 组  ·  缺期跳过 {len(scan.missing)} 组\n" + scan.rule
            )
        else:
            self.status.setText(f"找到 {len(scan.scenes)} 张影像")
        self.validate()

    def validate(self):
        names = self.names()
        ok = bool(
            self.target.text().strip() and self.output.text().strip() and self.scan and self.scan.scenes
        )
        self.start.setEnabled(ok and all(names) and len(set(names)) == len(names))
        self.start.setToolTip("填写目标类别、互不重复的时相名和影像文件夹")

    def details(self):
        s = self.scan
        dlg = QDialog(self)
        dlg.setWindowTitle("匹配清单")
        dlg.resize(750, 470)
        box = QVBoxLayout(dlg)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        lines = [s.rule, "    ".join(f"{phase(i)}   {n} 张" for i, n in enumerate(s.counts))]
        if s.missing:
            lines.extend(["", "跳过缺期影像"])
            lines.extend(
                r["name"] + "    缺 " + "、".join(phase(i - 1) for i in r["missing"]) for r in s.missing
            )
        lines.extend(["", "已匹配"])
        lines.extend("    |    ".join(r["files"]) for r in s.scenes)
        text.setPlainText("\n".join(lines))
        box.addWidget(text)
        box.addWidget(button("关闭", dlg.accept))
        dlg.exec()

    def open_file(self, path=None):
        path = path or QFileDialog.getOpenFileName(self, "打开工程", "", "标注工程 (field-label.json)")[0]
        if path:
            try:
                self.catalog = Catalog(path)
            except Exception as e:
                QMessageBox.warning(self, "无法打开工程", str(e))
                return
            self.accept()

    def create(self):
        if not self.start.isEnabled():
            return
        if "单景" in self.scan.rule:
            note = "\n".join(f"{n}   {f}" for n, f in zip(self.names(), self.scan.scenes[0]["files"]))
            if (
                QMessageBox.question(
                    self, "确认单景匹配", f"文件名不同，请核对是否为同一区域。\n\n{note}\n\n按这组影像开始？"
                )
                != QMessageBox.StandardButton.Yes
            ):
                return
        try:
            self.catalog = Catalog.create(
                self.scan, self.names(), self.target.text(), self.output.text().strip().strip('"')
            )
        except Exception as e:
            QMessageBox.warning(self, "未能创建工程", str(e))
            return
        self.accept()
