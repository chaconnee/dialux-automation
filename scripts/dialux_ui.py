#!/usr/bin/env python3
"""Reusable UIA + Win32 helpers for automating DIALux evo inside an exebox or desktop session.

Avoids SetForegroundWindow, SetCursorPos, pyautogui, and mss (which fail under
isolated WinSta0\\exebox-* desktops) by using UIA patterns, PostMessage clicks/keys,
PrintWindow capture, and PID-scoped process cleanup. Produces a calculated .evo project
ready for manual inspection and PDF export in DIALux.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import time
from pathlib import Path
import winreg

import psutil
import pywinauto.uia_defines as uia_defs
import win32api
import win32con
import win32gui
import win32process
import win32ui
from PIL import Image, ImageDraw, ImageFont
from pywinauto import Desktop


def find_dialux_exe() -> str:
    """Locate DIALux_x64.exe via DIALUX_EXE env, PATH, common install dirs, or Windows Registry."""
    env_p = os.environ.get("DIALUX_EXE")
    if env_p and Path(env_p).is_file():
        return env_p
    which_p = shutil.which("DIALux_x64.exe")
    if which_p:
        return which_p
    candidates = [
        Path(r"D:\Dialux\DIALux_x64.exe"),
        Path(r"C:\Program Files\DIAL GmbH\DIALux\DIALux_x64.exe"),
        Path(r"D:\Program Files\DIAL GmbH\DIALux\DIALux_x64.exe"),
    ]
    for p in candidates:
        if p.is_file():
            return str(p)
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for sub in (
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
        ):
            try:
                with winreg.OpenKey(hive, sub) as key:
                    for i in range(winreg.QueryInfoKey(key)[0]):
                        try:
                            with winreg.OpenKey(key, winreg.EnumKey(key, i)) as sk:
                                name, _ = winreg.QueryValueEx(sk, "DisplayName")
                                if "DIALux" in str(name):
                                    loc, _ = winreg.QueryValueEx(sk, "InstallLocation")
                                    exe = Path(str(loc)) / "DIALux_x64.exe"
                                    if exe.is_file():
                                        return str(exe)
                        except OSError:
                            pass
            except OSError:
                pass
    return str(candidates[0])


DEFAULT_DIALUX_EXE = find_dialux_exe()


def wait_child(root, auto_id: str | None = None, title: str | None = None, control_type: str | None = None, timeout: float = 20.0):
    """Poll descendants safely without passing unsupported kwargs like auto_id to descendants()."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            items = root.descendants(control_type=control_type) if control_type else root.descendants()
            for d in items:
                try:
                    if auto_id and (d.automation_id() or "") != auto_id:
                        continue
                    if title and (d.window_text() or "") != title:
                        continue
                    if d.rectangle().width() > 0:
                        return d
                except Exception:
                    pass
        except Exception:
            pass
        time.sleep(0.5)
    return None


def wait_dialog(win, title_substrs: tuple[str, ...] | list[str], timeout: float = 12.0):
    """Find a modal/file dialog across both top-level Desktop windows and main-window descendants."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        for src in (Desktop(backend="uia").windows(), win.descendants(control_type="Window")):
            for w in src:
                try:
                    wt = w.window_text() or ""
                    if w.handle != win.handle and w.rectangle().width() > 150 and any(k in wt for k in title_substrs):
                        return w
                except Exception:
                    pass
        time.sleep(0.5)
    return None


def find_popups(win, min_width: int = 50) -> list:
    """Return WPF top-level Popup windows belonging to the desktop (where DIALux renders flyouts/menus)."""
    out = []
    for w in Desktop(backend="uia").windows():
        try:
            if w.handle != win.handle and "UAC" not in (w.class_name() or "") and w.rectangle().width() > min_width:
                out.append(w)
        except Exception:
            pass
    return out


def post_click(hwnd: int, sx: int, sy: int) -> None:
    """Click screen coordinates (sx, sy) via client-relative PostMessage (safe in exebox)."""
    cx, cy = win32gui.ScreenToClient(hwnd, (int(sx), int(sy)))
    lp = win32api.MAKELONG(cx, cy)
    win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lp)
    time.sleep(0.05)
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp)
    time.sleep(0.08)
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp)


def post_key(hwnd: int, vk: int) -> None:
    """Send a virtual key press to hwnd without requiring SetForegroundWindow."""
    win32gui.PostMessage(hwnd, win32con.WM_KEYDOWN, vk, 0)
    time.sleep(0.05)
    win32gui.PostMessage(hwnd, win32con.WM_KEYUP, vk, 0)


def set_edit(ctrl, val: str | float | int) -> None:
    """Set WPF edit box value and commit with Enter."""
    ctrl.set_edit_text(str(val))
    time.sleep(0.15)
    try:
        ctrl.type_keys("{ENTER}")
    except Exception:
        pass
    time.sleep(0.35)


def scroll_and_select(li) -> None:
    """Scroll a virtualized WPF ListItem into view before selecting it."""
    try:
        sc = uia_defs.get_elem_interface(li.element_info.element, "ScrollItem")
        sc.ScrollIntoView()
        time.sleep(0.15)
    except Exception:
        pass
    try:
        li.select()
    except Exception:
        pass


def capture_print_window(hwnd: int, out_path: str | Path, grid: int = 0) -> dict:
    """Capture a window using PrintWindow(PW_RENDERFULLCONTENT=2), bypassing BitBlt/mss limits in exebox."""
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    w, h = max(1, right - left), max(1, bottom - top)
    hwnd_dc = win32gui.GetWindowDC(hwnd)
    mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
    save_dc = mfc_dc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(mfc_dc, w, h)
    save_dc.SelectObject(bmp)
    try:
        ctypes.windll.user32.PrintWindow(hwnd, save_dc.GetSafeHdc(), 2)
        bmp_info = bmp.GetInfo()
        bmp_bits = bmp.GetBitmapBits(True)
        img = Image.frombuffer("RGB", (bmp_info["bmWidth"], bmp_info["bmHeight"]), bmp_bits, "raw", "BGRX", 0, 1)
    finally:
        win32gui.DeleteObject(bmp.GetHandle())
        save_dc.DeleteDC()
        mfc_dc.DeleteDC()
        win32gui.ReleaseDC(hwnd, hwnd_dc)

    if grid > 0:
        draw = ImageDraw.Draw(img)
        font = ImageFont.load_default()
        for x in range(0, w, grid):
            draw.line([(x, 0), (x, h)], fill=(255, 60, 60), width=1)
            draw.text((x + 3, 3), str(left + x), fill=(255, 255, 0), font=font)
        for y in range(0, h, grid):
            draw.line([(0, y), (w, y)], fill=(255, 60, 60), width=1)
            draw.text((3, y + 3), str(top + y), fill=(255, 255, 0), font=font)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return {"path": str(out), "rect": {"left": left, "top": top, "width": w, "height": h}}


def launch_dialux(
    project_path: str | None = None,
    dialux_exe: str | None = None,
    timeout: float = 50.0,
):
    """Launch DIALux evo in the current desktop/session and return (main_window, pre_existing_pids)."""
    exe_path = dialux_exe or find_dialux_exe()
    if not Path(exe_path).is_file():
        raise FileNotFoundError(f"DIALux_x64.exe not found at {exe_path!r}; set DIALUX_EXE or pass dialux_exe=")
    before = {p.pid for p in psutil.process_iter(["name"]) if "dialux" in (p.info["name"] or "").lower()}
    cmd = [exe_path, "/Loader:DxLoader"]
    if project_path:
        cmd.append(str(project_path))
    subprocess.Popen(cmd)

    win = None
    t0 = time.time()
    while time.time() - t0 < timeout:
        for w in Desktop(backend="uia").windows():
            try:
                if "DIALux evo" in (w.window_text() or "") and w.rectangle().width() > 700:
                    _, pid = win32process.GetWindowThreadProcessId(w.handle)
                    if pid not in before:
                        win = w
                        break
            except Exception:
                pass
        if win is not None:
            break
        time.sleep(1.0)
    if win is None:
        cleanup_new_dialux(before)
        raise RuntimeError("Timed out waiting for DIALux evo main window")
    return win, before


def cleanup_new_dialux(before_pids: set[int]) -> None:
    """Kill only DIALux processes spawned after before_pids snapshot (never touches user's live desktop)."""
    for p in psutil.process_iter(["name"]):
        try:
            if "dialux" in (p.info["name"] or "").lower() and p.pid not in before_pids:
                p.kill()
        except Exception:
            pass


def discard_results_if_needed(win) -> bool:
    """Clear cached calculation results before editing space profiles or layout to avoid modal blocks."""
    dr = wait_child(win, auto_id="DiscardResultsButton", timeout=3)
    if dr and dr.is_enabled():
        dr.invoke()
        time.sleep(1.2)
        cdlg = wait_dialog(win, ("放弃", "结果", "确认", "Discard", "DIALux"), timeout=3)
        if cdlg:
            for b in cdlg.descendants(control_type="Button"):
                if any(k in (b.window_text() or "") for k in ("是", "确定", "Yes", "OK")):
                    b.invoke()
                    break
            time.sleep(1.0)
        return True
    return False


def import_ifc(win, ifc_path: str) -> None:
    """Import an IFC file from StartMode through the 3-step DIALux import wizard."""
    wait_child(win, auto_id="StartImportIfc", timeout=35).invoke()
    dlg = wait_dialog(win, ("导入", "Open"), timeout=15)
    if not dlg:
        raise RuntimeError("IFC file open dialog did not appear")
    ed = wait_child(dlg, auto_id="1148", control_type="Edit", timeout=8) or wait_child(dlg, auto_id="1001", control_type="Edit", timeout=4)
    ed.set_edit_text(str(ifc_path))
    time.sleep(0.3)
    wait_child(dlg, auto_id="1", control_type="Button", timeout=5).invoke()
    wait_child(win, auto_id="NextPage", timeout=25).invoke()
    time.sleep(0.5)
    wait_child(win, auto_id="NextPage", timeout=15).invoke()
    time.sleep(0.5)
    wait_child(win, auto_id="FinishPage", timeout=15).invoke()
    wait_child(win, auto_id="Save", timeout=30)


def save_project(win, evo_path: str | None = None) -> None:
    """Save current project (and fill Save As dialog if evo_path is given / prompted)."""
    wait_child(win, auto_id="Save", timeout=10).invoke()
    if evo_path:
        sdlg = wait_dialog(win, ("保存", "Save"), timeout=12)
        if sdlg:
            wait_child(sdlg, auto_id="1001", control_type="Edit", timeout=8).set_edit_text(str(evo_path))
            time.sleep(0.3)
            wait_child(sdlg, auto_id="1", control_type="Button", timeout=5).invoke()
    time.sleep(3.5)


def import_uld(win, uld_path: str) -> None:
    """Import a .uld/.ies luminaire via LuminaireCatalogButton toggle popup in LightingDesignMode."""
    wait_child(win, auto_id="LuminaireArrangementTool", timeout=8).select()
    time.sleep(0.5)
    cat = wait_child(win, auto_id="LuminaireCatalogButton", timeout=8)
    cat.toggle()
    time.sleep(1.0)
    imp = None
    for w in find_popups(win):
        imp = wait_child(w, auto_id="LuminaireImport", timeout=2)
        if imp:
            break
    if not imp:
        raise RuntimeError("LuminaireImport button not found in catalog popup")
    imp.invoke()
    time.sleep(1.0)
    udlg = wait_dialog(win, ("载入灯具文件", "灯具", "Open"), timeout=10)
    if not udlg:
        raise RuntimeError("Luminaire file dialog not found")
    ed = wait_child(udlg, auto_id="1148", control_type="Edit", timeout=5) or wait_child(udlg, auto_id="1001", control_type="Edit", timeout=3)
    ed.set_edit_text(str(uld_path))
    time.sleep(0.3)
    wait_child(udlg, auto_id="1", control_type="Button", timeout=5).invoke()
    time.sleep(2.5)


def run_calculation(win, timeout: float = 90.0) -> float:
    """Trigger CalculationButtonStart and wait until DiscardResultsButton becomes enabled."""
    wait_child(win, auto_id="CalculationButtonStart", timeout=5).invoke()
    time.sleep(4.0)
    t0 = time.time()
    while time.time() - t0 < timeout:
        dr = wait_child(win, auto_id="DiscardResultsButton", timeout=1)
        if dr and dr.is_enabled():
            return time.time() - t0 + 4.0
        time.sleep(1.5)
    raise RuntimeError(f"DIALux calculation did not complete within {timeout}s")


def select_space_subprofile(win, room_aid: str, cat_name: str, down_steps: list[int], wp_height: str = "0.800", wp_margin: str = "0.500") -> str:
    """Select space category + sub-profile via keyboard (VK_HOME + VK_DOWN + VK_RETURN) and set workplane."""
    wait_child(win, auto_id="ProjectTreeTool", timeout=5).select()
    time.sleep(0.4)
    wait_child(win, auto_id=room_aid, timeout=5).select()
    time.sleep(0.5)
    wait_child(win, auto_id="SpaceTool", timeout=5).select()
    time.sleep(0.6)
    cp = wait_child(win, auto_id="CatalogPopupButton", timeout=5)
    cp.toggle()
    time.sleep(1.2)
    pop = None
    for w in find_popups(win):
        if wait_child(w, auto_id="UtilisationProfilePresetComboBox", timeout=1):
            pop = w
            break
    if not pop:
        raise RuntimeError("Space profile popup not found")

    pa = wait_child(pop, auto_id="ProfileApplications", timeout=1)
    if not pa:
        cboxes = [d for d in pop.descendants(control_type="ComboBox") if d.rectangle().width() > 0]
        try:
            cboxes[1].expand()
        except Exception:
            r2 = cboxes[1].rectangle()
            post_click(pop.handle, (r2.left + r2.right) // 2, (r2.top + r2.bottom) // 2)
        time.sleep(1.0)
        if len(find_popups(win)) <= 1:
            r2 = cboxes[1].rectangle()
            post_click(pop.handle, (r2.left + r2.right) // 2, (r2.top + r2.bottom) // 2)
            time.sleep(1.0)
        for pw in find_popups(win):
            if pw.handle != pop.handle and pw.rectangle().left < 1600:
                for t in pw.descendants(control_type="Text"):
                    if cat_name in (t.window_text() or ""):
                        scroll_and_select(t.parent())
                        time.sleep(0.9)
                        break
                break
        pa = wait_child(pop, auto_id="ProfileApplications", timeout=5)

    if pa:
        for steps in down_steps:
            pa.expand()
            time.sleep(0.6)
            target_hwnd = pop.handle
            for pw in find_popups(win):
                if pw.handle != pop.handle and pw.rectangle().left < 1600:
                    target_hwnd = pw.handle
                    break
            post_key(target_hwnd, win32con.VK_HOME)
            time.sleep(0.08)
            for _ in range(steps):
                post_key(target_hwnd, win32con.VK_DOWN)
                time.sleep(0.08)
            post_key(target_hwnd, win32con.VK_RETURN)
            time.sleep(0.6)
            em_ed = wait_child(pop, auto_id="MaintenanceIlluminance", timeout=1)
            if not em_ed:
                # VK_RETURN may close the outer CatalogPopupButton popup; verify on SpaceTool directly
                break
            u0_ed = wait_child(pop, auto_id="Uniformity", timeout=1)
            if em_ed.window_text() and u0_ed and u0_ed.window_text():
                break

    if wait_child(pop, auto_id="MaintenanceIlluminance", timeout=1):
        cp.toggle()
        time.sleep(0.8)
    set_edit(wait_child(win, auto_id="WorkplaneHeightDoubleBox", timeout=3), wp_height)
    set_edit(wait_child(win, auto_id="WorkplaneMarginDoubleBox", timeout=3), wp_margin)
    app_ctrl = wait_child(win, auto_id="ProfileApplication", timeout=2)
    return app_ctrl.window_text() if app_ctrl else ""


def read_room_results(win) -> list[dict[str, str]]:
    """Read right-hand ResultsMonitor group names, E_avg, and U0 texts."""
    rows = []
    for d in win.descendants(control_type="Text"):
        try:
            r = d.rectangle()
            aid = d.automation_id() or ""
            if r.width() > 0 and r.left > 1900 and aid in (
                "ResultGroupName",
                "ResultsMonitorSurfaceResultAverage",
                "ResultsMonitorSurfaceUniformityAverage",
            ):
                rows.append({"id": aid, "text": d.window_text() or "", "top": r.top})
        except Exception:
            pass
    return rows
