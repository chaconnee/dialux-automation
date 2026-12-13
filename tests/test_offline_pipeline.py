"""Offline unit tests for non-GUI dialux-automation pipeline modules."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import dwg_inspect  # noqa: E402
import ifc_builder  # noqa: E402
import lighting_calc  # noqa: E402


class TestOfflinePipeline(unittest.TestCase):
    def test_lighting_calc_optimize_layout(self) -> None:
        res = lighting_calc.optimize_layout(
            room_w=12.0,
            room_l=8.0,
            mount_h=3.5,
            workplane_h=0.8,
            margin=0.5,
            target_lux=300.0,
            lumens=4500.0,
            watts=36.0,
        )
        self.assertGreater(res["lumen_method_n_est"], 0)
        self.assertTrue(res["recommended"])
        best = res["recommended"][0]
        self.assertGreater(best["count"], 0)
        self.assertGreater(best["grid_e_avg"], 150.0)
        self.assertGreaterEqual(best["uniformity_u0"], 0.4)
        self.assertGreater(best["lpd_w_m2"], 0.0)

    def test_ifc_builder_from_example(self) -> None:
        spec_path = ROOT / "examples" / "building.json"
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            out_ifc = Path(tmp) / "sample.ifc"
            result_path = ifc_builder.build_ifc(spec, out_ifc)
            self.assertTrue(result_path.is_file())
            content = result_path.read_text(encoding="ascii")
            self.assertIn("ISO-10303-21;", content)
            self.assertIn("IFCSPACE(", content)
            self.assertIn("IFCWALLSTANDARDCASE(", content)
            self.assertIn("IFCDOOR(", content)
            self.assertIn("IFCWINDOW(", content)
            self.assertIn("IFCCOLUMN(", content)
            self.assertIn("IFCFURNISHINGELEMENT(", content)

    def test_dwg_inspect_synthetic_dxf(self) -> None:
        import ezdxf

        with tempfile.TemporaryDirectory() as tmp:
            dxf_path = Path(tmp) / "room.dxf"
            doc = ezdxf.new("R2010")
            msp = doc.modelspace()
            msp.add_lwpolyline(
                [(0, 0), (12, 0), (12, 8), (0, 8)],
                close=True,
                dxfattribs={"layer": "ROOM_BOUNDARY"},
            )
            msp.add_text(
                "Assembly Bay",
                dxfattribs={"layer": "ROOM_TEXT", "insert": (4.0, 4.0)},
            )
            doc.saveas(dxf_path)

            info = dwg_inspect.inspect_dxf(dxf_path, show_all=True)
            self.assertEqual(info["closed_polylines_count"], 1)
            self.assertIn("ROOM_BOUNDARY", info["layers"])
            self.assertEqual(info["bbox"]["span"], [12.0, 8.0])
            self.assertEqual(info["texts"][0]["text"], "Assembly Bay")


if __name__ == "__main__":
    unittest.main()
