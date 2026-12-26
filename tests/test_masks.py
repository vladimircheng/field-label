import os
import tempfile
import unittest
import warnings
from itertools import combinations
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image
from rasterio.errors import NotGeoreferencedWarning
from rasterio.features import rasterize
from rasterio.transform import from_origin
from shapely.geometry import Polygon, box

from labeler.catalog import Catalog, check_grid, load_json, phase, scan_folders
from labeler.export import export_scene
from labeler.project import Scene

os.environ.setdefault("GDAL_PAM_ENABLED", "NO")


class Pipeline(unittest.TestCase):
    def setUp(self):
        warnings.filterwarnings("ignore", category=NotGeoreferencedWarning)
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.folders = [self.root / str(year) for year in (2018, 2019, 2021, 2024)]
        for folder in self.folders:
            folder.mkdir()

    def png(self, i, filename="a.png", w=90, h=72):
        p = self.folders[i] / filename
        p.parent.mkdir(exist_ok=True, parents=True)
        Image.new("RGB", (w, h), (40, 70, 90)).save(p)
        return p

    def make(self, n=3, **kwargs):
        for i in range(n):
            self.png(i, **kwargs)
        return Catalog.create(
            scan_folders(self.folders[:n]), [p.name for p in self.folders[:n]], "建筑", self.root
        )

    def geodata(self, i, offset=0):
        path = self.folders[i] / "test.tif"
        arr = np.full((72, 90), 2000, "uint16")
        arr[:, i * 5 : i * 5 + 5] = 0
        with rasterio.open(
            path,
            "w",
            driver="GTiff",
            dtype="uint16",
            count=1,
            height=72,
            width=90,
            crs="EPSG:32651",
            nodata=0,
            transform=from_origin(500000 + offset, 4600000, 3, 3),
        ) as f:
            f.write(arr, 1)
        return path

    def pixels(self, cat, report, key):
        p = cat.root / report["products"][key]["file"]
        with rasterio.open(p) as ds:
            out = ds.read(1)
            self.assertTrue(set(np.unique(out)) <= {0, 1})
            self.assertEqual(ds.count, 1)
            return out

    def test_three_dates_xor_and_restore(self):
        cat = self.make()
        scene = Scene(cat, 0)
        expected = []
        for i, layer in enumerate(scene.layers):
            layer.stroke(box(10 * i, 10, 10 * i + 20, 30), "new", 0)
            mask = np.zeros((72, 90), "uint8")
            mask[10:30, 10 * i : 10 * i + 20] = 1
            expected.append(mask)
        data = scene.save()
        report = export_scene(cat, 0, data)
        self.assertEqual(report["pairs"], 3)
        self.assertEqual(len(report["products"]), 6)
        self.assertTrue(report["complete"])
        for i, m in enumerate(expected):
            np.testing.assert_array_equal(self.pixels(cat, report, phase(i)), m)
        for i, j in combinations(range(3), 2):
            key = phase(i) + "_" + phase(j)
            np.testing.assert_array_equal(self.pixels(cat, report, key), expected[i] ^ expected[j])
        self.assertEqual(report, export_scene(cat, 0, data))
        reopened = Scene(Catalog(cat.file), 0)
        self.assertEqual(reopened.rev, scene.rev)
        self.assertTrue(reopened.layers[1].regions[1].geom.equals(box(10, 10, 30, 30)))
        reopened.layers[0].delete(1)
        result = export_scene(cat, 0, reopened.save())
        self.assertEqual(result["pairs"], 1)
        self.assertTrue((cat.root / "changes/T02_T03/a.png").is_file())
        self.assertFalse((cat.root / "changes/T01_T02/a.png").exists())
        self.assertFalse((cat.root / "masks/T01/a.png").exists())

    def test_semantic_union_holes_nested_paths_and_undo(self):
        cat = self.make(1, filename="子区/01.tile.png")
        s = Scene(cat, 0)
        a = s.layers[0]
        a.stroke(box(0, 0, 20, 20), "new", 0)
        a.stroke(box(5, 5, 15, 15), "minus", 1)
        a.stroke(box(10, 0, 30, 20), "new", 0)
        a.stroke(box(20, 0, 40, 20), "plus", 2)
        self.assertTrue(a.travel(True))
        self.assertTrue(a.travel(False))
        r = export_scene(cat, 0, s.save())
        self.assertEqual(r["pairs"], 0)
        self.assertFalse((cat.root / "changes").exists())
        self.assertTrue((cat.root / "masks/子区/01.tile.png").exists())
        self.assertEqual(self.pixels(cat, r, "T01").sum(), 750)
        with self.assertRaises(ValueError):
            a.stroke(Polygon([(0, 0), (5, 5), (5, 0), (0, 5)]), "new", 0)

    def test_unmarked_empty_copy_and_four_dates(self):
        cat = self.make(4)
        s = Scene(cat, 0)
        a, b, c, d = s.layers
        a.stroke(box(1, 1, 9, 9), "new", 0)
        b.copy_from(a)
        c.replace({}, True)
        r = export_scene(cat, 0, s.save())
        self.assertEqual(r["pairs"], 3)
        self.assertFalse(r["complete"])
        self.assertNotIn("T04", r["products"])
        self.assertFalse(self.pixels(cat, r, "T01_T02").any())
        self.assertEqual(self.pixels(cat, r, "T01_T03").sum(), 64)
        b.update(1, box(1, 1, 10, 10))
        self.assertEqual(a.regions[1].geom.area, 64)
        d.replace({}, True)
        r = export_scene(cat, 0, s.save())
        self.assertEqual(r["pairs"], 6)
        self.assertTrue(r["complete"])
        self.assertFalse(self.pixels(cat, r, "T03_T04").any())
        self.assertEqual(self.pixels(cat, r, "T01_T02").sum(), 17)

    def test_geo_validity_and_grid_mismatch(self):
        paths = [self.geodata(i) for i in range(2)]
        cat = Catalog.create(scan_folders(self.folders[:2]), ["one", "two"], "水体", self.root)
        s = Scene(cat, 0)
        s.layers[0].stroke(box(0, 0, 90, 72), "new", 0)
        s.layers[1].replace({}, True)
        r = export_scene(cat, 0, s.save())
        self.assertEqual(r["products"]["T01_T02"]["valid"], 80 * 72)
        with rasterio.open(cat.root / "changes/T01_T02/test.tif") as ds:
            self.assertEqual(ds.crs.to_epsg(), 32651)
            self.assertEqual(ds.transform, from_origin(500000, 4600000, 3, 3))
            self.assertFalse(ds.dataset_mask()[:, :10].any())
            self.assertTrue((ds.read(1)[:, 10:] == 1).all())
            self.assertFalse(ds.read(1)[:, :10].any())
        with self.assertRaises(ValueError):
            check_grid([paths[0], self.geodata(2, offset=0.5)])
        with self.assertRaises(ValueError):
            check_grid([paths[0], self.png(3)])

    def test_normalization_missing_and_duplicate(self):
        self.png(0, "north/2018_A.png")
        self.png(1, "north/a_2019-07-29.jpg")
        self.png(0, "south/b.png")
        scan = scan_folders(self.folders[:2], strip=True)
        self.assertEqual(len(scan.scenes), 1)
        self.assertEqual(scan.scenes[0]["id"], "north/A")
        self.assertEqual(scan.missing, [dict(name="south/b", missing=[2])])
        self.png(0, "north/A.jpg")
        with self.assertRaises(ValueError):
            scan_folders(self.folders[:2], strip=True)
        with self.assertRaises(ValueError):
            scan_folders([self.folders[1]] * 2)

    def test_lone_pair_dims_and_file_replacement(self):
        path = self.png(0, "early.png")
        self.png(1, "late.png", w=91)
        scan = scan_folders(self.folders[:2])
        self.assertIn("单景", scan.rule)
        with self.assertRaises(ValueError):
            Catalog.create(scan, ["A", "B"], "测试", self.root)
        self.png(1, "late.png")
        cat = Catalog.create(scan, ["A", "B"], "测试", self.root)
        s = Scene(cat, 0)
        data = s.save()
        stamp = path.stat().st_mtime_ns
        os.utime(path, ns=(stamp, stamp + 2_000_000_000))
        with self.assertRaises(ValueError):
            Scene(cat, 0)
        with self.assertRaises(ValueError):
            export_scene(cat, 0, data)

    def test_no_seam_over_tile_boundaries(self):
        cat = self.make(2, w=1491, h=1206)
        s = Scene(cat, 0)
        poly = Polygon([(120, 140), (1400, 490), (1211, 1180), (600, 1108)])
        s.layers[0].stroke(poly, "new", 0)
        s.layers[1].replace({}, True)
        r = export_scene(cat, 0, s.save())
        np.testing.assert_array_equal(
            self.pixels(cat, r, "T01_T02"), rasterize([poly], out_shape=(1206, 1491))
        )
        self.assertEqual(load_json(cat.report(0))["revision"], s.rev)
