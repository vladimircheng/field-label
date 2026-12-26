"""Pixel-corner polygons. An untouched layer is distinct from a confirmed empty layer."""

from dataclasses import dataclass
from math import floor
from uuid import uuid4

from affine import Affine
from rasterio.features import rasterize
from shapely.geometry import MultiPolygon, box, mapping, shape
from shapely.validation import explain_validity

from .catalog import check_grid, load_json, write_json


@dataclass(frozen=True)
class Region:
    geom: object


def polys(g):
    if g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [g]
    return [p for q in getattr(g, "geoms", []) for p in polys(q)]


def validate(g):
    if not g.is_valid:
        raise ValueError("边线自交或孔洞越界，请调整顶点。 " + explain_validity(g)[:60])
    if g.is_empty or g.area < 0.12:
        raise ValueError("范围过小，请沿目标外缘圈画。")


class Layer:
    def __init__(self, width, height, data=None):
        self.w, self.h = width, height
        self.bounds = box(0, 0, width, height)
        self.regions = {}
        self.empty = False
        if data:
            for k, v in data["polygons"].items():
                g = shape(v)
                validate(g)
                if g.geom_type not in ("Polygon", "MultiPolygon") or not self.bounds.covers(g) or int(k) <= 0:
                    raise ValueError("已保存的轮廓超出影像范围。")
                self.regions[int(k)] = Region(g)
            self.empty = bool(data["empty"])
            if self.empty and self.regions:
                raise ValueError("无目标标志和轮廓记录冲突。")
        self.undo = []
        self.redo = []

    @property
    def ready(self):
        return bool(self.regions) or self.empty

    def dump(self):
        return dict(empty=self.empty, polygons={str(k): mapping(r.geom) for k, r in self.regions.items()})

    def replace(self, regions, empty=False):
        self.undo.append((self.regions, self.empty))
        self.undo = self.undo[-100:]
        self.redo.clear()
        self.regions = regions
        self.empty = empty

    def travel(self, back):
        a, b = (self.undo, self.redo) if back else (self.redo, self.undo)
        if not a:
            return False
        b.append((self.regions, self.empty))
        self.regions, self.empty = a.pop()
        return True

    def kept(self, g):
        validate(g)
        if not self.bounds.covers(g):
            g = g.intersection(self.bounds)
        ps = polys(g)
        g = ps[0] if len(ps) == 1 else MultiPolygon(ps)
        validate(g)
        if g.area < 2:
            l, t, r, b = g.bounds
            x, y = floor(l), floor(t)
            if (b - y + 1) * (r - x + 1) < 1.0e6 and not rasterize(
                [g],
                out_shape=(int(b) - y + 1, int(r) - x + 1),
                transform=Affine.translation(x, y),
                dtype="uint8",
            ).any():
                raise ValueError("未覆盖像元中心，请适当扩大轮廓。")
        return g

    def update(self, i, g):
        self.replace({**self.regions, i: Region(self.kept(g))})
        return i

    def stroke(self, g, action, active):
        g = self.kept(g)
        if action == "new":
            return self.update(max(self.regions, default=0) + 1, g)
        if active not in self.regions:
            raise ValueError("请先选中多边形。")
        old = self.regions[active].geom
        new = old.union(g) if action == "plus" else old.difference(g)
        if not old.intersects(g) or old.equals(new):
            raise ValueError("没有改动选中轮廓，请从轮廓内跨过边界绘制。")
        if new.is_empty:
            raise ValueError("要删除整个轮廓，请按 Delete。")
        return self.update(active, new)

    def delete(self, ident):
        self.replace({i: r for i, r in self.regions.items() if i != ident})

    def copy_from(self, other):
        if not other.regions:
            raise ValueError("对照时相还没有可复制的多边形。")
        self.replace(dict(other.regions))


class Scene:
    def __init__(self, cat, idx):
        self.cat, self.idx = cat, idx
        self.key = cat.scenes[idx]["id"]
        self.files = cat.paths(idx)
        self.grid = check_grid(self.files)
        self.w, self.h = self.grid["width"], self.grid["height"]
        self.stamps = [(p.stat().st_size, p.stat().st_mtime_ns) for p in self.files]
        path = cat.labels(idx)
        self.rev = None
        phases = [None] * cat.count
        if path.exists():
            saved = load_json(path)
            if (
                saved.get("id") != self.key
                or saved.get("grid") != self.grid
                or saved.get("target") != cat.target
                or len(saved["layers"]) != cat.count
                or saved.get("files") != cat.scenes[idx]["files"]
                or saved.get("names") != cat.names
            ):
                raise ValueError("影像、时相、目标类别或网格与已存标注不一致，已保留原文件。")
            if [tuple(s) for s in saved["stamps"]] != self.stamps:
                raise ValueError("源影像文件已更换或修改，请核对原始数据后再使用此工程。")
            phases = saved["layers"]
            self.rev = saved["revision"]
        self.layers = [Layer(self.w, self.h, p) for p in phases]

    @property
    def finished(self):
        return all(layer.ready for layer in self.layers)

    def save(self):
        rev = uuid4().hex
        data = dict(
            id=self.key,
            revision=rev,
            grid=self.grid,
            names=self.cat.names,
            target=self.cat.target,
            stamps=self.stamps,
            files=self.cat.scenes[self.idx]["files"],
            layers=[a.dump() for a in self.layers],
        )
        write_json(self.cat.labels(self.idx), data)
        self.rev = rev
        return data
