"""Read-only background tile rendering. Display stretch is per image, never per tile."""

from collections import OrderedDict
from math import ceil, floor, log2

import numpy as np
import rasterio
from PyQt6.QtCore import QObject, QRectF, QRunnable, QThreadPool, pyqtSignal
from PyQt6.QtGui import QImage, QPainter
from rasterio.enums import ColorInterp, Resampling
from rasterio.windows import Window

SIDE = 768
MEMORY = 192 * 1024 * 1024


def channels(ds, mode):
    if ds.count < 3 or mode == "gray":
        return [1]
    if mode == "bgr":
        return [3, 2, 1]
    if mode == "rgb":
        return [1, 2, 3]
    desc = [(s or "").lower().strip() for s in ds.descriptions]
    if all(x in desc for x in ("red", "green", "blue")):
        return [desc.index(x) + 1 for x in ("red", "green", "blue")]
    if all(x in ds.colorinterp for x in (ColorInterp.red, ColorInterp.green, ColorInterp.blue)):
        return [ds.colorinterp.index(x) + 1 for x in (ColorInterp.red, ColorInterp.green, ColorInterp.blue)]
    return [3, 2, 1] if ds.count == 4 else [1, 2, 3]


def tile(ds, mode, bounds, stretch):
    x, y, w, h, step = bounds
    win = Window(x, y, w, h)
    indexes = channels(ds, mode)
    rows, cols = ceil(h / step), ceil(w / step)
    valid = ds.dataset_mask(window=win, out_shape=(rows, cols)) > 0
    bands = ds.read(
        indexes,
        window=win,
        out_shape=(len(indexes), rows, cols),
        resampling=Resampling.nearest if step == 1 else Resampling.bilinear,
    )
    if ds.colorinterp[0] == ColorInterp.palette and ds.dtypes[0] == "uint8":
        table = np.zeros((256, 4), dtype="uint8")
        for key, color in ds.colormap(1).items():
            table[key] = color
        rgba = table[bands[0]]
        rgba[~valid, 3] = 0
    else:
        if bands.dtype != np.uint8:
            if stretch is None:
                ratio = min(1, 640 / max(ds.height, ds.width))
                sample = ds.read(
                    indexes,
                    masked=True,
                    out_shape=(
                        len(indexes),
                        max(1, round(ds.height * ratio)),
                        max(1, round(ds.width * ratio)),
                    ),
                )
                values = sample.compressed()
                values = values[np.isfinite(values)]
                lo, hi = np.percentile(values, [1.0, 99.6]) if values.size else (0, 1)
                if hi <= lo:
                    lo, hi = min(0.0, lo), max(1.0, hi)
                stretch = (float(lo), float(hi))
            lo, hi = stretch
            valid &= np.isfinite(bands).all(axis=0)
            bands = np.clip((np.nan_to_num(bands.astype("float32")) - lo) * (255 / (hi - lo)), 0, 255).astype(
                "uint8"
            )
        rgba = np.empty((rows, cols, 4), dtype="uint8")
        rgba[:, :, :3] = bands.transpose(1, 2, 0)
        rgba[:, :, 3] = valid * 255
    image = QImage(rgba.data, cols, rows, 4 * cols, QImage.Format.Format_RGBA8888).copy()
    return image, stretch


class Read(QRunnable):
    def __init__(self, bank, key, stretch):
        super().__init__()
        self.bank, self.key, self.stretch = bank, key, stretch

    def run(self):
        b = self.bank
        index, mode, bounds = self.key
        try:
            with rasterio.Env(GDAL_PAM_ENABLED="NO"), rasterio.open(b.files[index]) as ds:
                image, stretch = tile(ds, mode, bounds, self.stretch)
            b.loaded.emit(self.key, image, stretch, "")
        except Exception as e:
            b.loaded.emit(self.key, None, None, str(e))


class TileBank(QObject):
    updated = pyqtSignal()
    failed = pyqtSignal(str)
    loaded = pyqtSignal(object, object, object, str)

    def __init__(self, scene):
        super().__init__()
        self.files = scene.files
        self.w, self.h = scene.w, scene.h
        self.stretch = {}
        self.cache = OrderedDict()
        self.size = 0
        self.waiting = set()
        self.errors = set()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.loaded.connect(self.accept)
        self.stopped = False

    def stop(self):
        self.stopped = True
        self.pool.clear()
        self.pool.waitForDone()
        self.cache.clear()

    def accept(self, key, image, stretch, error):
        if self.stopped:
            return
        self.waiting.discard(key)
        if error:
            self.errors.add(key)
            self.failed.emit("影像读取失败  " + error)
        else:
            self.stretch[key[:2]] = stretch
            self.cache[key] = image
            self.size += image.sizeInBytes()
            while self.size > MEMORY:
                self.size -= self.cache.popitem(last=False)[1].sizeInBytes()
        self.updated.emit()

    def paint(self, painter, index, mode, rect, zoom):
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, zoom < 1)
        step = 2 ** max(0, floor(log2(1 / zoom)))
        span = SIDE * step
        for y in range(max(0, floor(rect.top() / span)) * span, min(self.h, ceil(rect.bottom())), span):
            for x in range(max(0, floor(rect.left() / span)) * span, min(self.w, ceil(rect.right())), span):
                w, h = min(span, self.w - x), min(span, self.h - y)
                key = (index, mode, (x, y, w, h, step))
                if key in self.cache:
                    self.cache.move_to_end(key)
                    painter.drawImage(QRectF(x, y, w, h), self.cache[key])
                elif key not in self.waiting and key not in self.errors and len(self.waiting) < 12:
                    self.waiting.add(key)
                    self.pool.start(Read(self, key, self.stretch.get(key[:2])))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
