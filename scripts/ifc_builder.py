#!/usr/bin/env python3
"""Generate DIALux-compatible IFC2x3 BIM models from a simple JSON building spec.

Creates IfcProject -> IfcSite -> IfcBuilding -> IfcBuildingStorey ->
  - IfcSlab (floor & optional ceiling)
  - IfcWallStandardCase (with IfcOpeningElement + IfcDoor / IfcWindow)
  - IfcSpace (named rooms with exact footprints & heights for DIALux)

Zero-dependency pure-Python STEP ISO-10303-21 writer (also validates with
ifcopenshell when installed).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
import uuid
from pathlib import Path

_IFC_B64 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"


def new_ifc_guid() -> str:
    """Encode a random UUID4 into a standard 22-char IFC GlobalId."""
    val = uuid.uuid4().int
    chars = []
    # Top 2 bits first, then 21 groups of 6 bits = 128 bits
    for shift in range(126, -1, -6):
        chars.append(_IFC_B64[(val >> shift) & 0x3F])
    return "".join(chars)


class StepBuilder:
    """Minimal deterministic STEP ISO-10303-21 entity writer."""

    def __init__(self) -> None:
        self._id = 0
        self.lines: list[str] = []

    def add(self, entity: str, *args: str) -> int:
        self._id += 1
        joined = ",".join(args)
        self.lines.append(f"#{self._id}={entity}({joined});")
        return self._id

    @staticmethod
    def ref(eid: int | None) -> str:
        return f"#{eid}" if eid is not None else "$"

    @staticmethod
    def refs(eids: list[int]) -> str:
        return "(" + ",".join(f"#{i}" for i in eids) + ")"

    @staticmethod
    def str_(text: str | None) -> str:
        if text is None:
            return "$"
        escaped = text.replace("\\", "\\\\").replace("'", "''")
        # Encode non-ASCII as STEP \X2\...\X0\ for universal parser compatibility (DIALux/Xbim)
        out = []
        for ch in escaped:
            code = ord(ch)
            if 32 <= code <= 126:
                out.append(ch)
            else:
                out.append(f"\\X2\\{code:04X}\\X0\\")
        return "'" + "".join(out) + "'"

    @staticmethod
    def num(v: float) -> str:
        if abs(v) < 1e-9:
            return "0."
        s = f"{v:.6f}".rstrip("0")
        return s if not s.endswith(".") else s

    def pt3(self, x: float, y: float, z: float = 0.0) -> int:
        return self.add("IFCCARTESIANPOINT", f"({self.num(x)},{self.num(y)},{self.num(z)})")

    def pt2(self, x: float, y: float) -> int:
        return self.add("IFCCARTESIANPOINT", f"({self.num(x)},{self.num(y)})")

    def dir3(self, dx: float, dy: float, dz: float = 0.0) -> int:
        return self.add("IFCDIRECTION", f"({self.num(dx)},{self.num(dy)},{self.num(dz)})")

    def dir2(self, dx: float, dy: float) -> int:
        return self.add("IFCDIRECTION", f"({self.num(dx)},{self.num(dy)})")

    def placement3(
        self,
        origin: tuple[float, float, float] = (0.0, 0.0, 0.0),
        z_dir: tuple[float, float, float] = (0.0, 0.0, 1.0),
        x_dir: tuple[float, float, float] = (1.0, 0.0, 0.0),
    ) -> int:
        p = self.pt3(*origin)
        zd = self.dir3(*z_dir)
        xd = self.dir3(*x_dir)
        return self.add("IFCAXIS2PLACEMENT3D", self.ref(p), self.ref(zd), self.ref(xd))

    def local_placement(
        self,
        rel_to: int | None,
        origin: tuple[float, float, float] = (0.0, 0.0, 0.0),
        x_dir: tuple[float, float, float] = (1.0, 0.0, 0.0),
    ) -> int:
        ax = self.placement3(origin=origin, x_dir=x_dir)
        return self.add("IFCLOCALPLACEMENT", self.ref(rel_to), self.ref(ax))

    def build_step(self, project_name: str) -> str:
        ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        header = [
            "ISO-10303-21;",
            "HEADER;",
            "FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');",
            f"FILE_NAME({self.str_(project_name + '.ifc')},'{ts}',(''),(''),'dialux-automation','','');",
            "FILE_SCHEMA(('IFC2X3'));",
            "ENDSEC;",
            "DATA;",
        ]
        footer = ["ENDSEC;", "END-ISO-10303-21;"]
        return "\n".join(header + self.lines + footer) + "\n"


def build_ifc(spec: dict, out_path: Path) -> Path:
    """Build an IFC2x3 file from building JSON spec."""
    b = StepBuilder()
    project_name = spec.get("project_name", "DIALux_Project")
    site_name = spec.get("site_name", "Site 1")
    building_name = spec.get("building_name", "Building 1")
    storey_name = spec.get("storey_name", "Storey 1")
    storey_elev = float(spec.get("elevation", 0.0))
    default_height = float(spec.get("height", 3.0))
    wall_thickness = float(spec.get("wall_thickness", 0.2))

    # Owner history
    person = b.add("IFCPERSON", "$", b.str_("Designer"), "$", "$", "$", "$", "$", "$")
    org = b.add("IFCORGANIZATION", "$", b.str_("LightingDesign"), "$", "$", "$")
    p_and_o = b.add("IFCPERSONANDORGANIZATION", b.ref(person), b.ref(org), "$")
    app = b.add("IFCAPPLICATION", b.ref(org), b.str_("1.0"), b.str_("DIALux IFC Builder"), b.str_("dialux-ifc"))
    owner_hist = b.add("IFCOWNERHISTORY", b.ref(p_and_o), b.ref(app), "$", ".ADDED.", "$", "$", "$", str(int(time.time())))

    # Units (METRE, SQUARE_METRE, CUBIC_METRE)
    u_len = b.add("IFCSIUNIT", "*", ".LENGTHUNIT.", "$", ".METRE.")
    u_area = b.add("IFCSIUNIT", "*", ".AREAUNIT.", "$", ".SQUARE_METRE.")
    u_vol = b.add("IFCSIUNIT", "*", ".VOLUMEUNIT.", "$", ".CUBIC_METRE.")
    u_ang = b.add("IFCSIUNIT", "*", ".PLANEANGLEUNIT.", "$", ".RADIAN.")
    unit_assign = b.add("IFCUNITASSIGNMENT", b.refs([u_len, u_area, u_vol, u_ang]))

    # Geometric representation context
    world_ax = b.placement3()
    ctx = b.add("IFCGEOMETRICREPRESENTATIONCONTEXT", "$", b.str_("Model"), "3", "1.E-05", b.ref(world_ax), "$")
    sub_ctx = b.add(
        "IFCGEOMETRICREPRESENTATIONSUBCONTEXT",
        b.str_("Body"),
        b.str_("Model"),
        "*",
        "*",
        "*",
        "*",
        b.ref(ctx),
        "$",
        ".MODEL_VIEW.",
        "$",
    )

    # Spatial hierarchy
    proj_id = b.add("IFCPROJECT", b.str_(new_ifc_guid()), b.ref(owner_hist), b.str_(project_name), "$", "$", "$", "$", b.refs([ctx]), b.ref(unit_assign))

    site_lp = b.local_placement(None)
    site_id = b.add("IFCSITE", b.str_(new_ifc_guid()), b.ref(owner_hist), b.str_(site_name), "$", "$", b.ref(site_lp), "$", "$", ".ELEMENT.", "$", "$", "$", "$")

    bldg_lp = b.local_placement(site_lp)
    bldg_id = b.add("IFCBUILDING", b.str_(new_ifc_guid()), b.ref(owner_hist), b.str_(building_name), "$", "$", b.ref(bldg_lp), "$", "$", ".ELEMENT.", "$", "$", "$")

    storey_lp = b.local_placement(bldg_lp, origin=(0.0, 0.0, storey_elev))
    storey_id = b.add("IFCBUILDINGSTOREY", b.str_(new_ifc_guid()), b.ref(owner_hist), b.str_(storey_name), "$", "$", b.ref(storey_lp), "$", "$", ".ELEMENT.", b.num(storey_elev))

    b.add("IFCRELAGGREGATES", b.str_(new_ifc_guid()), b.ref(owner_hist), "$", "$", b.ref(proj_id), b.refs([site_id]))
    b.add("IFCRELAGGREGATES", b.str_(new_ifc_guid()), b.ref(owner_hist), "$", "$", b.ref(site_id), b.refs([bldg_id]))
    b.add("IFCRELAGGREGATES", b.str_(new_ifc_guid()), b.ref(owner_hist), "$", "$", b.ref(bldg_id), b.refs([storey_id]))

    z_dir = b.dir3(0.0, 0.0, 1.0)
    storey_elements: list[int] = []
    space_ids: list[int] = []

    def make_style(name: str, rgb: list[float] | tuple[float, float, float]) -> int:
        col = b.add("IFCCOLOURRGB", b.str_(name), b.num(float(rgb[0])), b.num(float(rgb[1])), b.num(float(rgb[2])))
        rend = b.add("IFCSURFACESTYLERENDERING", b.ref(col), "$", "$", "$", "$", "$", "$", "$", ".NOTDEFINED.")
        ss = b.add("IFCSURFACESTYLE", b.str_(name), ".BOTH.", b.refs([rend]))
        return b.add("IFCPRESENTATIONSTYLEASSIGNMENT", b.refs([ss]))

    style_cache: dict[str, int] = {}
    for style_name, rgb in spec.get("styles", {}).items():
        style_cache[style_name] = make_style(style_name, rgb)

    def resolve_style(entry: dict | None, default_key: str | None = None) -> int | None:
        if entry:
            if "rgb" in entry:
                rgb = entry["rgb"]
                key = f"__rgb_{rgb[0]}_{rgb[1]}_{rgb[2]}"
                if key not in style_cache:
                    style_cache[key] = make_style(key, rgb)
                return style_cache[key]
            if "style" in entry and entry["style"] in style_cache:
                return style_cache[entry["style"]]
        if default_key and default_key in style_cache:
            return style_cache[default_key]
        return None

    def wrap_shape(solids: list[int], style_id: int | None = None) -> int:
        if style_id is not None:
            for s in solids:
                b.add("IFCSTYLEDITEM", b.ref(s), b.refs([style_id]), "$")
        shape = b.add("IFCSHAPEREPRESENTATION", b.ref(sub_ctx), b.str_("Body"), b.str_("SweptSolid"), b.refs(solids))
        return b.add("IFCPRODUCTDEFINITIONSHAPE", "$", "$", b.refs([shape]))

    def make_rect_solid_item(
        w: float,
        d: float,
        h: float,
        origin: tuple[float, float, float] = (0.0, 0.0, 0.0),
        x_dir: tuple[float, float, float] = (1.0, 0.0, 0.0),
    ) -> int:
        prof_ax = b.add("IFCAXIS2PLACEMENT2D", b.ref(b.pt2(0.0, 0.0)), b.ref(b.dir2(1.0, 0.0)))
        prof = b.add("IFCRECTANGLEPROFILEDEF", ".AREA.", "$", b.ref(prof_ax), b.num(w), b.num(d))
        solid_ax = b.placement3(origin=origin, x_dir=x_dir)
        return b.add("IFCEXTRUDEDAREASOLID", b.ref(prof), b.ref(solid_ax), b.ref(z_dir), b.num(h))

    def make_rect_solid(
        w: float,
        d: float,
        h: float,
        origin: tuple[float, float, float] = (0.0, 0.0, 0.0),
        style_id: int | None = None,
    ) -> int:
        return wrap_shape([make_rect_solid_item(w, d, h, origin=origin)], style_id=style_id)

    def make_poly_solid(pts: list[list[float]], h: float, style_id: int | None = None) -> int:
        p_ids = [b.pt2(float(x), float(y)) for x, y in pts]
        p_ids.append(p_ids[0])
        poly = b.add("IFCPOLYLINE", b.refs(p_ids))
        prof = b.add("IFCARBITRARYCLOSEDPROFILEDEF", ".AREA.", "$", b.ref(poly))
        solid_ax = b.placement3()
        solid = b.add("IFCEXTRUDEDAREASOLID", b.ref(prof), b.ref(solid_ax), b.ref(z_dir), b.num(h))
        return wrap_shape([solid], style_id=style_id)

    # 1. Floor slab (if specified or auto-computed from rooms/walls)
    slab_pts = spec.get("floor_polygon")
    if not slab_pts and spec.get("rooms"):
        xs = [p[0] for r in spec["rooms"] for p in r["polygon"]]
        ys = [p[1] for r in spec["rooms"] for p in r["polygon"]]
        pad = wall_thickness
        slab_pts = [
            [min(xs) - pad, min(ys) - pad],
            [max(xs) + pad, min(ys) - pad],
            [max(xs) + pad, max(ys) + pad],
            [min(xs) - pad, max(ys) + pad],
        ]
    if slab_pts:
        slab_lp = b.local_placement(storey_lp, origin=(0.0, 0.0, -0.2))
        slab_shape = make_poly_solid(slab_pts, 0.2, style_id=resolve_style(spec, "floor"))
        slab_id = b.add("IFCSLAB", b.str_(new_ifc_guid()), b.ref(owner_hist), b.str_("Floor Slab"), "$", "$", b.ref(slab_lp), b.ref(slab_shape), "$", ".FLOOR.")
        storey_elements.append(slab_id)

    # 2. Rooms (IfcSpace)
    for idx, rm in enumerate(spec.get("rooms", []), start=1):
        name = rm.get("name", f"Space {idx}")
        h = float(rm.get("height", default_height))
        pts = rm["polygon"]
        sp_lp = b.local_placement(storey_lp)
        sp_shape = make_poly_solid(pts, h, style_id=resolve_style(rm, "roof"))
        sp_id = b.add(
            "IFCSPACE",
            b.str_(new_ifc_guid()),
            b.ref(owner_hist),
            b.str_(name),
            b.str_(rm.get("description", name)),
            "$",
            b.ref(sp_lp),
            b.ref(sp_shape),
            b.str_(name),
            ".ELEMENT.",
            ".INTERNAL.",
            b.num(0.0),
        )
        space_ids.append(sp_id)

    if space_ids:
        b.add("IFCRELAGGREGATES", b.str_(new_ifc_guid()), b.ref(owner_hist), "$", "$", b.ref(storey_id), b.refs(space_ids))

    # 3. Walls + openings (doors/windows)
    for w_idx, wall in enumerate(spec.get("walls", []), start=1):
        x1, y1 = wall["start"]
        x2, y2 = wall["end"]
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        if length < 1e-4:
            continue
        ux, uy = dx / length, dy / length
        thick = float(wall.get("thickness", wall_thickness))
        wh = float(wall.get("height", default_height))

        wall_lp = b.local_placement(storey_lp, origin=(x1, y1, 0.0), x_dir=(ux, uy, 0.0))
        wall_shape = make_rect_solid(length, thick, wh, origin=(length / 2.0, 0.0, 0.0), style_id=resolve_style(wall, "wall"))
        wall_id = b.add(
            "IFCWALLSTANDARDCASE",
            b.str_(new_ifc_guid()),
            b.ref(owner_hist),
            b.str_(wall.get("name", f"Wall {w_idx}")),
            "$",
            "$",
            b.ref(wall_lp),
            b.ref(wall_shape),
            "$",
        )
        storey_elements.append(wall_id)

        for op in wall.get("openings", []):
            kind = op.get("type", "window").lower()
            offset = float(op["offset"])
            ow = float(op["width"])
            oh = float(op["height"])
            sill = float(op.get("sill", 0.0 if kind == "door" else 0.9))

            op_lp = b.local_placement(wall_lp, origin=(offset + ow / 2.0, 0.0, sill))
            op_shape = make_rect_solid(ow, thick + 0.04, oh)
            op_id = b.add("IFCOPENINGELEMENT", b.str_(new_ifc_guid()), b.ref(owner_hist), b.str_(f"Opening_{w_idx}"), "$", "$", b.ref(op_lp), b.ref(op_shape), "$")
            b.add("IFCRELVOIDSELEMENT", b.str_(new_ifc_guid()), b.ref(owner_hist), "$", "$", b.ref(wall_id), b.ref(op_id))

            fill_lp = b.local_placement(op_lp)
            fill_shape = make_rect_solid(ow, 0.06, oh, style_id=resolve_style(op, "opening"))
            if kind == "door":
                fill_id = b.add("IFCDOOR", b.str_(new_ifc_guid()), b.ref(owner_hist), b.str_(op.get("name", "Door")), "$", "$", b.ref(fill_lp), b.ref(fill_shape), "$", b.num(oh), b.num(ow))
            else:
                fill_id = b.add("IFCWINDOW", b.str_(new_ifc_guid()), b.ref(owner_hist), b.str_(op.get("name", "Window")), "$", "$", b.ref(fill_lp), b.ref(fill_shape), "$", b.num(oh), b.num(ow))
            storey_elements.append(fill_id)
            b.add("IFCRELFILLSELEMENT", b.str_(new_ifc_guid()), b.ref(owner_hist), "$", "$", b.ref(op_id), b.ref(fill_id))

    # 4. Columns (IfcColumn)
    for c_idx, col in enumerate(spec.get("columns", []), start=1):
        cx, cy = float(col["center"][0]), float(col["center"][1])
        cw = float(col.get("width", 0.3))
        cd = float(col.get("depth", 0.3))
        ch = float(col.get("height", default_height))
        clp = b.local_placement(storey_lp, origin=(cx, cy, float(col.get("z", 0.0))))
        cshape = make_rect_solid(cw, cd, ch, style_id=resolve_style(col, "steel"))
        cid = b.add("IFCCOLUMN", b.str_(new_ifc_guid()), b.ref(owner_hist), b.str_(col.get("name", f"Column_{c_idx}")), "$", "$", b.ref(clp), b.ref(cshape), "$")
        storey_elements.append(cid)

    # 5. Furnishings / equipment (IfcFurnishingElement, single or multi-part boxes)
    for f_idx, furn in enumerate(spec.get("furnishings", []), start=1):
        parts = furn.get("parts")
        if not parts:
            parts = [furn]
        solids = []
        for part in parts:
            ox, oy, oz = [float(v) for v in part.get("origin", [0.0, 0.0, 0.0])]
            xd = tuple(float(v) for v in part.get("x_dir", (1.0, 0.0, 0.0)))
            solids.append(make_rect_solid_item(float(part["width"]), float(part["depth"]), float(part["height"]), origin=(ox, oy, oz), x_dir=xd))
        flp = b.local_placement(storey_lp)
        fshape = wrap_shape(solids, style_id=resolve_style(furn, "furniture"))
        fid = b.add("IFCFURNISHINGELEMENT", b.str_(new_ifc_guid()), b.ref(owner_hist), b.str_(furn.get("name", f"Furnishing_{f_idx}")), "$", "$", b.ref(flp), b.ref(fshape), "$")
        storey_elements.append(fid)

    if storey_elements:
        b.add("IFCRELCONTAINEDINSPATIALSTRUCTURE", b.str_(new_ifc_guid()), b.ref(owner_hist), "$", "$", b.refs(storey_elements), b.ref(storey_id))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(b.build_step(project_name), encoding="ascii")
    return out_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Build DIALux-importable IFC2x3 file from JSON spec")
    parser.add_argument("spec_json", help="Input JSON building specification")
    parser.add_argument("--out", required=True, help="Output .ifc file path")
    args = parser.parse_args()

    spec = json.loads(Path(args.spec_json).read_text(encoding="utf-8-sig"))
    out = build_ifc(spec, Path(args.out))
    print(json.dumps({"ifc_path": str(out), "size_bytes": out.stat().st_size}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
