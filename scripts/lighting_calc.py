#!/usr/bin/env python3
"""Pre-calculation & layout optimizer for DIALux indoor lighting design.

Features:
1. Parse standard IESNA LM-63 (.ies) photometric files (flux, power, dimensions, intensity table).
2. Calculate preliminary luminaire counts via the Lumen Method (with Room Index K & CU estimate).
3. Simulate direct horizontal illuminance E(x, y) on a working plane grid using IES intensity
   distribution (or Lambertian/cosine fallback) to estimate E_avg, E_min, E_max, U0 = E_min/E_avg,
   and LPD (W/m^2) BEFORE touching DIALux.
4. Search grid layouts (nx x ny) to recommend the best spacing & luminaire count for a target lux.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path


def parse_ies(ies_path: str) -> dict:
    """Parse an IESNA LM-63 photometric file and return key photometric data."""
    lines = Path(ies_path).read_text(encoding="utf-8", errors="ignore").splitlines()
    tilt_idx = next((i for i, ln in enumerate(lines) if ln.strip().upper().startswith("TILT=")), None)
    if tilt_idx is None:
        raise ValueError(f"Invalid IES file (missing TILT=): {ies_path}")

    meta: dict[str, str] = {}
    for ln in lines[:tilt_idx]:
        s = ln.strip()
        if s.startswith("[") and "]" in s:
            k, v = s[1:].split("]", 1)
            meta[k.strip()] = v.strip()

    tilt_val = lines[tilt_idx].strip().split("=", 1)[1].strip().upper()
    idx = tilt_idx + 1
    if tilt_val == "INCLUDE":
        # Skip 4 lines of TILT=INCLUDE block
        idx += 4

    nums: list[float] = []
    for ln in lines[idx:]:
        for tok in ln.replace(",", " ").split():
            nums.append(float(tok))

    n_lamps = int(nums[0])
    lumens_per_lamp = nums[1]
    multiplier = nums[2]
    n_v = int(nums[3])
    n_h = int(nums[4])
    photometric_type = int(nums[5])
    units_type = int(nums[6])  # 1=feet, 2=meters
    width, length, height = nums[7], nums[8], nums[9]
    ballast_factor = nums[10]
    future_use = nums[11]
    input_watts = nums[12]

    pos = 13
    v_angles = nums[pos : pos + n_v]
    pos += n_v
    h_angles = nums[pos : pos + n_h]
    pos += n_h

    candela_table: list[list[float]] = []
    for _ in range(n_h):
        row = [c * multiplier * ballast_factor for c in nums[pos : pos + n_v]]
        candela_table.append(row)
        pos += n_v

    total_lumens = n_lamps * lumens_per_lamp * multiplier if lumens_per_lamp > 0 else 0.0
    if total_lumens <= 0:
        # Approximate total flux from candela integration if lumens_per_lamp == -1
        total_lumens = _integrate_ies_lumens(v_angles, h_angles, candela_table)

    unit_scale = 0.3048 if units_type == 1 else 1.0
    return {
        "file": str(ies_path),
        "meta": meta,
        "n_lamps": n_lamps,
        "lumens": round(total_lumens, 1),
        "watts": round(input_watts, 2),
        "efficacy_lm_w": round(total_lumens / input_watts, 1) if input_watts > 0 else 0.0,
        "size_m": [round(width * unit_scale, 3), round(length * unit_scale, 3), round(height * unit_scale, 3)],
        "photometric_type": photometric_type,
        "v_angles": v_angles,
        "h_angles": h_angles,
        "candela": candela_table,
    }


def _integrate_ies_lumens(v_angles: list[float], h_angles: list[float], candela: list[list[float]]) -> float:
    """Estimate total luminous flux by trapezoidal integration over C-gamma spheres."""
    if not v_angles or not h_angles:
        return 0.0
    avg_v = [sum(candela[h][v] for h in range(len(h_angles))) / len(h_angles) for v in range(len(v_angles))]
    flux = 0.0
    for i in range(len(v_angles) - 1):
        g1 = math.radians(v_angles[i])
        g2 = math.radians(v_angles[i + 1])
        i_mid = 0.5 * (avg_v[i] + avg_v[i + 1])
        flux += 2.0 * math.pi * i_mid * abs(math.cos(g1) - math.cos(g2))
    return flux


def _interp_1d(xs: list[float], ys: list[float], x: float) -> float:
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    for i in range(len(xs) - 1):
        if xs[i] <= x <= xs[i + 1]:
            t = (x - xs[i]) / (xs[i + 1] - xs[i]) if xs[i + 1] != xs[i] else 0.0
            return ys[i] * (1.0 - t) + ys[i + 1] * t
    return ys[-1]


def ies_candela(ies: dict, gamma_deg: float, c_deg: float) -> float:
    """Bilinearly interpolate candela I(C, gamma) with standard symmetry folding."""
    h_angles = ies["h_angles"]
    v_angles = ies["candela"]
    v_grid = ies["v_angles"]

    c = c_deg % 360.0
    if len(h_angles) == 1:
        return _interp_1d(v_grid, v_angles[0], gamma_deg)

    h_max = h_angles[-1]
    if h_max <= 90.0 + 1e-6:
        # Quadrant symmetry
        if c > 180.0:
            c = 360.0 - c
        if c > 90.0:
            c = 180.0 - c
    elif h_max <= 180.0 + 1e-6:
        # Bilateral symmetry
        if c > 180.0:
            c = 360.0 - c

    if c <= h_angles[0]:
        return _interp_1d(v_grid, v_angles[0], gamma_deg)
    if c >= h_angles[-1]:
        return _interp_1d(v_grid, v_angles[-1], gamma_deg)
    for j in range(len(h_angles) - 1):
        if h_angles[j] <= c <= h_angles[j + 1]:
            i1 = _interp_1d(v_grid, v_angles[j], gamma_deg)
            i2 = _interp_1d(v_grid, v_angles[j + 1], gamma_deg)
            t = (c - h_angles[j]) / (h_angles[j + 1] - h_angles[j])
            return i1 * (1.0 - t) + i2 * t
    return _interp_1d(v_grid, v_angles[-1], gamma_deg)


def estimate_cu(room_index_k: float, rho_c: float = 0.7, rho_w: float = 0.5, rho_f: float = 0.2) -> float:
    """Estimate Utilization Factor (CU) for general indoor LED luminaires from Room Index K."""
    base = 0.42 + 0.34 * (1.0 - math.exp(-0.85 * max(room_index_k, 0.2)))
    refl_adj = 0.85 + 0.22 * rho_c + 0.12 * rho_w + 0.05 * rho_f
    return max(0.30, min(0.88, base * refl_adj / 1.07))


def simulate_grid(
    room_w: float,
    room_l: float,
    mount_h: float,
    workplane_h: float,
    margin: float,
    positions: list[tuple[float, float]],
    lumens: float,
    mf: float = 0.8,
    ies: dict | None = None,
    yaw_deg: float = 0.0,
    rho_c: float = 0.7,
    rho_w: float = 0.5,
    rho_f: float = 0.2,
    grid_step: float = 0.4,
) -> dict:
    """Compute direct point-by-point grid illuminance + inter-reflected ambient boost."""
    dz = max(0.2, mount_h - workplane_h)
    area = room_w * room_l
    k = (room_w * room_l) / (dz * (room_w + room_l))

    x_start = min(margin, room_w * 0.25)
    x_end = max(room_w - margin, room_w * 0.75)
    y_start = min(margin, room_l * 0.25)
    y_end = max(room_l - margin, room_l * 0.75)

    nx = max(4, int((x_end - x_start) / grid_step) + 1)
    ny = max(4, int((y_end - y_start) / grid_step) + 1)
    xs = [x_start + (x_end - x_start) * i / (nx - 1) for i in range(nx)]
    ys = [y_start + (y_end - y_start) * j / (ny - 1) for j in range(ny)]

    # Inter-reflection indirect component estimate (roughly 12-25% of average direct)
    rho_avg = 0.25 * rho_c + 0.50 * rho_w + 0.25 * rho_f
    cu = estimate_cu(k, rho_c, rho_w, rho_f)
    lumen_avg = len(positions) * lumens * cu * mf / area

    values: list[float] = []
    for px in xs:
        for py in ys:
            e_dir = 0.0
            for lx, ly in positions:
                dx = px - lx
                dy = py - ly
                d2 = dx * dx + dy * dy + dz * dz
                d = math.sqrt(d2)
                cos_g = dz / d
                gamma = math.degrees(math.acos(max(-1.0, min(1.0, cos_g))))
                if ies is not None:
                    c_ang = (math.degrees(math.atan2(dy, dx)) - yaw_deg) % 360.0
                    cand = ies_candela(ies, gamma, c_ang)
                else:
                    # Standard Lambertian / cosine distribution: I(0) = lumens / pi
                    cand = (lumens / math.pi) * cos_g
                e_dir += cand * cos_g / d2
            values.append(e_dir * mf)

    e_dir_avg = sum(values) / len(values)
    # Add inter-reflection bounce proportional to room reflectance
    e_indirect = e_dir_avg * (rho_avg / (1.0 - rho_avg)) * 0.25
    total_vals = [v + e_indirect for v in values]

    e_avg = sum(total_vals) / len(total_vals)
    e_min = min(total_vals)
    e_max = max(total_vals)
    u0 = e_min / e_avg if e_avg > 0 else 0.0
    return {
        "room_index_k": round(k, 2),
        "cu_est": round(cu, 3),
        "lumen_method_e_avg": round(lumen_avg, 1),
        "grid_e_avg": round(e_avg, 1),
        "grid_e_min": round(e_min, 1),
        "grid_e_max": round(e_max, 1),
        "uniformity_u0": round(u0, 3),
        "positions": [[round(x, 3), round(y, 3)] for x, y in positions],
    }


def optimize_layout(
    room_w: float,
    room_l: float,
    mount_h: float,
    workplane_h: float,
    margin: float,
    target_lux: float,
    lumens: float,
    watts: float,
    mf: float = 0.8,
    ies: dict | None = None,
    rho_c: float = 0.7,
    rho_w: float = 0.5,
    rho_f: float = 0.2,
    min_u0: float = 0.60,
) -> dict:
    """Find best regular nx x ny luminaire array meeting target_lux and uniformity."""
    area = room_w * room_l
    dz = max(0.2, mount_h - workplane_h)
    k = (room_w * room_l) / (dz * (room_w + room_l))
    cu = estimate_cu(k, rho_c, rho_w, rho_f)
    n_est = max(1, round(target_lux * area / (lumens * cu * mf)))

    candidates: list[dict] = []
    max_n = max(4, min(16, n_est + 6))
    for nx in range(1, max_n + 1):
        for ny in range(1, max_n + 1):
            total_n = nx * ny
            if total_n < max(1, int(n_est * 0.5)) or total_n > max(6, int(n_est * 2.2) + 2):
                continue
            dx = room_w / nx
            dy = room_l / ny
            # Prefer reasonable aspect spacing ratio
            if max(dx / dy, dy / dx) > 3.2 and total_n > 2:
                continue
            pos = [((i + 0.5) * dx, (j + 0.5) * dy) for i in range(nx) for j in range(ny)]
            sim = simulate_grid(
                room_w,
                room_l,
                mount_h,
                workplane_h,
                margin,
                pos,
                lumens,
                mf=mf,
                ies=ies,
                rho_c=rho_c,
                rho_w=rho_w,
                rho_f=rho_f,
            )
            e_avg = sim["grid_e_avg"]
            u0 = sim["uniformity_u0"]
            if e_avg >= target_lux * 0.98 and u0 >= min_u0:
                score = abs(e_avg - target_lux * 1.12) / target_lux + (0.0 if u0 >= min_u0 + 0.05 else 0.5)
                candidates.append(
                    {
                        "nx": nx,
                        "ny": ny,
                        "count": total_n,
                        "spacing_m": [round(dx, 3), round(dy, 3)],
                        "wall_offset_m": [round(dx / 2, 3), round(dy / 2)],
                        "power_total_w": round(total_n * watts, 1),
                        "lpd_w_m2": round(total_n * watts / area, 2),
                        "score": round(score, 4),
                        **sim,
                    }
                )

    candidates.sort(key=lambda c: (c["score"], c["power_total_w"]))
    return {
        "input": {
            "room_m": [room_w, room_l],
            "mount_h_m": mount_h,
            "workplane_h_m": workplane_h,
            "margin_m": margin,
            "target_lux": target_lux,
            "luminaire_lm": lumens,
            "luminaire_w": watts,
            "mf": mf,
        },
        "lumen_method_n_est": n_est,
        "recommended": candidates[:3],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="DIALux pre-calculation & layout optimizer")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ies = sub.add_parser("ies", help="Inspect an IES file")
    p_ies.add_argument("path")

    p_opt = sub.add_parser("optimize", help="Recommend nx x ny layout for a rectangular room")
    p_opt.add_argument("--width", type=float, required=True, help="Room X length (m)")
    p_opt.add_argument("--length", type=float, required=True, help="Room Y length (m)")
    p_opt.add_argument("--mount-h", type=float, default=3.0, help="Luminaire mounting height (m)")
    p_opt.add_argument("--workplane-h", type=float, default=0.8, help="Workplane height (m)")
    p_opt.add_argument("--margin", type=float, default=0.5, help="Workplane wall margin (m)")
    p_opt.add_argument("--target-lux", type=float, default=300.0)
    p_opt.add_argument("--lumens", type=float, default=None, help="Luminaire flux (lm)")
    p_opt.add_argument("--watts", type=float, default=None, help="Luminaire power (W)")
    p_opt.add_argument("--ies", default=None, help="Optional .ies path")
    p_opt.add_argument("--mf", type=float, default=0.8)
    p_opt.add_argument("--min-u0", type=float, default=0.60)

    args = parser.parse_args()
    if args.cmd == "ies":
        data = parse_ies(args.path)
        data.pop("candela", None)
        print(json.dumps(data, ensure_ascii=False, indent=2))
    elif args.cmd == "optimize":
        ies = parse_ies(args.ies) if args.ies else None
        lumens = args.lumens if args.lumens is not None else (ies["lumens"] if ies else 3000.0)
        watts = args.watts if args.watts is not None else (ies["watts"] if ies else 30.0)
        res = optimize_layout(
            room_w=args.width,
            room_l=args.length,
            mount_h=args.mount_h,
            workplane_h=args.workplane_h,
            margin=args.margin,
            target_lux=args.target_lux,
            lumens=lumens,
            watts=watts,
            mf=args.mf,
            ies=ies,
            min_u0=args.min_u0,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
