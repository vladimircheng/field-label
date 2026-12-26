"""Binary raster export with exact XOR on pairwise valid pixels."""

import json
import os
import tempfile
from contextlib import ExitStack
from hashlib import sha256
from itertools import combinations
from pathlib import Path

import numpy as np
import rasterio
from affine import Affine
from rasterio.enums import MaskFlags
from rasterio.features import rasterize
from rasterio.windows import Window
from shapely.geometry import box, shape
from shapely.strtree import STRtree

from .catalog import load_json, pairs, phase, write_json


def windows(w, h):
    for y in range(0, h, 1024):
        for x in range(0, w, 1024):
            yield Window(x, y, min(1024, w - x), min(1024, h - y))


def valid_pixels(ds, win):
    return ds.dataset_mask(window=win) > 0


def raster_shapes(polygons):
    geoms = [shape(s) for s in polygons.values()]
    tree = STRtree(geoms)

    def draw(win):
        x, y, w, h = win.flatten()
        shapes = [geoms[k] for k in tree.query(box(x, y, x + w, y + h))]
        if not shapes:
            return np.zeros((h, w), "uint8")
        return rasterize(shapes, out_shape=(h, w), transform=Affine.translation(x, y), dtype="uint8")

    return draw


def write_mask(path, grid, make, description):
    w, h = grid["width"], grid["height"]
    kwargs = dict(width=w, height=h, count=1, dtype="uint8")
    tiff = path.suffix == ".tif"
    if tiff:
        kwargs.update(
            driver="GTiff",
            transform=Affine(*grid["transform"]),
            crs=grid["crs"],
            compress="deflate",
            tiled=True,
            blockxsize=512,
            blockysize=512,
            BIGTIFF="IF_SAFER",
        )
    else:
        kwargs.update(driver="PNG")
    path.parent.mkdir(exist_ok=True, parents=True)
    valid_count = positive = 0
    expected = sha256()
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".build-") as td:
        tmp = Path(td) / path.name
        with rasterio.open(tmp, "w", **kwargs) as dst:
            if tiff:
                dst.update_tags(
                    description=description, values="0=background or unchanged, 1=target or changed"
                )
            for win in windows(w, h):
                data, ok = make(win)
                data = np.where(ok, data, 0).astype("uint8")
                valid_count += int(ok.sum())
                positive += int(data.sum())
                dst.write(data, 1, window=win)
                if tiff:
                    dst.write_mask(ok, window=win)
                expected.update(data.tobytes())
                expected.update(np.packbits(ok).tobytes())
        actual = sha256()
        with rasterio.open(tmp) as ds:
            if ds.shape != (h, w) or ds.count != 1 or ds.dtypes != ("uint8",):
                raise ValueError("掩膜格式回读失败。")
            if tiff and (
                ds.crs != kwargs["crs"] or not ds.transform.almost_equals(kwargs["transform"], 1e-10)
            ):
                raise ValueError("掩膜空间参考回读不一致。")
            for win in windows(w, h):
                arr = ds.read(1, window=win)
                if arr.max() > 1:
                    raise ValueError("导出包含非二值像元。")
                actual.update(arr.tobytes())
                actual.update(np.packbits(valid_pixels(ds, win)).tobytes())
        if actual.digest() != expected.digest() or Path(str(tmp) + ".msk").exists():
            raise ValueError("掩膜或内部有效区回读失败。")
        if not valid_count:
            raise ValueError("没有共同有效像元。")
        os.replace(tmp, path)
    return dict(positive=positive, valid=valid_count, invalid=w * h - valid_count)


def export_scene(cat, idx, data, force=False):
    """One writer per project. Publish a report only for the complete saved revision."""
    files = cat.paths(idx)
    grid = data["grid"]
    if [(p.stat().st_size, p.stat().st_mtime_ns) for p in files] != [tuple(s) for s in data["stamps"]]:
        raise ValueError("影像在编辑时发生变化，请核对源文件。")
    stages = data["layers"]
    ready = [bool(a["polygons"]) or a["empty"] for a in stages]
    cache = cat.report(idx)
    old = load_json(cache).get("products", {}) if cache.exists() else {}
    outputs = {}
    with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True, GDAL_PAM_ENABLED="NO"), ExitStack() as stack:
        sources = [stack.enter_context(rasterio.open(p)) for p in files]
        geo = bool(grid["crs"]) or Affine(*grid["transform"]) != Affine.identity()
        use_tiff = geo or any(p.suffix.lower() in (".tif", ".tiff", ".jp2") for p in files)
        use_tiff |= any(MaskFlags.all_valid not in src.mask_flag_enums[0] for src in sources)
        ext = ".tif" if use_tiff else ".png"

        def path_for(key):
            if "_" in key:
                return cat.path("changes/" + key, idx, ext)
            return cat.path("masks/" + key if cat.change else "masks", idx, ext)

        hashes = [
            sha256(json.dumps([item, data["stamps"][i], data["target"]], sort_keys=True).encode()).hexdigest()
            for i, item in enumerate(stages)
        ]

        def build(key, token, callback, desc):
            path = path_for(key)
            previous = old.get(key, {})
            if (
                not force
                and path.is_file()
                and previous.get("digest") == token
                and (
                    previous.get("mtime_ns") == path.stat().st_mtime_ns
                    and previous.get("bytes") == path.stat().st_size
                )
            ):
                outputs[key] = previous
                return
            counts = write_mask(path, grid, callback, desc)
            outputs[key] = dict(
                file=path.relative_to(cat.root).as_posix(),
                digest=token,
                **counts,
                mtime_ns=path.stat().st_mtime_ns,
                bytes=path.stat().st_size,
            )

        for i, stage in enumerate(stages):
            if not ready[i]:
                continue
            draw = raster_shapes(stage["polygons"])
            build(
                phase(i),
                hashes[i],
                lambda win: (draw(win), valid_pixels(sources[i], win)),
                cat.target + " / " + cat.names[i],
            )
            if stage["polygons"] and outputs[phase(i)]["positive"] == 0:
                raise ValueError(f"{phase(i)} 的轮廓未覆盖有效像元，请检查位置。")

        for a, b in pairs(ready):
            key = phase(a) + "_" + phase(b)
            with rasterio.open(path_for(phase(a))) as x, rasterio.open(path_for(phase(b))) as y:

                def xor(win):
                    return (
                        x.read(1, window=win) ^ y.read(1, window=win),
                        valid_pixels(x, win) & valid_pixels(y, win),
                    )

                build(
                    key,
                    hashes[a] + hashes[b],
                    xor,
                    cat.target + " XOR " + cat.names[a] + " / " + cat.names[b],
                )
        # Remove only app-generated stale outputs belonging to this scene (e.g. after Undo).
        keys = [phase(i) for i in range(cat.count)]
        keys += [a + "_" + b for a, b in combinations(keys, 2)]
        for key in keys:
            if key not in outputs and key in old:
                path = path_for(key)
                if path.exists():
                    if (
                        old[key].get("mtime_ns") != path.stat().st_mtime_ns
                        or old[key].get("bytes") != path.stat().st_size
                    ):
                        raise ValueError(f"{path.name} 已被外部修改，请移出工程目录后重试。")
                    path.unlink()
    report = dict(
        id=data["id"],
        target=cat.target,
        revision=data["revision"],
        ready=ready,
        products=outputs,
        pairs=len(pairs(ready)),
        complete=all(ready),
        rule="binary XOR on intersection of valid masks",
        phase_names=cat.names,
    )
    write_json(cache, report)
    return report
