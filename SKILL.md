---
name: dialux-automation
description: End-to-end DIALux evo automation toolchain combining CAD/DWG geometry extraction, lighting pre-calculation (Lumen method & IES grid simulation), automated BIM .ifc generation, and Windows desktop UI takeover (UIA + mouse/keyboard) to minimize manual clicking in DIALux. Activate when the user asks to automate DIALux, generate IFC/DWG room layouts for DIALux, calculate luminaire spacing, or take over the DIALux desktop UI.
---

# DIALux Automation & Desktop Takeover Toolchain

This skill turns DIALux evo workflows from slow step-by-step manual clicking into a reproducible engineering pipeline:

1. **Parse CAD & Requirements (`scripts/dwg_inspect.py`)**: Extract room coordinates, per-layer bounding boxes, closed polylines, lines, and text labels from `.dwg` (converted via AutoCAD 2014 `accoreconsole.exe` when `<= AC1027`) or `.dxf` using `ezdxf`. Use `--layer <regex> --all` to inspect equipment, steel columns, openings, and section heights without writing ad-hoc scripts.
2. **Pre-Calculate Lighting Layout (`scripts/lighting_calc.py`)**: Parse `.ies` photometrics or use target lumens/watts to solve `nx * ny` luminaire count, spacing, wall offsets, estimated `E_avg`, `U0`, and `LPD` *before* placing a single fixture in DIALux.
3. **Generate DIALux-Ready `.ifc` BIM Model (`scripts/ifc_builder.py`)**: Build a complete `.ifc` building (`IfcSlab`, `IfcWallStandardCase`, `IfcDoor`, `IfcWindow`, `IfcColumn`, multi-part `IfcFurnishingElement`, `IfcStyledItem` surface colors, named `IfcSpace` rooms) from a JSON spec so DIALux imports rooms, equipment, and base colors in one shot.
4. **Automate DIALux UI (`scripts/dialux_ui.py` & `scripts/desktop_ctl.py`)**: Drive DIALux evo 14.1 reliably in either an isolated `exebox` sandbox or an interactive desktop via UI Automation patterns, `PostMessage` clicks/keys, and `PrintWindow` capture.

## Quick Commands & Prerequisites

All scripts live in the `scripts/` folder alongside this `SKILL.md`. On Windows, install dependencies if missing:
```powershell
pip install ezdxf pywinauto pywin32 psutil pillow mss pyautogui pyperclip uiautomation
```
Set `DIALUX_EXE` (or `ACCORE_EXE` for `.dwg` conversion) only if DIALux / AutoCAD is installed in a non-standard directory (`dialux_ui.py` and `dwg_inspect.py` auto-detect common paths & Registry entries).

### 1. Inspect DWG / DXF
```powershell
$SCRIPTS = "<path-to-skill>\dialux-automation\scripts"
python "$SCRIPTS\dwg_inspect.py" "<path.dwg|dxf>"
python "$SCRIPTS\dwg_inspect.py" "<path.dxf>" --layer "Machines|Storage|Column|Section" --all
```

### 2. Optimize Luminaire Array Before DIALux
```powershell
python "$SCRIPTS\lighting_calc.py" optimize --width 12.0 --length 8.0 --mount-h 3.0 --workplane-h 0.8 --margin 0.5 --target-lux 300 --lumens 3600 --watts 36
```
Or pass `--ies <luminaire.ies>` for real candela-table simulation. Note: `.uld` luminaire files are OLE2 Compound Documents (`\xd0\xcf\x11\xe0`) whose wattage/flux metadata can be scanned from `utf-16le` strings when no `.ies` is present.

### 3. Build `.ifc` Building Model for One-Click DIALux Import
Prepare a JSON spec with:
- `project_name`, `site_name`, `building_name`, `storey_name`, `height`, `wall_thickness`
- `styles`: optional `{style_name: [r, g, b]}` (`0.0..1.0`) mapped to `IFCSTYLEDITEM` (keys `"floor"`, `"roof"`, `"wall"`, `"opening"`, `"steel"`, `"furniture"` act as defaults)
- `rooms`: `[{"name", "description", "polygon", "height", "style"|"rgb"}]`
- `walls`: `[{"start", "end", "thickness", "height", "openings": [{"type": "door|window", "offset", "width", "height", "sill"}]}]`
- `columns`: optional `[{"name", "center": [x, y], "width", "depth", "height"}]`
- `furnishings`: optional `[{"name", "style"|"rgb", "parts": [{"origin": [x, y, z], "width", "depth", "height", "x_dir"}]}]`

```powershell
python "$SCRIPTS\ifc_builder.py" building.json --out building.ifc
```
**Equipment Geometry Rule (Critical!)**: Never model solid machine blocks or solid racks intersecting the `0.80 m` workplane unless they are intended to block light—solid blocks at `z = 0.80 m` create `0 lx` holes on the calculation grid and destroy `U0` (`0.000`). Keep workbenches/machine beds `<= 0.75 m` (just below `0.80 m`) and model tall storage racks as **open frames** (slim corner posts + spaced shelf beams).

---

## 4. Executing UI Automation (`exebox` vs Interactive Desktop)

Antigravity's `run_command` executes inside an isolated Windows desktop (`WinSta0\exebox-...`). Understand which mode you are in **before** running any UI script:

### Mode A: Self-Contained Single-Script Automation inside `exebox` (Recommended for `run_command`)
You **CAN** launch and fully automate DIALux evo 14.1 (`DIALux_x64.exe /Loader:DxLoader`, auto-detected by `dialux_ui.find_dialux_exe()`) inside `run_command` if all steps run inside **one Python process** using `scripts/dialux_ui.py`:
- **NEVER call** `SetForegroundWindow`, `SetCursorPos`, `pyautogui`, `pywinauto.click_input()`, or `mss` inside `exebox`—they fail with `拒绝访问` / `系统找不到指定的文件`, and `Start-Process -Wait` hangs forever on GUI apps.
- **ALWAYS use**:
  - `dialux_ui.launch_dialux(project_path)` + `finally: dialux_ui.cleanup_new_dialux(before_pids)` (snapshots PIDs so you **never** touch the user's own live Desktop DIALux).
  - UIA patterns: `.invoke()`, `.select()`, `.toggle()`, `.expand()`, `.set_edit_text()` (never pass `auto_id=` to `root.descendants()`, use `dialux_ui.wait_child(...)`).
  - `dialux_ui.post_click(hwnd, sx, sy)` & `dialux_ui.post_key(hwnd, vk)` for controls without UIA patterns or popup menus.
  - `dialux_ui.capture_print_window(hwnd, out_path, grid=100)` (note: the 3D OpenGL viewport is blank in `PrintWindow`, while all WPF panels, project trees, result monitors, and Stimulsoft report previews render cleanly).

### Mode B: Interactive `Default` Desktop Takeover (`desktop_ctl.py`)
Use `desktop_ctl.py` only when running from the user's normal PowerShell terminal or via a configured Windows Desktop MCP (such as `~/.gemini/config/mcp_config.json`). Even then, `desktop_ctl.py screenshot --print-window` provides a safe `PrintWindow` fallback.

---

## 5. Verified DIALux evo 14.1 UIA Reference & Workflow Traps

### Fast Checkpoint Rule
Always save a base `.evo` immediately after IFC import (`import_ifc` -> `save_project(win, base_evo)`), then pass `base_evo` on the command line (`launch_dialux(work_evo)`) for all subsequent lighting/report iterations (~8 s startup vs ~25 s re-import).

### Verified `AutomationId`s & Pattern Matrix
| Area | Control / `AutomationId` | Required Interaction | Notes / Pitfalls |
|---|---|---|---|
| **Start** | `StartImportIfc` | `.invoke()` | File dlg (`导入`/`Open`): Edit `1148` or `1001`, Button `1`; Wizard: `NextPage` x2 -> `FinishPage` |
| **Save** | `Save` | `.invoke()` | Save dlg (`保存`/`Save`): Edit `1001`, Button `1` |
| **Mode Tabs** | `ModeSelectionTabControl` | `post_click` on tab rect (e.g. ProjectInfo/Construction/Lighting/Output) | Top tabs may not switch via `.select()` reliably; verify via `wait_child` on target mode controls |
| **Pre-Edit Guard** | `DiscardResultsButton` | `.invoke()` if `.is_enabled()` | **MUST run before editing** a `.evo` with cached results, otherwise DIALux pops a blocking confirmation modal! |
| **Project Tree** | `ProjectTreeTool` -> node -> `VK_RIGHT` | `.select()`, then `post_key(hwnd, VK_RIGHT)` | Expands child luminaire arrangements (`..._灯具_<idx>`) |
| **Space Profile** | `SpaceTool` -> `CatalogPopupButton` | `.select()` then `.toggle()` | Popup is a top-level window in `find_popups(win)` containing `UtilisationProfilePresetComboBox` |
| **Profile Sub-item** | `ProfileApplications` -> `ListItem` | `.expand()` -> `VK_HOME` + `VK_DOWN * steps` + `VK_RETURN` (or `scroll_and_select`) | **Must select sub-profile!** Selecting only parent category falls back to `9.1 通道和走廊` (`WorkplaneHeight = 0.000 m`). Use `dialux_ui.select_space_subprofile(...)`: `VK_RETURN` may close the outer `CatalogPopupButton` popup, so guard `MaintenanceIlluminance` before toggling `cp.toggle()`, then verify `ProfileApplication`, `WorkplaneHeightDoubleBox` (`0.800`), and `WorkplaneMarginDoubleBox`. |
| **ULD Import** | `LuminaireArrangementTool` -> `LuminaireCatalogButton` -> `LuminaireImport` | `.select()` -> `.toggle()` -> `.invoke()` | `LuminaireCatalogButton` only supports `Toggle`, not `Invoke`; `LuminaireImport` lives inside `find_popups(win)`. |
| **Auto Array** | `aid_ArrangementFromSpace` -> `SelectAllSpaces` | `.invoke()` -> `.invoke()` -> `post_key(VK_ESCAPE)` | Clicking `aid_ArrangementFromSpace` alone only enters pick mode; `SelectAllSpaces` places initial arrays, then edit `ElementCountX`, `ElementCountY`, `LightPointHeight_Value`, `PolygonPosition_X` per tree child. |
| **Calculate & Save** | `CalculationButtonStart` -> `Save` | `.invoke()`, poll `DiscardResultsButton.is_enabled()`, then `save_project(win)` | Greyed-out `计算` on an opened `.evo` means valid cached results already exist. Final deliverable of the automation chain is the calculated `.evo` file; the user opens it in DIALux to select report chapters (`报表 -> 编辑`) and export PDF manually. |
| **Results Readout** | `ResultGroupName`, `ResultsMonitorSurfaceResultAverage`, `ResultsMonitorSurfaceUniformityAverage` | Read `.window_text()` (`r.left > 1900`) | Reads live `E_avg` and `U0` directly from the right-hand Results Monitor to verify targets before saving `.evo`. |

## Division of Labor Guidelines
- **Use `dwg_inspect.py` + `ifc_builder.py` + `lighting_calc.py`** for geometry, materials, equipment frames, and fixture count pre-checks—never trace room polygons manually in DIALux UI.
- **Use `dialux_ui.py`** for single-script headless/exebox DIALux runs ending with a verified, calculated `.evo` project (IFC import, base `.evo` checkpointing, profile & array calibration, calculation, `.evo` save). Leave PDF report selection & export to the user inside DIALux (`报表 -> 编辑` -> uncheck unused sections such as `街道 1` / `词汇表` -> `另存为...`).
- **Use `desktop_ctl.py`** for interactive desktop inspection or when driven from the user's live PowerShell session (failsafe remains enabled).
