#!/usr/bin/env python3
"""Windows desktop UI inspection & automation CLI for DIALux and native apps.

Combines Per-Monitor DPI awareness, mss fast screenshots (with optional coordinate grid),
Windows UI Automation (uiautomation / pywinauto) control tree inspection, and safe
mouse/keyboard execution via pyautogui + clipboard paste.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import re
import sys
import time
from pathlib import Path


def enable_dpi_awareness() -> None:
    """Ensure coordinates match physical screen pixels across DPI-scaled monitors."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


enable_dpi_awareness()


def list_windows(pattern: str | None = None) -> list[dict]:
    """Return visible top-level windows with title, pid, hwnd, and rect."""
    import win32gui
    import win32process

    rx = re.compile(pattern, re.IGNORECASE) if pattern else None
    results: list[dict] = []

    def enum_cb(hwnd: int, _: object) -> None:
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        if not title:
            return
        if rx and not rx.search(title):
            return
        rect = win32gui.GetWindowRect(hwnd)
        if rect[2] - rect[0] <= 0 or rect[3] - rect[1] <= 0:
            return
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        results.append(
            {
                "hwnd": hwnd,
                "pid": pid,
                "title": title,
                "rect": {
                    "left": rect[0],
                    "top": rect[1],
                    "right": rect[2],
                    "bottom": rect[3],
                    "width": rect[2] - rect[0],
                    "height": rect[3] - rect[1],
                },
            }
        )

    win32gui.EnumWindows(enum_cb, None)
    return results


def focus_window(pattern: str) -> dict:
    """Bring the first window matching pattern to the foreground and return its info."""
    import win32con
    import win32gui

    wins = list_windows(pattern)
    if not wins:
        raise RuntimeError(f"No visible window matching: {pattern!r}")
    target = wins[0]
    hwnd = target["hwnd"]
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        # Alt key nudge allows foreground switch when Windows restricts focus stealing
        ctypes.windll.user32.keybd_event(0x12, 0, 0, 0)
        ctypes.windll.user32.keybd_event(0x12, 0, 2, 0)
        win32gui.SetForegroundWindow(hwnd)
    time.sleep(0.2)
    return target


def _get_capture_print_window():
    try:
        from dialux_ui import capture_print_window
    except ImportError:
        scripts_dir = str(Path(__file__).resolve().parent)
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        from dialux_ui import capture_print_window
    return capture_print_window


def take_screenshot(out_path: str, window_pattern: str | None = None, grid: int = 0, use_print_window: bool = False) -> dict:
    """Capture screen or matched window; uses PrintWindow when requested or when mss/focus fails in exebox."""
    import mss
    from PIL import Image, ImageDraw, ImageFont

    if window_pattern and use_print_window:
        wins = list_windows(window_pattern)
        if not wins:
            raise RuntimeError(f"No visible window matching: {window_pattern!r}")
        return _get_capture_print_window()(wins[0]["hwnd"], out_path, grid=grid)

    region = None
    if window_pattern:
        try:
            win = focus_window(window_pattern)
            r = win["rect"]
            region = {"left": r["left"], "top": r["top"], "width": r["width"], "height": r["height"]}
        except Exception:
            wins = list_windows(window_pattern)
            if not wins:
                raise
            return _get_capture_print_window()(wins[0]["hwnd"], out_path, grid=grid)

    with mss.mss() as sct:
        monitor = region if region else sct.monitors[1]
        shot = sct.grab(monitor)
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    if grid > 0:
        draw = ImageDraw.Draw(img)
        font = ImageFont.load_default()
        ox = monitor["left"]
        oy = monitor["top"]
        w, h = img.size
        for x in range(0, w, grid):
            draw.line([(x, 0), (x, h)], fill=(255, 60, 60), width=1)
            draw.text((x + 3, 3), str(ox + x), fill=(255, 255, 0), font=font)
        for y in range(0, h, grid):
            draw.line([(0, y), (w, y)], fill=(255, 60, 60), width=1)
            draw.text((3, y + 3), str(oy + y), fill=(255, 255, 0), font=font)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return {"path": str(out), "monitor": monitor, "size": list(img.size)}


def dump_tree(window_pattern: str, max_depth: int = 4, name_filter: str | None = None) -> list[dict]:
    """Dump UI Automation element tree for the first matching window."""
    import uiautomation as auto

    win_info = list_windows(window_pattern)
    if not win_info:
        raise RuntimeError(f"No visible window matching: {window_pattern!r}")
    root = auto.ControlFromHandle(win_info[0]["hwnd"])
    rx = re.compile(name_filter, re.IGNORECASE) if name_filter else None
    items: list[dict] = []

    def walk(ctrl: auto.Control, depth: int) -> None:
        if depth > max_depth:
            return
        name = ctrl.Name or ""
        ctype = ctrl.ControlTypeName or ""
        auto_id = ctrl.AutomationId or ""
        rect = ctrl.BoundingRectangle
        r_dict = {
            "left": rect.left,
            "top": rect.top,
            "right": rect.right,
            "bottom": rect.bottom,
            "cx": (rect.left + rect.right) // 2,
            "cy": (rect.top + rect.bottom) // 2,
        }
        matched = (not rx) or rx.search(name) or rx.search(auto_id) or rx.search(ctype)
        if matched and (name or auto_id) and rect.width() > 0 and rect.height() > 0:
            items.append(
                {
                    "depth": depth,
                    "type": ctype,
                    "name": name,
                    "automation_id": auto_id,
                    "rect": r_dict,
                }
            )
        try:
            for child in ctrl.GetChildren():
                walk(child, depth + 1)
        except Exception:
            pass

    walk(root, 0)
    return items


def click_control(
    window_pattern: str,
    name: str,
    control_type: str | None = None,
    double: bool = False,
    index: int = 0,
) -> dict:
    """Find a UIA control by regex name (and optional type) and click its center."""
    import pyautogui

    focus_window(window_pattern)
    items = dump_tree(window_pattern, max_depth=8, name_filter=name)
    rx_name = re.compile(name, re.IGNORECASE)
    matches = [
        it
        for it in items
        if rx_name.search(it["name"])
        and (not control_type or control_type.lower() in it["type"].lower())
    ]
    if index >= len(matches):
        raise RuntimeError(f"Control {name!r} (index={index}) not found; candidates={len(matches)}")
    target = matches[index]
    cx, cy = target["rect"]["cx"], target["rect"]["cy"]
    pyautogui.FAILSAFE = True
    if double:
        pyautogui.doubleClick(cx, cy)
    else:
        pyautogui.click(cx, cy)
    return {"clicked": target}


def main() -> int:
    parser = argparse.ArgumentParser(description="Windows desktop UI takeover CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_win = sub.add_parser("windows", help="List visible windows")
    p_win.add_argument("--filter", default=None, help="Regex filter on window title")

    p_focus = sub.add_parser("focus", help="Focus matching window")
    p_focus.add_argument("--window", required=True, help="Window title regex")

    p_shot = sub.add_parser("screenshot", help="Capture screen or window screenshot")
    p_shot.add_argument("--out", required=True, help="Output PNG path")
    p_shot.add_argument("--window", default=None, help="Optional window title regex")
    p_shot.add_argument("--grid", type=int, default=0, help="Overlay pixel grid spacing (e.g. 100)")
    p_shot.add_argument("--print-window", action="store_true", help="Capture via Win32 PrintWindow (safe in exebox)")

    p_tree = sub.add_parser("tree", help="Inspect UI Automation tree")
    p_tree.add_argument("--window", required=True, help="Window title regex")
    p_tree.add_argument("--depth", type=int, default=5, help="Max traversal depth")
    p_tree.add_argument("--filter", default=None, help="Regex filter on name/id/type")

    p_click = sub.add_parser("click", help="Click screen coordinates")
    p_click.add_argument("--x", type=int, required=True)
    p_click.add_argument("--y", type=int, required=True)
    p_click.add_argument("--double", action="store_true")
    p_click.add_argument("--right", action="store_true")

    p_cc = sub.add_parser("click-control", help="Click UIA control by name")
    p_cc.add_argument("--window", required=True)
    p_cc.add_argument("--name", required=True)
    p_cc.add_argument("--type", default=None)
    p_cc.add_argument("--double", action="store_true")
    p_cc.add_argument("--index", type=int, default=0)

    p_drag = sub.add_parser("drag", help="Drag from (x1, y1) to (x2, y2)")
    p_drag.add_argument("--x1", type=int, required=True)
    p_drag.add_argument("--y1", type=int, required=True)
    p_drag.add_argument("--x2", type=int, required=True)
    p_drag.add_argument("--y2", type=int, required=True)
    p_drag.add_argument("--duration", type=float, default=0.4)

    p_type = sub.add_parser("type", help="Type or paste text")
    p_type.add_argument("--text", required=True)
    p_type.add_argument("--paste", action="store_true", help="Use clipboard Ctrl+V (best for CJK)")
    p_type.add_argument("--enter", action="store_true", help="Press Enter after typing")

    p_hk = sub.add_parser("hotkey", help="Press hotkey sequence, e.g. --keys ctrl s")
    p_hk.add_argument("--keys", nargs="+", required=True)

    p_scr = sub.add_parser("scroll", help="Scroll mouse wheel at (x, y)")
    p_scr.add_argument("--x", type=int, required=True)
    p_scr.add_argument("--y", type=int, required=True)
    p_scr.add_argument("--clicks", type=int, required=True, help="Positive=up, negative=down")

    args = parser.parse_args()
    import pyautogui

    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.08

    if args.cmd == "windows":
        print(json.dumps(list_windows(args.filter), ensure_ascii=False, indent=2))
    elif args.cmd == "focus":
        print(json.dumps(focus_window(args.window), ensure_ascii=False, indent=2))
    elif args.cmd == "screenshot":
        print(json.dumps(take_screenshot(args.out, args.window, args.grid, args.print_window), ensure_ascii=False, indent=2))
    elif args.cmd == "tree":
        print(json.dumps(dump_tree(args.window, args.depth, args.filter), ensure_ascii=False, indent=2))
    elif args.cmd == "click":
        btn = "right" if args.right else "left"
        if args.double:
            pyautogui.doubleClick(args.x, args.y, button=btn)
        else:
            pyautogui.click(args.x, args.y, button=btn)
        print(json.dumps({"clicked": [args.x, args.y], "button": btn, "double": args.double}))
    elif args.cmd == "click-control":
        print(
            json.dumps(
                click_control(args.window, args.name, args.type, args.double, args.index),
                ensure_ascii=False,
                indent=2,
            )
        )
    elif args.cmd == "drag":
        pyautogui.moveTo(args.x1, args.y1)
        pyautogui.dragTo(args.x2, args.y2, duration=args.duration, button="left")
        print(json.dumps({"dragged": [[args.x1, args.y1], [args.x2, args.y2]]}))
    elif args.cmd == "type":
        if args.paste:
            import pyperclip

            pyperclip.copy(args.text)
            time.sleep(0.05)
            pyautogui.hotkey("ctrl", "v")
        else:
            pyautogui.write(args.text, interval=0.02)
        if args.enter:
            pyautogui.press("enter")
        print(json.dumps({"typed": args.text, "paste": args.paste, "enter": args.enter}, ensure_ascii=False))
    elif args.cmd == "hotkey":
        pyautogui.hotkey(*args.keys)
        print(json.dumps({"hotkey": args.keys}))
    elif args.cmd == "scroll":
        pyautogui.moveTo(args.x, args.y)
        pyautogui.scroll(args.clicks)
        print(json.dumps({"scrolled": args.clicks, "at": [args.x, args.y]}))

    return 0


if __name__ == "__main__":
    sys.exit(main())
