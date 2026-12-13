#!/usr/bin/env python3
"""Inspect DWG/DXF CAD files for DIALux building & room geometry extraction.

For .dwg files up to AC1027 (AutoCAD 2013/2014), automatically converts to .dxf via
AutoCAD 2014's headless `accoreconsole.exe` if present, then parses layers, bounding boxes,
closed polylines, arcs (door swings), and text labels using ezdxf.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path


def find_accore() -> Path:
    """Locate AutoCAD accoreconsole.exe via ACCORE_EXE env, PATH, or common install dirs."""
    env_p = os.environ.get("ACCORE_EXE")
    if env_p and Path(env_p).is_file():
        return Path(env_p)
    which_p = shutil.which("accoreconsole.exe")
    if which_p:
        return Path(which_p)
    patterns = [
        r"D:\Autodesk\AutoCAD *\accoreconsole.exe",
        r"C:\Program Files\Autodesk\AutoCAD *\accoreconsole.exe",
        r"D:\Program Files\Autodesk\AutoCAD *\accoreconsole.exe",
    ]
    for pat in patterns:
        matches = sorted(glob.glob(pat))
        if matches:
            return Path(matches[0])
    return Path(r"D:\Autodesk\AutoCAD 2014\accoreconsole.exe")


DEFAULT_ACCORE = find_accore()


def read_dwg_version(path: Path) -> str:
    with path.open("rb") as f:
        return f.read(6).decode("ascii", errors="ignore")


def dwg_to_dxf(dwg_path: Path, out_dxf: Path, accore: Path = DEFAULT_ACCORE) -> Path:
    """Convert DWG to DXF using AutoCAD accoreconsole.exe."""
    if not accore.exists():
        raise FileNotFoundError(f"AutoCAD core console not found at {accore}")

    ver = read_dwg_version(dwg_path)
    # AC1027 = AutoCAD 2013/2014; AC1032 = AutoCAD 2018+
    if ver > "AC1027":
        raise RuntimeError(
            f"DWG header {ver} is newer than AutoCAD 2014 (AC1027). "
            "Open in DIALux/AutoCAD and save as R2013 DWG or DXF first."
        )

    out_dxf.parent.mkdir(parents=True, exist_ok=True)
    if out_dxf.exists():
        out_dxf.unlink()

    with tempfile.NamedTemporaryFile("w", suffix=".scr", delete=False, encoding="ascii") as scr:
        scr_path = Path(scr.name)
        scr.write(f'._DXFOUT\n"{out_dxf}"\n16\n._QUIT\n_Y\n')

    try:
        proc = subprocess.run(
            [str(accore), "/i", str(dwg_path), "/s", str(scr_path)],
            capture_output=True,
            timeout=45,
        )
        if not out_dxf.exists():
            out_txt = proc.stdout.decode("utf-16le", errors="ignore") + proc.stderr.decode("utf-8", errors="ignore")
            raise RuntimeError(
                f"accoreconsole DXFOUT failed (code={proc.returncode}). "
                f"Save the DWG as DXF in AutoCAD first, then inspect the .dxf directly. Log: {out_txt.strip()[-300:]}"
            )
    finally:
        scr_path.unlink(missing_ok=True)

    return out_dxf


def inspect_dxf(dxf_path: Path, layer_pattern: str | None = None, show_all: bool = False) -> dict:
    """Extract layers, entity counts, bounding box, text labels, and closed polylines."""
    import re
    import ezdxf

    doc = ezdxf.readfile(str(dxf_path))
    msp = doc.modelspace()
    layer_rx = re.compile(layer_pattern, re.IGNORECASE) if layer_pattern else None

    entity_counts: Counter[str] = Counter()
    layer_counts: Counter[str] = Counter()
    layer_bounds: dict[str, list[float]] = {}
    texts: list[dict] = []
    closed_polys: list[dict] = []
    lines_out: list[dict] = []
    xs: list[float] = []
    ys: list[float] = []

    def add_pt(layer: str, x: float, y: float) -> None:
        xs.append(x)
        ys.append(y)
        b = layer_bounds.get(layer)
        if b is None:
            layer_bounds[layer] = [x, y, x, y]
        else:
            b[0] = min(b[0], x)
            b[1] = min(b[1], y)
            b[2] = max(b[2], x)
            b[3] = max(b[3], y)

    for e in msp:
        etype = e.dxftype()
        layer = getattr(e.dxf, "layer", "0")
        if layer_rx and not layer_rx.search(layer):
            continue
        entity_counts[etype] += 1
        layer_counts[layer] += 1

        if etype == "LINE":
            sx, sy = round(e.dxf.start.x, 3), round(e.dxf.start.y, 3)
            ex, ey = round(e.dxf.end.x, 3), round(e.dxf.end.y, 3)
            add_pt(layer, sx, sy)
            add_pt(layer, ex, ey)
            if layer_rx or show_all:
                lines_out.append({"layer": layer, "start": [sx, sy], "end": [ex, ey]})
        elif etype == "LWPOLYLINE":
            pts = [(round(p[0], 3), round(p[1], 3)) for p in e.get_points("xy")]
            for px, py in pts:
                add_pt(layer, px, py)
            if e.closed and len(pts) >= 3:
                pxs = [p[0] for p in pts]
                pys = [p[1] for p in pts]
                closed_polys.append({
                    "layer": layer,
                    "points": pts,
                    "bbox": [min(pxs), min(pys), max(pxs), max(pys)],
                })
        elif etype in ("ARC", "CIRCLE"):
            add_pt(layer, e.dxf.center.x, e.dxf.center.y)
        elif etype in ("TEXT", "MTEXT"):
            txt = e.dxf.text if etype == "TEXT" else e.text
            ins = e.dxf.insert
            add_pt(layer, ins.x, ins.y)
            texts.append({"layer": layer, "text": txt.strip(), "pos": [round(ins.x, 3), round(ins.y, 3)]})

    bbox = None
    if xs and ys:
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        bbox = {
            "min": [round(min_x, 3), round(min_y, 3)],
            "max": [round(max_x, 3), round(max_y, 3)],
            "span": [round(max_x - min_x, 3), round(max_y - min_y, 3)],
        }

    layer_summary = {
        k: {
            "count": v,
            "bbox": [round(c, 3) for c in layer_bounds[k]] if k in layer_bounds else None,
        }
        for k, v in layer_counts.most_common(60)
    }

    poly_limit = None if (show_all or layer_rx) else 25
    text_limit = None if (show_all or layer_rx) else 80
    result = {
        "file": str(dxf_path),
        "insunits": doc.header.get("$INSUNITS", None),
        "bbox": bbox,
        "entity_counts": dict(entity_counts),
        "layers": layer_summary,
        "closed_polylines_count": len(closed_polys),
        "closed_polylines": closed_polys[:poly_limit],
        "texts": texts[:text_limit],
    }
    if lines_out:
        result["lines"] = lines_out[: (None if show_all else 200)]
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect DWG/DXF CAD geometry for DIALux")
    parser.add_argument("input", help="Path to .dwg or .dxf")
    parser.add_argument("--dxf-out", default=None, help="Optional path to save converted DXF")
    parser.add_argument("--layer", default=None, help="Regex filter on layer names (also outputs lines & all polylines)")
    parser.add_argument("--all", action="store_true", help="Do not truncate polylines/texts/lines")
    args = parser.parse_args()

    src = Path(args.input)
    if not src.exists():
        print(json.dumps({"error": f"File not found: {src}"}))
        return 1

    if src.suffix.lower() == ".dwg":
        out = Path(args.dxf_out) if args.dxf_out else src.with_suffix(".converted.dxf")
        try:
            dxf = dwg_to_dxf(src, out)
        except Exception as exc:
            print(json.dumps({"error": str(exc), "dwg_version": read_dwg_version(src)}, ensure_ascii=False, indent=2))
            return 2
    else:
        dxf = src

    info = inspect_dxf(dxf, layer_pattern=args.layer, show_all=args.all)
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
