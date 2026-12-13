# Changelog

All notable changes to `dialux-automation` will be documented in this file.

## [1.0.0] - 2026-12-13

### Added
- Initial public release of the `dialux-automation` AI Agent Skill (`SKILL.md`, `README.md`, and `scripts/`).
- `scripts/dwg_inspect.py`: CAD `.dwg`/`.dxf` inspection with automatic AutoCAD `accoreconsole.exe` conversion for `<= AC1027` DWGs and `--layer` regex filtering.
- `scripts/lighting_calc.py`: Lumen method + IESNA LM-63 candela grid pre-calculation and `nx * ny` luminaire array optimizer.
- `scripts/ifc_builder.py`: Pure-Python IFC2x3 STEP generator supporting rooms (`IfcSpace`), walls/openings (`IfcWallStandardCase`, `IfcDoor`, `IfcWindow`), columns (`IfcColumn`), multi-part furnishings (`IfcFurnishingElement`), and `IfcStyledItem` colors.
- `scripts/dialux_ui.py` & `scripts/desktop_ctl.py`: Windows UIA + `PostMessage` + `PrintWindow` automation library for DIALux evo 14.1 (safe inside `WinSta0\exebox-*` isolated desktops as well as interactive desktops).
- Offline `unittest` suite (`tests/test_offline_pipeline.py`), sanitized `examples/building.json`, and GitHub Actions CI workflow.

### Engineering & Workflow Hardening
- Documented `*_base.evo` checkpointing after IFC import to cut iteration startup time.
- Documented `DiscardResultsButton` pre-edit guard, `select_space_subprofile()` sub-item selection, and `<= 0.75 m` / open-frame equipment geometry rules to prevent `0 lx` workplane shadows.
- Scoped automation boundary cleanly to verified, calculated `.evo` output (leaving manual PDF report section selection to DIALux `报表 -> 编辑`).
