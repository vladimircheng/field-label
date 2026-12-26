"""Run in an offscreen Qt application. All input images are temporary test fixtures."""

import os
import tempfile
import unittest
import warnings
from pathlib import Path
from time import monotonic
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("GDAL_PAM_ENABLED", "NO")
from PIL import Image
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from rasterio.errors import NotGeoreferencedWarning

from labeler.catalog import Catalog, load_json
from labeler.project import Scene
from labeler.setup import Setup
from labeler.ui import STYLE
from labeler.window import Editor


def until(predicate):
    start = monotonic()
    while not predicate():
        QTest.qWait(25)
        if monotonic() - start > 8:
            raise AssertionError("Timed out waiting for desktop action")


class Desktop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
        cls.app.setStyleSheet(STYLE)

    def setUp(self):
        warnings.filterwarnings("ignore", category=NotGeoreferencedWarning)
        settings = patch("labeler.setup.QSettings")
        settings.start().return_value.value.return_value = ""
        self.addCleanup(settings.stop)
        settings = patch("labeler.window.QSettings")
        settings.start()
        self.addCleanup(settings.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.windows = []

    def open(self, n):
        dlg = Setup()
        dlg.show()
        if n > 1:
            dlg.temporal.click()
            dlg.count.setValue(n)
        else:
            dlg.semantic.click()
        dlg.target.setText("建筑")
        dlg.output.setText(str(self.root / "runs"))
        for i in range(n):
            d = self.root / f"时相{i}"
            d.mkdir()
            for name in ["a", "b"]:
                Image.new("RGB", (400, 350), (80, 70, 60)).save(d / (name + ".png"))
            dlg.entries[i][3].setText(str(d))
        until(dlg.start.isEnabled)
        self.assertEqual(len(dlg.scan.scenes), 2)
        dlg.start.click()
        self.assertTrue(dlg.catalog)
        self.w = Editor(dlg.catalog)
        self.windows.append(self.w)
        self.w.resize(1300, 810)
        self.w.show()
        self.c = self.w.canvas
        QTest.qWait(80)
        self.w.fit()
        until(lambda: len(self.w.bank.cache) >= min(2, n))

    def tearDown(self):
        for w in self.windows:
            if not w.closed:
                w.canvas.cancel()
                until(lambda: not w.writer.busy)
                if w.writer.errors:
                    self.fail(str(w.writer.errors))
                w.close()
                until(lambda: w.closed)
            w.deleteLater()
        self.app.processEvents()

    def key(self, k, mod=Qt.KeyboardModifier.NoModifier):
        QTest.keyClick(self.c, k, mod)
        self.app.processEvents()

    def draw(self, x=40, y=60, w=100, h=80):
        for dx, dy in ((0, 0), (w, 0), (w, h), (0, h)):
            QTest.mouseClick(self.c, Qt.MouseButton.LeftButton, pos=self.c.screen(x + dx, y + dy).toPoint())
        self.key(Qt.Key.Key_Return)
        self.assertFalse(self.c.draft.points)
        self.assertTrue(self.w.layer.ready)

    def test_multi_phase_controls_and_export(self):
        self.open(3)
        self.assertEqual(self.w.a, 0)
        self.assertEqual(self.w.b, 1)
        QTest.mouseClick(self.c, Qt.MouseButton.LeftButton, pos=self.c.screen(80, 70, 1).toPoint())
        self.assertFalse(self.c.draft.points)
        self.draw()
        self.key(Qt.Key.Key_Space)
        self.assertEqual(self.w.a, 1)
        self.assertFalse(self.w.layer.ready)
        self.w.clone.click()
        self.assertTrue(self.w.layer.ready)
        self.key(Qt.Key.Key_N)
        self.draw(180)
        self.w.phase_list[0].activated.emit(2)
        self.w.empty.click()
        self.assertTrue(self.w.layer.empty)
        self.w.diff.click()
        self.assertIsNotNone(self.c.delta)
        self.w.views["swipe"].click()
        self.assertEqual(self.c.view_mode, "swipe")
        self.w.views["blink"].click()
        self.assertTrue(self.c.blink.isActive())
        self.w.views["split"].click()
        self.assertFalse(self.c.blink.isActive())
        until(lambda: not self.w.writer.busy)
        cat = self.w.cat
        self.assertFalse(self.w.writer.errors)
        report = load_json(cat.report(0))
        self.assertEqual(report["pairs"], 3)
        self.assertEqual(report["products"]["T01_T02"]["positive"], 8000)
        self.assertEqual(report["products"]["T02_T03"]["positive"], 16000)
        self.assertEqual(report["products"]["T01_T03"]["positive"], 8000)
        self.w.next.click()
        self.assertEqual(self.w.scene.idx, 1)
        self.assertFalse(self.w.layer.ready)
        self.w.prev.click()
        self.assertEqual(len(self.w.scene.layers[0].regions), 1)
        self.assertEqual(len(self.w.scene.layers[1].regions), 2)
        self.assertTrue(self.w.layer.empty)
        with self.assertRaises(ValueError):
            Editor(cat)

    def test_edit_insert_vertex_undo_and_hole(self):
        self.open(1)
        self.assertEqual(self.c.view_mode, "t1")
        self.draw()
        self.key(Qt.Key.Key_E)
        self.assertEqual(self.c.tool, "edit")
        pts = self.c.rings[0].shape.points
        start = self.c.screen(pts[0].x(), pts[0].y()).toPoint()
        dest = self.c.screen(55, 60).toPoint()
        QTest.mousePress(self.c, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(self.c, dest)
        QTest.mouseRelease(self.c, Qt.MouseButton.LeftButton, pos=dest)
        self.assertLess(self.w.layer.regions[1].geom.area, 7700)
        start = self.c.screen(100, 60).toPoint()
        dest = self.c.screen(100, 45).toPoint()
        QTest.mousePress(self.c, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(self.c, dest)
        QTest.mouseRelease(self.c, Qt.MouseButton.LeftButton, pos=dest)
        self.assertEqual(len(self.c.rings[0].shape.points), 5)
        QTest.mouseClick(self.c, Qt.MouseButton.RightButton, pos=dest)
        self.assertEqual(len(self.c.rings[0].shape.points), 4)
        self.key(Qt.Key.Key_D)
        self.draw(80, 80, 20, 20)
        self.assertEqual(len(self.w.layer.regions[1].geom.interiors), 1)
        self.key(Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertFalse(self.w.layer.regions[1].geom.interiors)
        self.key(Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(len(self.w.layer.regions[1].geom.interiors), 1)
        self.w.close()
        until(lambda: self.w.closed)
        cat = Catalog(self.w.cat.file)
        self.assertTrue((cat.root / "masks/a.png").exists())
        self.assertFalse((cat.root / "changes").exists())
        self.assertEqual(len(Scene(cat, 0).layers[0].regions[1].geom.interiors), 1)

    def test_draft_guard_and_cancel(self):
        self.open(2)
        QTest.mouseClick(self.c, Qt.MouseButton.LeftButton, pos=self.c.screen(50, 50).toPoint())
        self.w.swap()
        self.w.next.click()
        self.assertEqual((self.w.a, self.w.scene.idx), (0, 0))
        self.assertEqual(len(self.c.draft.points), 1)
        self.key(Qt.Key.Key_Escape)
        self.w.swap()
        self.assertEqual(self.w.a, 1)
        self.w.empty.click()
        self.w.empty.click()
        self.assertFalse(self.w.layer.ready)
        until(lambda: not self.w.writer.busy)
        self.assertFalse(load_json(self.w.cat.report(0))["products"])
