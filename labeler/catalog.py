"""Match scenes by stable IDs, never by position in a directory listing."""

import json
import os
import re
import unicodedata
import uuid
import warnings
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

import rasterio
from rasterio.errors import NotGeoreferencedWarning

EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".jp2"}
FORMAT = "field-label/1"
warnings.filterwarnings("ignore", category=NotGeoreferencedWarning)


def write_json(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    temp = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("x", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def norm(s):
    return unicodedata.normalize("NFC", s).casefold()


def safe_relative(s):
    if not s or Path(s).is_absolute() or Path(s).drive or ".." in Path(s).parts or not Path(s).name:
        raise ValueError("工程包含非法相对路径")
    return s


@dataclass(frozen=True)
class Scan:
    folders: list
    scenes: list
    missing: list
    counts: list
    rule: str


def scan_folders(folders, strip=False):
    roots = [Path(s).expanduser().resolve() for s in folders]
    if not roots or len(set(roots)) != len(roots):
        raise ValueError("每个时相都需要选择不同的影像文件夹。")
    groups = []
    for i, root in enumerate(roots, 1):
        if not root.is_dir():
            raise ValueError(f"T{i} 文件夹不存在，检查路径和硬盘。")
        files = {}
        skip = {}
        for p in root.rglob("*"):
            if not p.is_file() or p.suffix.lower() not in EXT:
                continue
            rel = p.relative_to(root)
            if any(x.startswith(".") for x in rel.parts):
                continue
            if p.parent not in skip:
                skip[p.parent] = any(
                    (a / "field-label.json").is_file() for a in list(p.parents)[: len(rel.parts)]
                )
            if skip[p.parent]:
                continue
            key = rel.with_suffix("")
            if strip:
                pattern = r"(?:t\d{1,3}|(?:19|20)\d{2}(?:[._-]?\d{2}[._-]?\d{2})?)"
                clean = re.sub(rf"^{pattern}[_\-. ]+|[_\-. ]+{pattern}$", "", key.name, flags=re.I)
                if clean:
                    key = key.with_name(clean)
            k = norm(key.as_posix())
            if k in files:
                raise ValueError(f"T{i} 匹配名重复，不能自动配对\n{files[k][1]}\n{rel}")
            files[k] = (key.as_posix(), rel.as_posix())
        if not files:
            raise ValueError(f"T{i} 没有找到影像。支持 TIFF、PNG、JPEG、BMP、JP2。")
        groups.append(files)
    keys = set.intersection(*(set(g) for g in groups))
    rule = "去除首尾日期或 T 编号" if strip else "相对子目录和文件主名相同"
    if not keys and all(len(g) == 1 for g in groups):
        groups = [{"single": next(iter(g.values()))} for g in groups]
        keys = {"single"}
        rule = "每个文件夹仅一张，按单景配对，请核对文件名"
    absent = []
    for k in sorted(set.union(*(set(g) for g in groups)) - keys):
        absent.append(
            {
                "name": next(g[k][0] for g in groups if k in g),
                "missing": [i + 1 for i, g in enumerate(groups) if k not in g],
            }
        )
    rows = [{"id": groups[0][k][0], "files": [g[k][1] for g in groups]} for k in sorted(keys)]
    return Scan([str(f) for f in roots], rows, absent, [len(g) for g in groups], rule)


def read_grid(p):
    with rasterio.open(p) as src:
        return dict(
            width=src.width,
            height=src.height,
            transform=list(src.transform)[:6],
            crs=src.crs.to_wkt() if src.crs else None,
        )


def check_grid(paths):
    ref = read_grid(paths[0])
    for idx, p in enumerate(paths[1:], 2):
        b = read_grid(p)
        if (b["height"], b["width"]) != (ref["height"], ref["width"]):
            raise ValueError(f"T{idx} 与 T1 尺寸不同，请先配准并裁成同一网格。\n{p.name}")
        if ref["crs"] != b["crs"] or not same_transform(ref["transform"], b["transform"]):
            raise ValueError(f"T{idx} 与 T1 的坐标系或像元网格不同。请先配准，未进行强制缩放。\n{p.name}")
    return ref


def same_transform(a, b):
    tol = max(1.0e-12, min(abs(a[0]) + abs(a[1]), abs(a[3]) + abs(a[4])) * 1.0e-6)
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def phase(i):
    return f"T{i + 1:02d}"


def pairs(ready):
    return list(combinations([i for i, flag in enumerate(ready) if flag], 2))


class Catalog:
    def __init__(self, file):
        self.file = Path(file).resolve()
        self.root = self.file.parent
        cfg = load_json(self.file)
        if cfg.get("format") != FORMAT:
            raise ValueError("无法识别的标注工程。请选择 field-label.json。")
        self.folders = [Path(f).resolve() for f in cfg["folders"]]
        self.names = cfg["names"]
        self.target = cfg["target"]
        self.scenes = cfg["scenes"]
        self.count = len(self.folders)
        self.change = self.count > 1
        if not self.scenes or not self.count or len(self.names) != self.count:
            raise ValueError("工程缺少影像或时相。")
        ids = set()
        for row in self.scenes:
            k = norm(safe_relative(row["id"]))
            if k in ids or len(row["files"]) != self.count:
                raise ValueError("工程中存在重复或缺失的时相影像。")
            ids.add(k)
            for rel in row["files"]:
                safe_relative(rel)
        self.state = self.root / "progress.json"

    @classmethod
    def create(cls, scan, names, target, parent):
        target = target.strip()
        names = [v.strip() for v in names]
        if not target or not all(names) or len(names) != len(scan.folders) or len(set(names)) != len(names):
            raise ValueError("请输入目标类别，并为每期填写不同名称。")
        if not scan.scenes:
            raise ValueError("未匹配到完整的影像组。")
        parent = Path(parent).expanduser().resolve()
        if any(parent.is_relative_to(Path(f)) for f in scan.folders):
            raise ValueError("请将工程保存到影像文件夹之外，以免混入原始数据。")
        first = scan.scenes[0]
        check_grid([Path(p) / f for p, f in zip(scan.folders, first["files"])])
        slug = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", target)[:40].strip(". ") or "目标"
        prefix = ("变化检测_" if len(names) > 1 else "语义分割_") + slug
        root = parent / prefix
        i = 1
        while root.exists():
            i += 1
            root = parent / (prefix + f"_{i}")
        root.mkdir(parents=True)
        file = root / "field-label.json"
        write_json(
            file,
            dict(
                format=FORMAT,
                mode="change" if len(names) > 1 else "semantic",
                target=target,
                folders=scan.folders,
                names=names,
                scenes=scan.scenes,
                unmatched=scan.missing,
                matching=scan.rule,
            ),
        )
        return cls(file)

    def paths(self, idx):
        return [p / f for p, f in zip(self.folders, self.scenes[idx]["files"])]

    def path(self, folder, idx, ext):
        return self.root / folder / (self.scenes[idx]["id"] + ext)

    def labels(self, idx):
        return self.path("annotations", idx, ".json")

    def report(self, idx):
        return self.path("reports", idx, ".json")
