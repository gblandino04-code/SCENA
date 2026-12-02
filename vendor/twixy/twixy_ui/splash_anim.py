"""Twixy Animated 3D Loading Screen  (v2).

What changed compared with v1
-----------------------------
* INSTANT START  - mount_or_resize() only creates canvas items + the loading bar (a few ms).  Every heavy
  asset (fog, filaments, 3D logo angles, rings, shockwaves ...) is baked on worker threads while the splash
  is already on screen, and the UI thread only converts finished sprites to PhotoImages (time-budgeted).
* MINIMUM 5 SECONDS - the bar can't reach 100% before ~4.65 s, and the dismiss request is deferred so the
  splash is shown for >= 5.0 s (finale burst included) even if the app finishes loading earlier.
* SMOOTH LOGO     - 60 fps drift-compensated scheduler (+ 1 ms Windows timer resolution), the logo and its
  effects update every tick, while the heavy full-resolution background is composed on separate threads at
  ~30 fps and only *pasted* by the UI thread.  The logo spin starts only when every angle is baked, uses
  96 baked angles (front half baked, back half mirrored), cross-fade + a light motion-blur trail.
* MORE WOW        - ignition intro (logo materialises with an overshoot pop), energy-reactive halo with
  continuous intensity, anamorphic light streak, spark bursts at take-off / landing / finale, glowing
  head on the loading bar, finale pulse when loading completes, live (60+ steps/s) neon filaments.

Set the environment variable TWIXY_SPLASH_FPS=1 to print the measured frame rate once per second.
"""

import math
import os
import queue
import random
import threading
import time
import traceback

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps, ImageTk

def _resolve_splash_logo_path():
    """Risolve `splash_logo_rgba.png` sia in dev (`avvia.bat`) sia in bundle PyInstaller (`_MEIPASS` / `_internal` / `twixy_ui/assets`)."""
    import sys as _sys
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(here)
    meipass = getattr(_sys, "_MEIPASS", "") or ""
    exe_dir = os.path.dirname(os.path.abspath(_sys.executable)) if getattr(_sys, "frozen", False) else ""
    candidates = [
        os.path.join(here, "assets", "splash_logo_rgba.png"),
        os.path.join(root, "assets", "splash_logo_rgba.png"),
        os.path.join(meipass, "twixy_ui", "assets", "splash_logo_rgba.png") if meipass else "",
        os.path.join(meipass, "assets", "splash_logo_rgba.png") if meipass else "",
        os.path.join(exe_dir, "twixy_ui", "assets", "splash_logo_rgba.png") if exe_dir else "",
        os.path.join(exe_dir, "assets", "splash_logo_rgba.png") if exe_dir else "",
    ]
    for p in candidates:
        if p and os.path.isfile(p):
            return p
    return os.path.join(here, "assets", "splash_logo_rgba.png")


_ASSETS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
_LOGO_RGBA_PATH = _resolve_splash_logo_path()

_BG_HEX = "#04010A"
_BG_RGB = (4, 1, 10)
_LINE_RGB = (234, 200, 255)
_HALO_RGB = (136, 54, 238)

# ---- timing ------------------------------------------------------------------------------------
_MIN_SPLASH_SEC = 5.0                              # the splash is never visible for less than this
_FINALE_SEC = 0.36                                 # completion pulse right before the dismiss
_BAR_FILL_SEC = _MIN_SPLASH_SEC - _FINALE_SEC      # the bar can't reach 100% earlier than this
_WATCHDOG_EXTRA_SEC = 1.3                          # safety net: dismiss can never hang on the animation

_TARGET_FPS = 60.0
_FRAME_SEC = 1.0 / _TARGET_FPS
_BG_FPS = 24.0                                     # background compositor rate (logo, rings, orbs & bar run at 50-60)
_BG_FRAME_SEC = 1.0 / _BG_FPS

_LOOP_SEC = 8.0           # background loop (fog + ribbons)
_LOOP_FRAMES = 24         # baked soft frames per loop (cross-faded at runtime)

_CYCLE_SEC = 5.0          # logo choreography cycle
_ANGLE_COUNT = 60         # baked logo angles (6 deg, cross-faded + motion-blurred). Must be divisible by 4.
_INTRO_SEC = 0.0          # logo is already visible at frame 0 (no delayed pop-in)
_LOGO_WAIT_MAX_SEC = 2.0  # start the show anyway if baking is unusually slow
_STALL_MAX_SEC = 1.6      # max time the first spin may wait for the remaining angles
_SPARK_N = 30


# ----------------------------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------------------------
def _smootherstep(x):
    x = max(0.0, min(1.0, float(x)))
    return x * x * x * (x * (x * 6.0 - 15.0) + 10.0)


def _ease_io_cubic(x):
    x = max(0.0, min(1.0, float(x)))
    return 4.0 * x * x * x if x < 0.5 else 1.0 - ((-2.0 * x + 2.0) ** 3) / 2.0


def _ease_out_back(x):
    x = max(0.0, min(1.0, float(x)))
    c1 = 1.70158
    c3 = c1 + 1.0
    return 1.0 + c3 * (x - 1.0) ** 3 + c1 * (x - 1.0) ** 2


def _blit_rgba(dst, src, x, y):
    sw, sh = src.size
    dw, dh = dst.size
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(dw, x + sw), min(dh, y + sh)
    if x1 <= x0 or y1 <= y0:
        return
    dst.alpha_composite(src, dest=(x0, y0), source=(x0 - x, y0 - y, x1 - x, y1 - y))


def _over_black_rgb(rgba):
    """Premultiplies an RGBA layer over black -> RGB (ready for screen blending)."""
    base = Image.new("RGBA", rgba.size, (0, 0, 0, 255))
    base.alpha_composite(rgba)
    return base.convert("RGB")


def _find_perspective_coeffs(src_pts, dst_pts):
    matrix = []
    rhs = []
    for (sx, sy), (dx, dy) in zip(src_pts, dst_pts):
        matrix.append([dx, dy, 1.0, 0.0, 0.0, 0.0, -sx * dx, -sx * dy])
        rhs.append(sx)
        matrix.append([0.0, 0.0, 0.0, dx, dy, 1.0, -sy * dx, -sy * dy])
        rhs.append(sy)
    n = 8
    aug = [matrix[i] + [rhs[i]] for i in range(n)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[piv][col]) < 1e-12:
            return (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0)
        aug[col], aug[piv] = aug[piv], aug[col]
        div = aug[col][col]
        for j in range(col, n + 1):
            aug[col][j] /= div
        for r in range(n):
            if r != col:
                fac = aug[r][col]
                if fac:
                    for j in range(col, n + 1):
                        aug[r][j] -= fac * aug[col][j]
    return tuple(aug[i][n] for i in range(n))


def _eval_cubic_bezier(p0, p1, p2, p3, t):
    mt = 1.0 - t
    a = mt * mt * mt
    b = 3.0 * mt * mt * t
    c = 3.0 * mt * t * t
    d = t * t * t
    return (
        a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0],
        a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1],
    )


def _lut(fn):
    """256-entry LUT from fn(t in 0..1) -> 0..255 (clamped)."""
    out = []
    for i in range(256):
        v = fn(i / 255.0)
        out.append(0 if v < 0.0 else (255 if v > 255.0 else int(v)))
    return out


def _radial_norm(w, h):
    """L image whose pixel value is 255 * (ellipse-normalised distance from the centre): 0 at the centre,
    255 at the middle of every edge (Pillow's raw gradient only reaches 255 in the corners)."""
    g = Image.radial_gradient("L").point(lambda v: min(255, int(v * 1.41422)))
    return g.resize((max(2, int(w)), max(2, int(h))), Image.Resampling.BICUBIC)


def _falloff_layer(rx, ry, k, amp, reach=None):
    """L layer with pixel = amp * exp(-k * d^2), d = distance normalised by the semi-axes (rx, ry).
    The layer is sized so that the gaussian is ~0 at its border (no visible box)."""
    if reach is None:
        reach = max(1.5, math.sqrt(6.5 / k))
    lw_ = max(2, int(math.ceil(2.0 * rx * reach)))
    lh_ = max(2, int(math.ceil(2.0 * ry * reach)))
    r2 = reach * reach
    return _radial_norm(lw_, lh_).point(_lut(lambda t: amp * math.exp(-k * t * t * r2)))


# Windows: default timer resolution is ~15.6 ms, which silently caps Tk's after() at ~32 fps.
_timer_refs = 0


def _win_timer_boost(on):
    global _timer_refs
    if os.name != "nt":
        return
    try:
        import ctypes

        if on:
            ctypes.windll.winmm.timeBeginPeriod(1)
            _timer_refs += 1
        elif _timer_refs > 0:
            ctypes.windll.winmm.timeEndPeriod(1)
            _timer_refs -= 1
    except Exception:
        pass


# ----------------------------------------------------------------------------------------------
# 3D logo
# ----------------------------------------------------------------------------------------------
def _load_logo_rgba_pil(target_h=230):
    if not os.path.isfile(_LOGO_RGBA_PATH):
        return None
    try:
        im = Image.open(_LOGO_RGBA_PATH).convert("RGBA")
        sw, sh = im.size
        scale = float(target_h) / float(max(1, sh))
        nw = max(32, int(round(sw * scale)))
        nh = max(32, int(round(sh * scale)))
        if (nw, nh) != (sw, sh):
            im = im.resize((nw, nh), Image.Resampling.LANCZOS)
        return im
    except Exception:
        return None


def _build_crystal_side_palettes(logo_rgba):
    w, h = logo_rgba.size
    a = logo_rgba.getchannel("A")

    def _make_grad(stops):
        strip = Image.new("RGB", (1, h))
        spx = strip.load()
        for y in range(h):
            t = y / float(max(1, h - 1))
            c = stops[-1][1]
            for i in range(len(stops) - 1):
                t0, c0 = stops[i]
                t1, c1 = stops[i + 1]
                if t0 <= t <= t1:
                    f = (t - t0) / max(1e-6, (t1 - t0))
                    c = tuple(int(c0[k] + (c1[k] - c0[k]) * f) for k in range(3))
                    break
            spx[0, y] = c
        out = strip.resize((w, h), Image.Resampling.NEAREST).convert("RGBA")
        out.putalpha(a)
        return out

    bevel = _make_grad([(0.00, (242, 206, 255)), (0.26, (194, 114, 255)), (0.60, (138, 56, 240)),
                        (0.84, (202, 128, 255)), (1.00, (156, 72, 248))])
    body = _make_grad([(0.00, (184, 98, 255)), (0.24, (118, 36, 218)), (0.50, (76, 18, 166)),
                       (0.76, (132, 48, 232)), (1.00, (86, 22, 178))])
    glint = _make_grad([(0.00, (255, 244, 255)), (0.35, (230, 178, 255)), (0.65, (176, 94, 255)),
                        (1.00, (240, 204, 255))])
    return (bevel, body, glint), (ImageOps.mirror(bevel), ImageOps.mirror(body), ImageOps.mirror(glint))


def _render_logo_3d_angle_pil(front_rgba, back_rgba, side_front_pack, side_back_pack, theta, canvas_sz):
    lw, lh = front_rgba.size
    out_w, out_h = canvas_sz
    cx, cy = out_w / 2.0, out_h / 2.0

    cos_t = math.cos(theta)
    sin_t = math.sin(theta)
    front_facing = cos_t >= 0.0
    face_src = front_rgba if front_facing else back_rgba
    bevel_src, body_src, glint_src = side_front_pack if front_facing else side_back_pack

    abs_cos = abs(cos_t)
    abs_sin = abs(sin_t)
    proj_half_w = max(2.6, (lw * 0.5) * abs_cos)

    persp_amp = 0.092 * sin_t * (1.0 if front_facing else -1.0)
    lh_half = lh * 0.5
    left_h = lh_half * (1.0 - persp_amp)
    right_h = lh_half * (1.0 + persp_amp)

    max_depth = max(36.0, lw * 0.188)
    depth_dx = (-max_depth * sin_t) if front_facing else (max_depth * sin_t)
    face_x_off = -depth_dx * 0.5
    back_x_off = +depth_dx * 0.5

    src_quad = [(0.0, 0.0), (float(lw), 0.0), (float(lw), float(lh)), (0.0, float(lh))]

    def _warp_plane(img_src, x_shift, brightness=1.0, fast=False):
        dst_quad = [
            (cx - proj_half_w + x_shift, cy - left_h),
            (cx + proj_half_w + x_shift, cy - right_h),
            (cx + proj_half_w + x_shift, cy + right_h),
            (cx - proj_half_w + x_shift, cy + left_h),
        ]
        coeffs = _find_perspective_coeffs(src_quad, dst_quad)
        filt = Image.Resampling.BILINEAR if fast else Image.Resampling.BICUBIC
        warped = img_src.transform((out_w, out_h), Image.Transform.PERSPECTIVE, coeffs, filt)
        if abs(brightness - 1.0) > 0.04:
            r, g, b, a = warped.split()
            rgb = ImageEnhance.Brightness(Image.merge("RGB", (r, g, b))).enhance(brightness)
            warped = rgb.convert("RGBA")
            warped.putalpha(a)
        return warped

    frame = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))

    span_px = abs(back_x_off - face_x_off)
    if span_px > 1.2:
        n_slices = max(6, min(12, int(round(span_px * 0.34))))
        glint_center = 0.25 + 0.50 * (0.5 + 0.5 * math.sin(theta * 2.0 + 0.4))
        for i in range(n_slices, 0, -1):
            frac = i / float(n_slices)
            sx = face_x_off + (back_x_off - face_x_off) * frac
            if frac >= 0.86 or frac <= 0.14:
                src_slice = bevel_src
                br = 0.94 + 0.24 * (1.0 - frac * 0.35)
            elif abs(frac - glint_center) < 0.13:
                src_slice = glint_src
                br = 1.08 + 0.24 * abs_sin
            else:
                src_slice = body_src
                br = 0.70 + 0.36 * (1.0 - math.sin(frac * math.pi) * 0.52)
            frame.alpha_composite(_warp_plane(src_slice, sx, brightness=br, fast=True))

    face_br = (0.86 + 0.18 * (abs_cos ** 0.50)) * (1.0 if front_facing else 0.90)
    face_plane = _warp_plane(face_src, face_x_off, brightness=face_br, fast=False)

    sheen_strength = max(0.0, math.sin(theta * 2.0 + 0.55)) * (0.30 * abs_cos)
    if sheen_strength > 0.03:
        sheen_layer = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sheen_layer)
        sweep_x = cx + face_x_off + math.sin(theta + 0.35) * (proj_half_w * 1.1)
        band_w = max(14.0, proj_half_w * 0.44)
        sd.polygon(
            [
                (sweep_x - band_w * 0.50, cy - lh_half * 1.1),
                (sweep_x + band_w * 0.50, cy - lh_half * 1.1),
                (sweep_x + band_w * 0.02, cy + lh_half * 1.1),
                (sweep_x - band_w * 0.98, cy + lh_half * 1.1),
            ],
            fill=(252, 240, 255, int(255 * sheen_strength)),
        )
        sheen_layer = sheen_layer.filter(ImageFilter.GaussianBlur(radius=7.5))
        fa = face_plane.getchannel("A")
        sheen_layer.putalpha(ImageChops.multiply(sheen_layer.getchannel("A"), fa))
        face_plane.alpha_composite(sheen_layer)

    frame.alpha_composite(face_plane)

    aura_alpha = frame.getchannel("A").filter(ImageFilter.GaussianBlur(radius=15.0))
    aura_gain = 0.50 + 0.20 * abs_sin
    aura_alpha = aura_alpha.point(lambda p: min(255, int(p * aura_gain)))
    aura = Image.new("RGBA", (out_w, out_h), (156, 60, 244, 255))
    aura.putalpha(aura_alpha)

    composed = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
    composed.alpha_composite(aura)
    composed.alpha_composite(frame)
    return composed


_BACK_LUT = [int(i * 0.93) for i in range(256)]


def _derive_back_frame(im):
    """The back-facing view at angle (pi - a) is the horizontal mirror of the front-facing view at angle a
    (the back face *is* the mirrored front by construction) -> we only render half of the angles."""
    m = ImageOps.mirror(im)
    try:
        r, g, b, a = m.split()
        return Image.merge("RGBa", (r.point(_BACK_LUT), g.point(_BACK_LUT), b.point(_BACK_LUT), a))
    except Exception:
        return m


def _logo_bake_plan(n):
    """Returns (bake order, gate).  Only the front-facing half is rendered.  The order follows the order in
    which the choreography needs the angles; 'gate' is the minimal set needed to start the show."""
    q = n // 4
    head = [0]
    for k in range(1, 7):
        head += [k, n - k]
    order = head + list(range(7, q + 1)) + list(range(3 * q, n - 6))
    return order, list(head)


def _eval_logo_choreography(t, ls):
    """Choreography (seconds inside a 5.0s cycle):
    0.00-0.40 crouch/anticipation  | 0.40-1.85 airborne fast 360° with squash&stretch & banking
    1.85-2.45 bouncy landing + shockwave | 2.45-5.00 living idle (small sway/float/roll)."""
    yaw = lift = roll = 0.0
    sx = sy = 1.0
    e = 0.0
    if t < 0.40:
        s = _smootherstep(t / 0.40)
        lift = -14.0 * s
        yaw = -10.0 * s
        sy = 1.0 - 0.075 * s
        e = 0.30 * s
    elif t < 1.85:
        p = (t - 0.40) / 1.45
        sp = _ease_io_cubic(min(1.0, p / 0.94))
        yaw = -10.0 + 370.0 * sp
        lift = -14.0 + 98.0 * (math.sin(math.pi * p) ** 0.85)
        roll = 7.0 * math.sin(2.0 * math.pi * p)
        if p < 0.14:
            sy = 0.925 + 0.14 * _smootherstep(p / 0.14)
        elif p < 0.50:
            sy = 1.0 + 0.065 * (1.0 - (p - 0.14) / 0.36)
        elif p < 0.88:
            sy = 1.0 + 0.035 * _smootherstep((p - 0.50) / 0.38)
        else:
            sy = 1.035 - 0.115 * _smootherstep((p - 0.88) / 0.12)
        e = 0.30 + 0.70 * (math.sin(math.pi * p) ** 0.7)
    elif t < 2.45:
        q = (t - 1.85) / 0.60
        dm = math.exp(-5.0 * q)
        sy = 1.0 - 0.08 * dm * math.cos(2.0 * math.pi * 1.7 * q)
        lift = -14.0 * dm * math.cos(2.0 * math.pi * 1.1 * q)
        yaw = 7.0 * dm * math.sin(2.0 * math.pi * 1.6 * q)
        roll = -2.5 * dm * math.sin(2.0 * math.pi * 1.3 * q)
        e = 0.30 * math.exp(-3.0 * q)
    else:
        p = (t - 2.45) / 2.55
        env = _smootherstep(p / 0.2) * _smootherstep((1.0 - p) / 0.2)
        yaw = 17.0 * env * math.sin(2.0 * math.pi * 1.5 * p)
        lift = 7.0 * env * math.sin(2.0 * math.pi * 1.0 * p + 0.6)
        roll = 2.6 * env * math.sin(2.0 * math.pi * 1.5 * p + 0.9)
        sy = 1.0 + 0.010 * env * math.sin(4.0 * math.pi * p)
    sx = 1.0 + (1.0 - sy) * 0.55
    height_01 = max(0.0, min(1.0, (lift + 14.0) / 98.0))
    return {"yaw": yaw, "lift": lift * ls, "roll": roll, "sx": sx, "sy": sy, "e": e, "height": height_01}


# ----------------------------------------------------------------------------------------------
# background: ribbons, fog, lines
# ----------------------------------------------------------------------------------------------
# (p0, p1, p2, p3, veil_dir, width_f, wave_amp_f, wave_freq, ph0, veil_rgb, flare_u, flare_idx, line_gain)
_RIBBON_SPECS = [
    ((-0.06, 0.28), (0.14, 0.08), (0.28, 0.22), (0.46, -0.06), +1.0, 0.24, 0.022, 0.85, 0.0, (128, 38, 238), 0.44, 0, 1.00),
    ((-0.06, 0.12), (0.14, 0.26), (0.24, 0.06), (0.36, -0.06), -1.0, 0.20, 0.018, 0.75, 1.5, (104, 28, 212), None, -1, 0.70),
    ((0.52, -0.06), (0.68, 0.34), (0.84, 0.16), (1.06, -0.02), -1.0, 0.22, 0.020, 0.80, 3.1, (118, 34, 226), 0.62, 1, 0.85),
    ((-0.06, 0.44), (0.14, 0.56), (0.22, 0.74), (-0.06, 0.88), -1.0, 0.16, 0.016, 0.70, 2.3, (96, 26, 200), None, -1, 0.60),
    ((0.46, 1.08), (0.66, 0.64), (0.82, 0.44), (1.06, 0.42), +1.0, 0.28, 0.024, 0.85, 2.0, (134, 42, 244), 0.58, 0, 1.00),
    ((-0.06, 0.90), (0.24, 0.74), (0.66, 1.02), (1.06, 0.72), +1.0, 0.22, 0.020, 0.90, 4.7, (118, 34, 232), 0.76, 1, 0.90),
]

# (tpl, x, y, size(of width), aspect, expand_amp, ax, ay, kx, ky, phase0, rot_turns, alpha)
_FOG_SPECS = [
    (0, 0.10, 0.20, 0.85, 0.75, 0.18, 0.06, 0.05, 1, 1, 0.0, +1, 0.80),
    (1, 0.90, 0.18, 0.80, 0.72, 0.16, 0.05, 0.06, 1, 2, 1.3, -1, 0.74),
    (2, 0.12, 0.82, 0.90, 0.70, 0.20, 0.06, 0.04, 2, 1, 2.5, +1, 0.82),
    (1, 0.88, 0.80, 0.95, 0.74, 0.18, 0.05, 0.05, 1, 1, 3.8, -1, 0.95),
    (3, 0.50, 0.44, 0.95, 0.62, 0.14, 0.03, 0.03, 1, 2, 0.7, 0, 0.62),
    (0, 0.30, 0.60, 0.60, 0.80, 0.30, 0.07, 0.05, 1, 1, 4.9, +1, 0.62),
    (4, 0.70, 0.50, 0.50, 0.60, 0.28, 0.08, 0.06, 2, 1, 2.0, -1, 0.66),
    (4, 0.22, 0.40, 0.42, 0.50, 0.30, 0.07, 0.05, 1, 2, 5.2, +1, 0.60),
    (3, 0.62, 0.12, 0.45, 0.55, 0.30, 0.06, 0.05, 2, 2, 0.3, -1, 0.60),
    (2, 0.40, 0.90, 0.50, 0.50, 0.30, 0.08, 0.04, 1, 1, 1.9, +1, 0.60),
    (4, 0.80, 0.40, 0.40, 0.50, 0.30, 0.06, 0.07, 1, 2, 3.3, -1, 0.55),
    (3, 0.18, 0.08, 0.50, 0.55, 0.30, 0.05, 0.06, 2, 1, 4.2, +1, 0.58),
]

# bokeh: (x0, y0, vx, vy, sprite, sway, phase)
_PARTICLES = [
    (0.08, 0.24, 1, -1, 2, 0.015, 0.2), (0.11, 0.36, 1, 0, 3, 0.018, 1.1),
    (0.09, 0.56, 1, 1, 1, 0.014, 2.4), (0.17, 0.85, 1, -1, 0, 0.012, 3.7),
    (0.22, 0.31, 1, 1, 1, 0.016, 4.9), (0.21, 0.44, 1, 0, 0, 0.013, 0.8),
    (0.38, 0.15, 1, -1, 2, 0.014, 1.9), (0.32, 0.62, 1, 1, 0, 0.012, 3.1),
    (0.16, 0.72, 1, 0, 1, 0.015, 5.2), (0.04, 0.68, 1, -1, 2, 0.016, 2.0),
    (0.28, 0.21, 1, 1, 0, 0.012, 4.1), (0.45, 0.08, 1, 0, 0, 0.010, 5.8),
    (0.66, 0.14, -1, 1, 1, 0.014, 0.5), (0.73, 0.09, 1, 1, 2, 0.016, 1.7),
    (0.81, 0.32, 1, -1, 3, 0.018, 2.9), (0.87, 0.68, 1, -1, 3, 0.016, 4.3),
    (0.92, 0.45, 1, 0, 1, 0.015, 5.5), (0.77, 0.52, -1, 1, 0, 0.012, 1.3),
    (0.69, 0.82, 1, -1, 1, 0.014, 2.6), (0.58, 0.89, 1, 0, 0, 0.011, 3.9),
    (0.84, 0.19, 1, 1, 0, 0.012, 0.9), (0.95, 0.76, -1, -1, 1, 0.015, 4.7),
    (0.30, 0.88, 1, 0, 1, 0.013, 2.2), (0.63, 0.33, 1, -1, 0, 0.010, 3.5),
    (0.14, 0.12, 1, 1, 1, 0.014, 5.1), (0.91, 0.22, -1, 1, 2, 0.016, 1.5),
    (0.52, 0.18, -1, 1, 0, 0.012, 2.8), (0.42, 0.78, 1, -1, 1, 0.013, 4.4),
]


def _ribbon_ridge(spec, phase, n, rw, rh):
    p0, p1, p2, p3, _vd, _wf, wamp, wfreq, ph0 = spec[:9]
    q0, q1, q2, q3 = [(p[0] * rw, p[1] * rh) for p in (p0, p1, p2, p3)]
    amp = rh * wamp
    pts = []
    for i in range(n + 1):
        u = i / float(n)
        bx, by = _eval_cubic_bezier(q0, q1, q2, q3, u)
        a = 2.0 * math.pi * wfreq * u - phase + ph0
        pts.append((bx + amp * 0.35 * math.cos(a), by + amp * math.sin(a)))
    return pts


def _build_fog_templates():
    palette = [
        (122, 36, 226),   # violet
        (150, 52, 238),   # bright violet
        (84, 24, 186),    # deep indigo-violet
        (170, 70, 240),   # orchid
        (104, 54, 230),   # blue-violet
    ]
    lobe_sets = [
        [(0.42, 0.46, 0.36, 0.28, 118), (0.60, 0.40, 0.30, 0.25, 98), (0.50, 0.62, 0.34, 0.22, 90), (0.32, 0.56, 0.24, 0.20, 74)],
        [(0.48, 0.48, 0.34, 0.30, 112), (0.34, 0.38, 0.28, 0.24, 86), (0.65, 0.58, 0.26, 0.22, 84), (0.54, 0.34, 0.24, 0.18, 70)],
        [(0.50, 0.50, 0.40, 0.26, 126), (0.36, 0.58, 0.28, 0.24, 92), (0.64, 0.42, 0.28, 0.24, 90)],
        [(0.46, 0.52, 0.30, 0.24, 96), (0.58, 0.46, 0.28, 0.22, 86), (0.40, 0.42, 0.22, 0.20, 72)],
        [(0.50, 0.50, 0.24, 0.17, 130), (0.38, 0.46, 0.16, 0.12, 100), (0.64, 0.54, 0.18, 0.13, 100)],
    ]
    out = []
    for rgb, lobes in zip(palette, lobe_sets):
        sz = 192
        im = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        for cxf, cyf, rxf, ryf, al in lobes:
            cx, cy = sz * cxf, sz * cyf
            rx, ry = sz * rxf, sz * ryf
            d.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=rgb + (al,))
        out.append(im.filter(ImageFilter.GaussianBlur(radius=26.0)))
    return out


def _build_optical_flare_sprite(w=110, h=46):
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    px = im.load()
    cx, cy = (w - 1) * 0.5, (h - 1) * 0.5
    for y in range(h):
        dy = (y - cy) / max(1.0, h * 0.46)
        dy2 = dy * dy
        for x in range(w):
            dx = (x - cx) / max(1.0, w * 0.48)
            dx2 = dx * dx
            aura = math.exp(-(dx2 * 5.2 + dy2 * 3.8))
            streak = math.exp(-(dx2 * 2.4 + (dy * 5.2) ** 2))
            core = math.exp(-((dx * 7.8) ** 2 + (dy * 4.5) ** 2))
            v_violet = aura * 0.55 + streak * 0.65
            v_white = core * 0.95 + streak * 0.28
            a = min(1.0, v_violet * 0.92 + v_white * 0.96)
            if a < 0.015:
                continue
            r = int(min(255, 168 * v_violet + 255 * v_white))
            g = int(min(255, 68 * v_violet + 236 * v_white))
            b = int(min(255, 255 * v_violet + 255 * v_white))
            px[x, y] = (r, g, b, int(min(255, a * 235)))
    return im


def _build_base_backdrop(lw, lh):
    g = Image.radial_gradient("L").point(lambda v: int(255 * max(0.0, 1.0 - v / 255.0) ** 2.0 * 0.50))
    g = g.resize((int(lw * 1.15), int(lh * 1.35)), Image.Resampling.BICUBIC)
    mask = Image.new("L", (lw, lh), 0)
    mask.paste(g, (int(lw * 0.5 - g.width / 2), int(lh * 0.42 - g.height / 2)))
    return Image.composite(Image.new("RGB", (lw, lh), (44, 13, 90)), Image.new("RGB", (lw, lh), _BG_RGB), mask)


def _render_soft_frame(lw, lh, base_rgb, fog_tpls, flare_sprites, t_norm):
    """Low-res soft layer: dynamic swirling fog + translucent silk veils + neon bloom + soft flares."""
    phase = 2.0 * math.pi * t_norm

    # --- dynamic fog: breathing / drifting / slowly swirling clouds -----------------------------
    fog = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
    for ti, xf, yf, size_f, asp, eamp, ax, ay, kx, ky, ph0, rot_k, alpha in _FOG_SPECS:
        tpl = fog_tpls[ti % len(fog_tpls)]
        s = size_f * (1.0 + eamp * math.sin(phase + ph0))
        fw = max(48, int(lw * s))
        fh = max(32, int(fw * asp))
        cloud = tpl.resize((fw, fh), Image.Resampling.BILINEAR)
        if rot_k:
            cloud = cloud.rotate(-rot_k * 360.0 * t_norm + math.degrees(ph0) * 0.3,
                                 resample=Image.Resampling.BILINEAR, expand=True)
        op = alpha * (0.72 + 0.28 * math.sin(phase * (1 if kx == 1 else 2) + ph0 + 0.8))
        cloud.putalpha(cloud.getchannel("A").point(lambda p, g=op: int(p * g)))
        cx = int((xf + ax * math.sin(phase * kx + ph0)) * lw) - cloud.width // 2
        cy = int((yf + ay * math.cos(phase * ky + ph0)) * lh) - cloud.height // 2
        _blit_rgba(fog, cloud, cx, cy)
    img = ImageChops.screen(base_rgb, _over_black_rgb(fog))

    # --- silk veils + neon bloom -------------------------------------------------------------------
    veil = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
    vd = ImageDraw.Draw(veil)
    bloom = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bloom)
    flares = []
    n_seg = 56
    for spec in _RIBBON_SPECS:
        vdir, wf, vrgb, flare_u, flare_idx = spec[4], spec[5], spec[9], spec[10], spec[11]
        ph0 = spec[8]
        ridge = _ribbon_ridge(spec, phase, n_seg, lw, lh)
        normals = []
        for i in range(n_seg + 1):
            i0, i1 = max(0, i - 1), min(n_seg, i + 1)
            tx, ty = ridge[i1][0] - ridge[i0][0], ridge[i1][1] - ridge[i0][1]
            ln = max(1e-4, math.hypot(tx, ty))
            nx, ny = -ty / ln, tx / ln
            if ny * vdir < 0:
                nx, ny = -nx, -ny
            normals.append((nx, ny))
        max_w = lh * wf
        bands = [
            (1.00, (int(vrgb[0] * 0.52), int(vrgb[1] * 0.42), int(vrgb[2] * 0.64), 38)),
            (0.68, (int(vrgb[0] * 0.72), int(vrgb[1] * 0.62), int(vrgb[2] * 0.82), 52)),
            (0.40, (int(vrgb[0] * 0.90), int(vrgb[1] * 0.82), int(vrgb[2] * 0.95), 68)),
            (0.20, (vrgb[0], vrgb[1], vrgb[2], 88)),
            (0.08, (min(255, vrgb[0] + 55), min(255, vrgb[1] + 45), 255, 108)),
        ]
        for b_frac, fill in bands:
            outer = []
            for i in range(n_seg + 1):
                u = i / float(n_seg)
                w_mod = 0.58 + 0.50 * (0.5 + 0.5 * math.sin(2.0 * math.pi * 0.9 * u - phase + ph0 + 0.6))
                dist = max_w * b_frac * w_mod
                outer.append((ridge[i][0] + normals[i][0] * dist, ridge[i][1] + normals[i][1] * dist))
            vd.polygon(ridge + list(reversed(outer)), fill=fill)
        bd.line(ridge, fill=(min(255, vrgb[0] + 45), min(255, vrgb[1] + 28), 255, 150), width=4)
        if flare_u is not None and flare_idx >= 0:
            u_g = max(0.10, min(0.90, flare_u + 0.06 * math.sin(phase + ph0)))
            gx, gy = ridge[int(round(u_g * n_seg))]
            flares.append((gx, gy, flare_idx, 0.78 + 0.22 * math.sin(2.0 * phase + ph0)))

    veil = veil.filter(ImageFilter.GaussianBlur(radius=6.0))
    bloom = bloom.filter(ImageFilter.GaussianBlur(radius=2.6))
    img = ImageChops.screen(img, _over_black_rgb(veil))
    img = ImageChops.screen(img, _over_black_rgb(bloom))

    if flares:
        acc = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
        for gx, gy, fi, fint in flares:
            spr = flare_sprites[fi % len(flare_sprites)]
            spr = spr.copy()
            spr.putalpha(spr.getchannel("A").point(lambda p, g=fint: int(p * g)))
            _blit_rgba(acc, spr, int(gx) - spr.width // 2, int(gy) - spr.height // 2)
        img = ImageChops.screen(img, _over_black_rgb(acc))
    return img


def _render_line_mask(W, H, t_norm):
    """Full-res, 2x-supersampled (BOX-filtered) razor-sharp neon filaments + glint stars as an L mask."""
    SS = 2
    hw, hh = W * SS, H * SS
    phase = 2.0 * math.pi * t_norm
    m = Image.new("L", (hw, hh), 0)
    d = ImageDraw.Draw(m)
    n = 110
    for spec in _RIBBON_SPECS:
        ph0, flare_u, flare_idx, gain = spec[8], spec[10], spec[11], spec[12]
        pts = _ribbon_ridge(spec, phase, n, hw, hh)
        for i in range(n):
            u = (i + 0.5) / float(n)
            fi = _smootherstep(u / 0.10) * _smootherstep((1.0 - u) / 0.10)
            mod = 0.80 + 0.20 * math.sin(2.0 * math.pi * 1.3 * u - phase + ph0 + 0.9)
            val = int(255 * fi * mod * gain)
            if val <= 3:
                continue
            d.line([pts[i], pts[i + 1]], fill=val, width=4)
            x, y = pts[i + 1]
            d.ellipse((x - 2.0, y - 2.0, x + 2.0, y + 2.0), fill=val)
        if flare_u is not None and flare_idx >= 0:
            u_g = max(0.10, min(0.90, flare_u + 0.06 * math.sin(phase + ph0)))
            gi = int(round(u_g * n))
            gx, gy = pts[gi]
            i0, i1 = max(0, gi - 2), min(n, gi + 2)
            tx, ty = pts[i1][0] - pts[i0][0], pts[i1][1] - pts[i0][1]
            ln = max(1e-4, math.hypot(tx, ty))
            tx, ty = tx / ln, ty / ln
            nx, ny = -ty, tx
            inten = 0.80 + 0.20 * math.sin(2.0 * phase + ph0)
            L = hh * 0.060 * (0.85 + 0.15 * inten)
            wd = 2.4
            v = int(255 * inten)
            d.polygon([(gx - tx * L, gy - ty * L), (gx + nx * wd, gy + ny * wd), (gx + tx * L, gy + ty * L), (gx - nx * wd, gy - ny * wd)], fill=v)
            L2 = L * 0.42
            d.polygon([(gx - nx * L2, gy - ny * L2), (gx + tx * wd, gy + ty * wd), (gx + nx * L2, gy + ny * L2), (gx - tx * wd, gy - ty * wd)], fill=int(v * 0.85))
            dx1, dy1 = (tx + nx) * 0.7071, (ty + ny) * 0.7071
            dx2, dy2 = (tx - nx) * 0.7071, (ty - ny) * 0.7071
            L3 = L * 0.30
            for ddx, ddy in ((dx1, dy1), (dx2, dy2)):
                d.polygon([(gx - ddx * L3, gy - ddy * L3), (gx - ddy * 1.6, gy + ddx * 1.6), (gx + ddx * L3, gy + ddy * L3), (gx + ddy * 1.6, gy - ddx * 1.6)], fill=int(v * 0.6))
            r = 4.0
            d.ellipse((gx - r, gy - r, gx + r, gy + r), fill=v)
    return m.resize((W, H), Image.Resampling.BOX)


# ----------------------------------------------------------------------------------------------
# sprites (PIL only: they are built on worker threads, PhotoImages are made on the UI thread)
# ----------------------------------------------------------------------------------------------
def _build_particle_sprites_pil():
    sprites = []
    specs = [
        (6, (168, 85, 247), (243, 232, 255)),
        (9, (147, 51, 234), (233, 213, 255)),
        (13, (139, 92, 246), (221, 214, 254)),
        (17, (126, 34, 206), (216, 180, 254)),
        (21, (168, 85, 247), (250, 245, 255)),
    ]
    for sz, outer_rgb, core_rgb in specs:
        im = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
        px = im.load()
        half = (sz - 1) / 2.0
        for y in range(sz):
            for x in range(sz):
                d = math.hypot((x - half) / max(1.0, half), (y - half) / max(1.0, half))
                if d >= 1.0:
                    continue
                core = math.exp(-((d * 2.5) ** 2))
                halo = (1.0 - d) ** 2.3
                r = int(outer_rgb[0] * (1.0 - core) + core_rgb[0] * core)
                g = int(outer_rgb[1] * (1.0 - core) + core_rgb[1] * core)
                b = int(outer_rgb[2] * (1.0 - core) + core_rgb[2] * core)
                a = int(min(255, (halo * 0.72 + core * 0.94) * 238))
                px[x, y] = (r, g, b, a)
        sprites.append(im)
    return sprites


def _build_halo_base(hw, hh):
    """Radial purple halo as an L mask (scaled per frame by the energy of the scene)."""
    return _radial_norm(hw, hh).point(_lut(lambda t: 255.0 * max(0.0, 1.0 - t) ** 2.2 * 0.52))


def _build_ring_sprites_pil(w, h):
    """Two crossing gyroscope rings split into BACK arcs (behind logo) and FRONT arcs (in front of logo)."""
    SS = 3
    iw, ih = w * SS, h * SS
    rings = [
        (0.47, 0.200, 14.0, (208, 156, 255, 235), 5),
        (0.41, 0.250, -9.0, (166, 104, 248, 175), 4),
    ]
    geoms = []
    back = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
    front = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
    for A_f, B_f, tilt, col, wd in rings:
        A, B, phi = A_f * iw, B_f * ih, math.radians(tilt)
        geoms.append((A_f * w, B_f * h, phi))

        def pt(a, A=A, B=B, phi=phi):
            x0, y0 = A * math.cos(a), B * math.sin(a)
            return (iw * 0.5 + x0 * math.cos(phi) + y0 * math.sin(phi),
                    ih * 0.5 - x0 * math.sin(phi) + y0 * math.cos(phi))

        for img, a0, a1, gain in ((back, math.pi, 2.0 * math.pi, 0.62), (front, 0.0, math.pi, 1.0)):
            pts = [pt(a0 + (a1 - a0) * i / 140.0) for i in range(141)]
            c = (col[0], col[1], col[2], int(col[3] * gain))
            ImageDraw.Draw(img).line(pts, fill=c, width=wd, joint="curve")
    base_imgs = []
    for img in (back, front):
        glow = img.filter(ImageFilter.GaussianBlur(radius=6.0))
        comp = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
        comp.alpha_composite(glow)
        comp.alpha_composite(img)
        base_imgs.append(comp.resize((w, h), Image.Resampling.LANCZOS))
    variants = []
    for g in (0.65, 1.0, 1.45):
        pair = []
        for im in base_imgs:
            v = im.copy()
            v.putalpha(im.getchannel("A").point(lambda p, gg=g: min(255, int(p * gg))))
            pair.append(v)
        variants.append(pair)
    return variants, geoms


def _build_floor_sprites_pil(base_w=420, base_h=68, n_levels=16):
    """Height-reactive floor shadow + glow.  Built with PIL gradients (no per-pixel python loops)."""
    gw = max(110, base_w // 2)
    gh = max(22, base_h // 2)
    cx, cy = gw * 0.5, gh * 0.52

    def place(layer, ccx, ccy):
        c = Image.new("L", (gw, gh), 0)
        c.paste(layer, (int(round(ccx - layer.width / 2.0)), int(round(ccy - layer.height / 2.0))))
        return c

    win = _radial_norm(gw, gh).point(_lut(lambda t: 255.0 * min(1.0, max(0.0, (1.0 - t) / 0.30))))
    frames = []
    for i in range(n_levels):
        hgt = (i / float(n_levels - 1)) if n_levels > 1 else 0.20
        sh_rx, sh_ry = gw * (0.28 + 0.17 * hgt), gh * (0.22 + 0.15 * hgt)
        sh_alpha = 190.0 * (1.0 - 0.60 * hgt)
        gl_rx, gl_ry = gw * (0.34 + 0.15 * hgt), gh * (0.28 + 0.14 * hgt)
        bright = 1.28 - 0.68 * hgt
        sh = place(_falloff_layer(sh_rx, sh_ry, 2.2, sh_alpha), cx, cy + gh * 0.06)
        outer = place(_falloff_layer(gl_rx, gl_ry, 2.6, 165.0 * bright), cx, cy - gh * 0.03)
        core = place(_falloff_layer(gl_rx / 3.1, gl_ry / 2.8, 1.0, 228.0 * bright), cx, cy - gh * 0.03)
        im = Image.new("RGBA", (gw, gh), (2, 0, 6, 0))
        im.putalpha(sh)
        v = Image.new("RGBA", (gw, gh), (138, 50, 244, 0))
        v.putalpha(outer)
        wl = Image.new("RGBA", (gw, gh), (255, 232, 255, 0))
        wl.putalpha(core)
        im = Image.alpha_composite(im, v)
        im = Image.alpha_composite(im, wl)
        im.putalpha(ImageChops.multiply(im.getchannel("A"), win))     # soft window: no visible sprite box
        frames.append(im.resize((base_w, base_h), Image.Resampling.BICUBIC))
    return frames


def _build_shockwave_sprites_pil(sw, sh, count=12):
    """Expanding, fading elliptical shockwave rings (cheap: ring drawn at 2x, glow blurred at final size)."""
    SS = 2
    frames = []
    for k in range(count):
        p = k / float(count - 1)
        iw, ih = sw * SS, sh * SS
        rx = iw * 0.5 * (0.14 + 0.84 * (1.0 - (1.0 - p) ** 2))
        ry = rx * (sh / float(sw))
        a = int(235 * (1.0 - p) ** 1.5)
        if a <= 3:
            frames.append(Image.new("RGBA", (sw, sh), (0, 0, 0, 0)))
            continue
        im = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
        bb = (iw * 0.5 - rx, ih * 0.5 - ry, iw * 0.5 + rx, ih * 0.5 + ry)
        ImageDraw.Draw(im).ellipse(bb, outline=(214, 164, 255, a), width=max(2, int(round((7.0 - 3.0 * p) * SS / 3.0))))
        im = im.resize((sw, sh), Image.Resampling.LANCZOS)
        glow = im.filter(ImageFilter.GaussianBlur(radius=3.2))
        comp = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        comp.alpha_composite(glow)
        comp.alpha_composite(im)
        frames.append(comp)
    return frames


def _build_streak_sprites_pil(w, h, levels=5):
    """Anamorphic horizontal light streak (5 intensity levels)."""
    g = _radial_norm(w, h)
    outer = g.point(_lut(lambda t: 255.0 * math.exp(-5.5 * t * t)))
    core = g.point(_lut(lambda t: 255.0 * math.exp(-24.0 * t * t)))
    out = []
    for i in range(levels):
        gain = (i + 1) / float(levels)
        im = Image.new("RGBA", (w, h), (196, 146, 255, 0))
        im.putalpha(outer.point(lambda p, gg=gain: int(p * gg * 0.78)))
        wl = Image.new("RGBA", (w, h), (255, 244, 255, 0))
        wl.putalpha(core.point(lambda p, gg=gain: int(p * gg * 0.95)))
        im.alpha_composite(wl)
        out.append(im)
    return out


def _build_bar_head_sprites_pil():
    """Glowing comet head at the tip of the loading bar (small / normal / finale burst)."""
    out = []
    for size, gain in ((38, 0.78), (50, 1.0), (92, 1.0)):
        g = _radial_norm(size, size)
        outer = g.point(_lut(lambda t, gg=gain: 255.0 * max(0.0, 1.0 - t) ** 1.9 * 0.80 * gg))
        core = g.point(_lut(lambda t, gg=gain: 255.0 * math.exp(-(t * 3.4) ** 2) * gg))
        im = Image.new("RGBA", (size, size), (176, 96, 255, 0))
        im.putalpha(outer)
        wl = Image.new("RGBA", (size, size), (255, 244, 255, 0))
        wl.putalpha(core)
        im.alpha_composite(wl)
        out.append(im)
    return out


def _build_bar_track_pil(bar_w, bar_h):
    pad = 10
    tw, th = bar_w + pad * 2, bar_h + pad * 2
    s = 2
    iw, ih = tw * s, th * s
    p = pad * s
    rad = (bar_h * s) // 2
    glow = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
    ImageDraw.Draw(glow).rounded_rectangle((p - 2, p - 2, iw - p + 2, ih - p + 2), radius=rad + 2, outline=(147, 51, 234, 155), width=6)
    glow = glow.filter(ImageFilter.GaussianBlur(radius=7.0))
    track = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
    ImageDraw.Draw(track).rounded_rectangle((p, p, iw - p - 1, ih - p - 1), radius=rad, fill=(10, 4, 22, 215), outline=(142, 84, 232, 200), width=3)
    out = Image.new("RGBA", (iw, ih), (0, 0, 0, 0))
    out.alpha_composite(glow)
    out.alpha_composite(track)
    return out.resize((tw, th), Image.Resampling.LANCZOS), pad


def _build_bar_track_photo(bar_w, bar_h):
    im, pad = _build_bar_track_pil(bar_w, bar_h)
    return ImageTk.PhotoImage(im), pad


def _load_pct_font(px_size):
    for fname in ("seguisb.ttf", "segoeui.ttf", "arialbd.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", fname), px_size)
        except Exception:
            try:
                return ImageFont.truetype(fname, px_size)
            except Exception:
                pass
    return ImageFont.load_default()


def _render_pct_sprite_pil(txt, font):
    """Renders crisp anti-aliased percentage text (e.g. '68%') into a tiny cached RGBA sprite."""
    dummy = Image.new("RGBA", (1, 1), (0, 0, 0, 0))
    bb = ImageDraw.Draw(dummy).textbbox((0, 0), txt, font=font)
    tw = max(12, bb[2] - bb[0] + 10)
    th = max(12, bb[3] - bb[1] + 10)
    im = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((5 - bb[0], 5 - bb[1]), txt, font=font, fill=(196, 181, 253, 255))
    return im


def _paste_center_rgba(dst_rgb, spr_rgba, cx, cy):
    if spr_rgba is None:
        return
    x = int(round(cx - spr_rgba.width * 0.5))
    y = int(round(cy - spr_rgba.height * 0.5))
    dst_rgb.paste(spr_rgba, (x, y), spr_rgba)


class _Win32DirectBlitter:
    """Blits native-res RGB PIL frames directly to a Tkinter Canvas HWND via GDI SetDIBitsToDevice (~1.6ms/frame),
    completely bypassing Tcl/Tk's software PhotoImage & RGBA canvas compositor for rock-solid 45-60 FPS."""

    def __init__(self, hwnd, w, h):
        import ctypes
        import ctypes.wintypes as wt

        self.hwnd = int(hwnd)
        self.w = int(w)
        self.h = int(h)
        self.lock = threading.Lock()
        self.closed = False
        self.last_raw = None

        self._u32 = ctypes.windll.user32
        self._g32 = ctypes.windll.gdi32
        self._byref = ctypes.byref

        class _BMIH(ctypes.Structure):
            _fields_ = [
                ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
            ]

        bmi = _BMIH()
        bmi.biSize = ctypes.sizeof(_BMIH)
        bmi.biWidth = self.w
        bmi.biHeight = -self.h
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        self._bmi = bmi
        self._g32.SetDIBitsToDevice.argtypes = [
            wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD, wt.DWORD,
            ctypes.c_int, ctypes.c_int, wt.UINT, wt.UINT,
            ctypes.c_void_p, ctypes.c_void_p, wt.UINT,
        ]
        self._g32.SetDIBitsToDevice.restype = ctypes.c_int
        self._u32.IsWindowVisible.argtypes = [wt.HWND]
        self._u32.IsWindowVisible.restype = wt.BOOL
        self._u32.GetDC.argtypes = [wt.HWND]
        self._u32.GetDC.restype = wt.HDC
        self._u32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]

    def blit_rgb(self, img_rgb):
        if self.closed or img_rgb is None or img_rgb.size != (self.w, self.h):
            return False
        raw = img_rgb.tobytes("raw", "BGRX")
        self.last_raw = raw
        return self._blit_raw(raw)

    def repaint_last(self):
        raw = self.last_raw
        if raw is not None and not self.closed:
            self._blit_raw(raw)

    def _blit_raw(self, raw):
        with self.lock:
            if self.closed:
                return False
            if not self._u32.IsWindowVisible(self.hwnd):
                return False
            hdc = self._u32.GetDC(self.hwnd)
            if not hdc:
                return False
            try:
                self._g32.SetDIBitsToDevice(
                    hdc, 0, 0, self.w, self.h, 0, 0, 0, self.h,
                    raw, self._byref(self._bmi), 0,
                )
                return True
            finally:
                self._u32.ReleaseDC(self.hwnd, hdc)

    def close(self):
        with self.lock:
            self.closed = True
            self.last_raw = None


def _build_bar_assets(inner_w, inner_h):
    """Pre-baked gradient strip (with gloss) + shimmer sprite.  Per frame we only crop/paste (no per-pixel python)."""
    strip = Image.new("RGB", (inner_w, 1))
    for x in range(inner_w):
        u = min(1.0, x / float(max(1, inner_w - 1)))
        strip.putpixel((x, 0), (int(240 - 94 * (u ** 0.9)), int(220 - 166 * (u ** 0.78)), int(255 - 12 * u)))
    base = strip.resize((inner_w, inner_h), Image.Resampling.NEAREST)
    gloss_mask = Image.new("L", (inner_w, inner_h), 0)
    ImageDraw.Draw(gloss_mask).rectangle((0, 0, inner_w, max(2, inner_h // 4)), fill=58)
    base = Image.composite(Image.new("RGB", (inner_w, inner_h), (255, 246, 255)), base, gloss_mask)

    sw = max(28, int(inner_w * 0.30))
    prof = Image.new("L", (sw, 1))
    for x in range(sw):
        prof.putpixel((x, 0), int(255.0 * math.exp(-(((x - sw * 0.5) / (sw * 0.17)) ** 2))))
    prof = prof.resize((sw, inner_h), Image.Resampling.NEAREST)
    shim = Image.merge("RGB", (prof.point(lambda p: int(p * 46 / 255)),
                               prof.point(lambda p: int(p * 40 / 255)),
                               prof.point(lambda p: int(p * 20 / 255))))
    return base, shim


# ----------------------------------------------------------------------------------------------
# background compositor (runs on worker threads, PIL releases the GIL for the heavy parts)
# ----------------------------------------------------------------------------------------------
class _BgCtx:
    pass


class _BgBox:
    def __init__(self):
        self.lock = threading.Lock()
        self.frame = None
        self.t = 0.0
        self.seq = 0


def _pick(lst, i):
    n = len(lst)
    for d in range(0, n):
        for cand in ((i - d) % n, (i + d) % n):
            if lst[cand] is not None:
                return lst[cand]
    return None


def _compose_bg_frame(ctx, t_abs):
    """Full-res background: cross-faded soft layer + LIVE neon filaments + energy halo + bokeh."""
    w, h = ctx.w, ctx.h
    elapsed = t_abs - ctx.t0
    norm = (elapsed % _LOOP_SEC) / _LOOP_SEC
    pos = norm * _LOOP_FRAMES
    i0 = int(pos) % _LOOP_FRAMES
    f = pos - int(pos)
    i1 = (i0 + 1) % _LOOP_FRAMES

    sa = ctx.soft[i0]
    if sa is None:
        sa = _pick(ctx.soft, i0)
    if sa is None:
        sa = ctx.base
    sb = ctx.soft[i1]
    soft = Image.blend(sa, sb, f) if (sb is not None and sb is not sa and f > 0.02) else sa
    up = soft.resize((w, h), Image.Resampling.BILINEAR)

    up.paste(_LINE_RGB, (0, 0, w, h), _render_line_mask(w, h, norm))

    gain = min(1.35, 0.30 + 0.72 * ctx.e)
    hm = ctx.halo_base.point(lambda p, g=gain: min(255, int(p * g)))
    up.paste(_HALO_RGB, (int(ctx.cx - hm.width * 0.5), int(ctx.cy - ctx.lift * 0.6 - hm.height * 0.5)), hm)

    phase = 2.0 * math.pi * norm
    for (x0, y0, vx, vy, sp_i, sw, po), (rgb, a_full, a_dim) in zip(_PARTICLES, ctx.part):
        px_n = (x0 + vx * norm * 0.14 + sw * math.sin(phase + po)) % 1.0
        py_n = (y0 + vy * norm * 0.10 + sw * 0.8 * math.cos(phase + po)) % 1.0
        tw = math.sin(phase * 3.0 + po * 2.0)
        up.paste(rgb, (int(px_n * w - rgb.width * 0.5), int(py_n * h - rgb.height * 0.5)), a_full if tw > -0.35 else a_dim)

    return up


# ----------------------------------------------------------------------------------------------
# animator
# ----------------------------------------------------------------------------------------------
class SplashAnimator:
    """Manages the animated Twixy splash screen on `app._splash_canvas`."""

    def __init__(self, app):
        self.app = app
        self.active = False
        self._tick_job = None
        self._resize_job = None
        self._watchdog_job = None
        self._start_mono = time.monotonic()
        self._build_t0 = self._start_mono
        self._last_tick_mono = None
        self._next_deadline = 0.0
        self._gen = 0
        self._w = 0
        self._h = 0
        self._timer_boosted = False
        self._err = 0
        self._rnd = random.Random(1234)
        self._fps_t0 = self._start_mono
        self._fps_n = 0
        self._fps = 0.0

        # lifecycle (persists across resizes)
        self._disp = 0.0
        self._dismiss_requested = False
        self._dismiss_cb = None
        self._finale_t0 = None
        self._finish_pending = False

        self._reset_scene_state()

    def _reset_scene_state(self):
        self._pil = {}
        self._ph = {}
        self._soft = []
        self._logo_pm = []
        self._logo_gate = []
        self._logo_all = False
        self._logo_missing = False
        self._logo_pad = 0
        self._logo_pivot_y = 0.0
        self._logo_photo = None
        self._logo_blank = True
        self._zero_pm = None
        self._prev_yaw = 0.0

        self._bgbox = None
        self._bg_ctx = None
        self._bg_seq_shown = -1
        self._bg_photo = None
        self._bg0_pil = None
        self._blitter = None
        self._bar_track_pil = None
        self._bar_track_pad = 10
        self._bar_fill_pil = None
        self._pct_font = None
        self._pct_cache = {}
        self._pct_y = 0
        self._raw_pct_cached = 0.0
        self._direct_fps_n = 0
        self._direct_frames_blitted = 0

        self._bg_id = None
        self._streak_id = None
        self._ring_back_id = None
        self._ring_front_id = None
        self._floor_id = None
        self._shock_id = None
        self._orb_ids = []
        self._orb_front = []
        self._orbs_ready = False
        self._logo_id = None
        self._sparks = []
        self._spark_live = False
        self._bar_track_id = None
        self._bar_fill_id = None
        self._head_id = None
        self._pct_id = None
        self._bar_track_photo = None
        self._bar_photo = None
        self._bar_blank = None
        self._bar_base = None
        self._bar_shim = None
        self._bar_coords = None
        self._last_bar_sig = None
        self._last_pct_txt = None
        self._last_prog_t = 0.0

        self._pos = {}
        self._shown = {}

        self._choreo_t0 = None
        self._stall = 0.0
        self._orb_ang = 0.0
        self._ring_lift = 0.0
        self._last_phase_key = None
        self._flash_t0 = -10.0
        self._flash_amp = 0.0
        self._shock_t0 = None
        self._finale_done_fx = False

        self._cx = self._cy = 0.0
        self._ring_cy0 = 0.0
        self._floor_y = 0.0
        self._ring_wh = (0, 0)
        self._ring_geoms = None

    # ---- utils ----------------------------------------------------------------------------------
    def _safe(self, fn, *args):
        try:
            return fn(*args)
        except Exception:
            self._err += 1
            if self._err <= 3:
                traceback.print_exc()
            return None

    def _boost_timer(self, on):
        if on and not self._timer_boosted:
            _win_timer_boost(True)
            self._timer_boosted = True
        elif not on and self._timer_boosted:
            _win_timer_boost(False)
            self._timer_boosted = False

    def _mv(self, sc, item, x, y):
        if item is None:
            return
        xi, yi = int(round(x)), int(round(y))
        if self._pos.get(item) != (xi, yi):
            self._pos[item] = (xi, yi)
            sc.coords(item, xi, yi)

    def _show(self, sc, item, photo):
        if item is None or photo is None:
            return
        if self._shown.get(item) is not photo:
            self._shown[item] = photo
            sc.itemconfigure(item, image=photo)

    def _hide(self, sc, item):
        if item is None:
            return
        if self._shown.get(item) is not None:
            self._shown[item] = None
            sc.itemconfigure(item, image="")

    @staticmethod
    def _nearest(lst, i):
        if not lst:
            return None
        i = max(0, min(len(lst) - 1, i))
        if lst[i] is not None:
            return lst[i]
        for d in range(1, len(lst)):
            for c in (i - d, i + d):
                if 0 <= c < len(lst) and lst[c] is not None:
                    return lst[c]
        return None

    # ---- workers --------------------------------------------------------------------------------
    def _sprite_worker(self, gen, pil, sizes):
        ring_w, ring_h, fl_w, fl_h, sk_w, sk_h = sizes
        jobs = [
            ("head", lambda: _build_bar_head_sprites_pil()),
            ("floor", lambda: _build_floor_sprites_pil(fl_w, fl_h)),
            ("streak", lambda: _build_streak_sprites_pil(sk_w, sk_h)),
            ("shock", lambda: _build_shockwave_sprites_pil(int(fl_w * 2.5), int(fl_h * 2.5))),
        ]
        for key, fn in jobs:
            if gen != self._gen:
                return
            try:
                res = fn()
                if key == "ring":
                    pil["ring_geoms"] = res[1]
                    res = res[0]
                pil[key] = res
            except Exception:
                traceback.print_exc()
            time.sleep(0.010)

    def _soft_worker(self, gen, soft, lw, lh, base=None, fog_tpls=None, flares=None):
        try:
            if base is None:
                base = _build_base_backdrop(lw, lh)
            if fog_tpls is None:
                fog_tpls = _build_fog_templates()
            if flares is None:
                fl = _build_optical_flare_sprite(110, 46)
                flares = [fl.rotate(-22, resample=Image.Resampling.BICUBIC, expand=True),
                          fl.rotate(18, resample=Image.Resampling.BICUBIC, expand=True)]
        except Exception:
            traceback.print_exc()
            return
        start_i = 1 if soft and soft[0] is not None else 0
        for i in range(start_i, _LOOP_FRAMES):
            if gen != self._gen:
                return
            try:
                soft[i] = _render_soft_frame(lw, lh, base, fog_tpls, flares, i / float(_LOOP_FRAMES))
            except Exception:
                pass
            time.sleep(0.004)

    def _logo_worker(self, gen, jobs, render, pm):
        n = _ANGLE_COUNT
        while gen == self._gen:
            try:
                idx = jobs.get_nowait()
            except queue.Empty:
                return
            try:
                im = render(idx)
                pm[idx] = im
                k = (n // 2 - idx) % n
                if k != idx and n // 4 < k < 3 * n // 4:
                    pm[k] = _derive_back_frame(im)
            except Exception:
                traceback.print_exc()
            time.sleep(0.001)

    def _compositor_worker(self, gen, ctx, box, idx, n_comp):
        next_t = time.monotonic() + idx * _BG_FRAME_SEC
        while gen == self._gen:
            period = n_comp * _BG_FRAME_SEC * (1.7 if ctx.slow else 1.0)
            now = time.monotonic()
            if now < next_t:
                time.sleep(min(0.02, next_t - now))
                continue
            try:
                frame = _compose_bg_frame(ctx, now)
            except Exception:
                traceback.print_exc()
                time.sleep(0.25)
                continue
            with box.lock:
                if now >= box.t:
                    box.t = now
                    box.frame = frame
                    box.seq += 1
            next_t += period
            t2 = time.monotonic()
            if next_t < t2:
                next_t = t2
            time.sleep(0.001)

    # ---- mount ----------------------------------------------------------------------------------
    def mount_or_resize(self):
        sc = getattr(self.app, "_splash_canvas", None)
        if sc is None or getattr(self.app, "_splash_dismissed", False):
            return
        try:
            if not sc.winfo_exists():
                return
            w = int(sc.winfo_width() or 0)
            h = int(sc.winfo_height() or 0)
        except Exception:
            return
        if w <= 40 or h <= 40:
            return
        if self.active and self._logo_id is not None:
            if (w, h) == (self._w, self._h):
                self.update_progress_only()
                return
            # resized while running: debounce, then rebuild (keeps the window responsive while dragging)
            if self._resize_job is not None:
                try:
                    self.app.after_cancel(self._resize_job)
                except Exception:
                    pass
            try:
                self._resize_job = self.app.after(150, self._apply_resize)
            except Exception:
                self._resize_job = None
            return
        self._build_scene(w, h)

    def _apply_resize(self):
        self._resize_job = None
        sc = getattr(self.app, "_splash_canvas", None)
        if not self.active or sc is None or getattr(self.app, "_splash_dismissed", False):
            return
        try:
            w = int(sc.winfo_width() or 0)
            h = int(sc.winfo_height() or 0)
        except Exception:
            return
        if w > 40 and h > 40 and (w, h) != (self._w, self._h):
            self._build_scene(w, h)

    def _build_scene(self, w, h):
        """Cheap, synchronous part: canvas items + bar.  Everything heavy is handed to worker threads."""
        sc = self.app._splash_canvas
        first_mount = not self.active
        self._gen += 1
        gen = self._gen
        now = time.monotonic()
        self._w, self._h = w, h
        self.active = True
        if first_mount:
            self._start_mono = now
            self._disp = 0.0
            self._fps_t0, self._fps_n = now, 0
            self._boost_timer(True)
        self._build_t0 = now
        self._last_tick_mono = None
        self._next_deadline = 0.0
        self._reset_scene_state()

        sc.configure(bg=_BG_HEX, highlightthickness=0, bd=0)
        sc.delete("all")

        cx, cy = w * 0.50, h * 0.425
        logo_h = max(145, min(255, int(round(h * 0.36))))
        self._cx, self._cy = cx, cy

        # --- layer 1: background + lines + fog rendered synchronously for frame 0 (instant visual, zero delay!)
        lw = max(448, min(540, w // 3))
        lh = max(252, int(round(lw * h / float(max(1, w)))))
        soft = self._soft = [None] * _LOOP_FRAMES
        base_bg = _build_base_backdrop(lw, lh)
        fog_tpls = _build_fog_templates()
        _fl = _build_optical_flare_sprite(110, 46)
        flares = [_fl.rotate(-22, resample=Image.Resampling.BICUBIC, expand=True),
                  _fl.rotate(18, resample=Image.Resampling.BICUBIC, expand=True)]
        try:
            soft[0] = _render_soft_frame(lw, lh, base_bg, fog_tpls, flares, 0.0)
        except Exception:
            soft[0] = base_bg

        ctx = self._bg_ctx = _BgCtx()
        ctx.w, ctx.h, ctx.soft, ctx.t0 = w, h, soft, self._start_mono
        ctx.base = base_bg
        ctx.halo_base = _build_halo_base(int(logo_h * 4.6), int(logo_h * 3.2))
        ctx.cx, ctx.cy, ctx.e, ctx.lift = cx, cy, 0.35, 0.0
        ctx.slow = False
        ctx.part = []
        _part_pil0 = _build_particle_sprites_pil()
        for spr in _part_pil0:
            a = spr.getchannel("A")
            ctx.part.append((spr.convert("RGB"), a, a.point(lambda p: int(p * 0.55))))
        ctx.part = [ctx.part[p[4] % len(ctx.part)] for p in _PARTICLES]

        try:
            bg0_pil = _compose_bg_frame(ctx, now)
        except Exception:
            bg0_pil = Image.new("RGB", (w, h), _BG_RGB)
        self._bg0_pil = bg0_pil

        ring_w, ring_h = int(logo_h * 2.35), int(logo_h * 1.15)
        ring_cy = cy + logo_h * 0.05
        self._ring_wh = (ring_w, ring_h)
        self._ring_cy0 = ring_cy

        fl_w = max(250, int(round(logo_h * 1.80)))
        fl_h = max(40, int(round(logo_h * 0.27)))
        floor_y = cy + logo_h * 0.62
        self._floor_y = floor_y

        # Render initial floor shadow + orbital rings synchronously (~22ms) so frame 0 is 100% complete!
        _fl0_pil = _build_floor_sprites_pil(fl_w, fl_h, n_levels=1)[0]
        _ring_pil, _ring_geoms = _build_ring_sprites_pil(ring_w, ring_h)
        self._ring_geoms = _ring_geoms
        self._pil["ring"] = _ring_pil
        self._pil["floor"] = [_fl0_pil]
        self._pil["particles"] = _part_pil0

        # logo: render angle 0 synchronously (~10ms) so the 3D logo is ALREADY on screen at millisecond 0!
        front = _load_logo_rgba_pil(target_h=logo_h)
        pm = self._logo_pm = [None] * _ANGLE_COUNT
        back = sf = sb = None
        if front is None:
            self._logo_missing = True
            self._logo_all = True
            pad = int(logo_h * 1.7)
            self._logo_pad = pad
            self._logo_pivot_y = pad / 2.0
            logo0_rgba = Image.new("RGBA", (pad, pad), (0, 0, 0, 0))
            self._logo_blank = True
        else:
            pad = int(max(front.width, front.height) * 1.44)
            self._logo_pad = pad
            self._logo_pivot_y = pad / 2.0 + front.height * 0.42
            back = ImageOps.mirror(front)
            sf, sb = _build_crystal_side_palettes(front)
            try:
                logo0_rgba = _render_logo_3d_angle_pil(front, back, sf, sb, 0.0, (pad, pad))
                pm[0] = logo0_rgba.convert("RGBa")
                pm[_ANGLE_COUNT // 2] = _derive_back_frame(pm[0])
                self._logo_blank = False
            except Exception:
                logo0_rgba = Image.new("RGBA", (pad, pad), (0, 0, 0, 0))
                self._logo_blank = True
        self._zero_pm = Image.new("RGBa", (pad, pad), (0, 0, 0, 0))

        self._sparks = []
        for _ in range(_SPARK_N):
            self._sparks.append([None, False, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, -1])

        # --- loading bar assets (pure PIL for fast direct compositing!) --------------------------------
        bar_w = max(280, min(600, int(round(w * 0.47))))
        bar_h = max(15, min(20, int(round(h * 0.028))))
        bx0 = int(round(cx - bar_w * 0.5))
        by0 = int(round(h * 0.725))
        bx1, by1 = bx0 + bar_w, by0 + bar_h
        self._bar_coords = (bx0, by0, bx1, by1, bar_w, bar_h)
        self.app._splash_bar_coords = (bx0, by0, bx1, by1)
        track_pil, t_pad = _build_bar_track_pil(bar_w, bar_h)
        self._bar_track_pil = track_pil
        self._bar_track_pad = t_pad
        inner_w, inner_h = max(1, bar_w - 4), max(8, bar_h - 4)
        self._bar_base, self._bar_shim = _build_bar_assets(inner_w, inner_h)
        self._pct_y = by1 + max(24, int(round(h * 0.036)))
        pct_px = max(16, min(22, int(round(h * 0.026))))
        self._pct_font = _load_pct_font(pct_px)
        self._pct_cache = {}
        self._raw_pct_cached = self._raw_pct()

        # Compose complete Frame 0 into a SINGLE RGB PhotoImage on Tk Canvas (0 RGBA Tk overlay layers!)
        frame0 = bg0_pil.copy()
        _paste_center_rgba(frame0, _ring_pil[1][0], cx, ring_cy)
        _paste_center_rgba(frame0, _fl0_pil, cx, floor_y)
        if not self._logo_blank:
            _paste_center_rgba(frame0, logo0_rgba, cx, cy)
        _paste_center_rgba(frame0, _ring_pil[1][1], cx, ring_cy)
        frame0.paste(track_pil, (bx0 - t_pad, by0 - t_pad), track_pil)
        pct0 = _render_pct_sprite_pil("0%", self._pct_font)
        self._pct_cache["0%"] = pct0
        _paste_center_rgba(frame0, pct0, cx, self._pct_y)

        self._bg_photo = ImageTk.PhotoImage(frame0)
        self._bg_id = sc.create_image(0, 0, anchor="nw", image=self._bg_photo)
        self._logo_id = self._bg_id  # sentinel so mount_or_resize knows scene is mounted

        # Set up Win32 direct GDI blitter (45-60 FPS independent of Tkinter / CTk UI construction!)
        blitter = None
        if os.name == "nt":
            try:
                hwnd = int(sc.winfo_id())
                if hwnd:
                    blitter = _Win32DirectBlitter(hwnd, w, h)
                    blitter.last_raw = frame0.tobytes("raw", "BGRX")
                    try:
                        sc.bind("<Expose>", lambda _e, b=blitter: b.repaint_last(), add="+")
                    except Exception:
                        pass
            except Exception:
                blitter = None
        self._blitter = blitter

        # --- worker threads ---------------------------------------------------------------------------
        pil = self._pil
        sk_w, sk_h = int(logo_h * 3.6), max(14, int(logo_h * 0.20))
        threading.Thread(target=self._sprite_worker, daemon=True, name="twixy_splash_sprites",
                         args=(gen, pil, (ring_w, ring_h, fl_w, fl_h, sk_w, sk_h))).start()

        threading.Thread(target=self._soft_worker, daemon=True, name="twixy_splash_soft",
                         args=(gen, soft, lw, lh, base_bg, fog_tpls, flares)).start()

        if front is not None:
            def render(idx, front=front, back=back, sf=sf, sb=sb, pad=pad):
                theta = 2.0 * math.pi * idx / float(_ANGLE_COUNT)
                return _render_logo_3d_angle_pil(front, back, sf, sb, theta, (pad, pad)).convert("RGBa")

            order, gate = _logo_bake_plan(_ANGLE_COUNT)
            self._logo_gate = gate
            jobs = queue.Queue()
            for idx in order:
                if idx != 0:
                    jobs.put(idx)
            n_workers = 2
            for k in range(n_workers):
                threading.Thread(target=self._logo_worker, daemon=True, name="twixy_splash_logo_%d" % k,
                                 args=(gen, jobs, render, pm)).start()

        # background compositor
        box = self._bgbox = _BgBox()
        n_comp = 1
        for k in range(n_comp):
            threading.Thread(target=self._compositor_worker, daemon=True, name="twixy_splash_bg_%d" % k,
                             args=(gen, ctx, box, k, n_comp)).start()

        # Dedicated Win32 60 FPS direct render loop (never blocks on CTk widget creation!)
        if blitter is not None:
            threading.Thread(
                target=self._direct_render_worker, daemon=True, name="twixy_splash_direct_blit",
                args=(gen, blitter, w, h),
            ).start()

        self._schedule_tick(first=True)

    # ---- asset pump (UI thread, time budgeted) -----------------------------------------------------
    def _pump_assets(self, budget=0.005):
        t_end = time.perf_counter() + budget
        for key in ("particles", "head", "ring", "floor", "streak", "shock"):
            src = self._pil.get(key)
            if src is None:
                continue
            dst = self._ph.get(key)
            if dst is None:
                dst = self._ph[key] = [None] * len(src)
            for i, im in enumerate(src):
                if dst[i] is None:
                    if key == "ring":
                        dst[i] = [ImageTk.PhotoImage(im[0]), ImageTk.PhotoImage(im[1])]
                    else:
                        dst[i] = ImageTk.PhotoImage(im)
                    if time.perf_counter() > t_end:
                        return
        if self._ring_geoms is None and self._pil.get("ring_geoms") is not None:
            self._ring_geoms = self._pil["ring_geoms"]

    # ---- progress -----------------------------------------------------------------------------------
    def _raw_pct(self):
        raw = float(getattr(self.app, "_splash_progress", 0.0) or 0.0)
        pct = (raw * 100.0) if raw <= 1.05 else raw
        return max(0.0, min(100.0, pct))

    def _advance_progress(self, now, dt):
        """Displayed progress = min(real progress, time curve) so the bar never completes before ~4.65 s."""
        elapsed = now - self._start_mono
        real = 100.0 if self._dismiss_requested else self._raw_pct_cached
        u = min(1.0, elapsed / _BAR_FILL_SEC)
        cap = 100.0 * (0.65 * u + 0.35 * _smootherstep(u))
        target = min(real, cap)
        dt_p = min(1.0, max(0.0, now - self._last_prog_t)) if self._last_prog_t else dt
        self._last_prog_t = now
        k = 1.0 - math.exp(-dt_p * (16.0 if self._dismiss_requested else 9.0))
        self._disp = max(self._disp, self._disp + (target - self._disp) * k)
        if target >= 99.99 and self._disp > 98.5:
            self._disp = 100.0

    def update_progress_only(self):
        if not self.active:
            return
        try:
            self._raw_pct_cached = self._raw_pct()
        except Exception:
            pass

    def _compose_full_frame_pil(self, now, dt, w, h):
        """Composes one complete full-res RGB frame (background + rings + floor + shockwave + streak +
        thick 3D logo + orbs + sparks + pill loading bar + percentage) entirely in pure C Pillow."""
        elapsed = now - self._start_mono
        self._advance_progress(now, dt)
        self._lifecycle(now, elapsed)
        st = self._scene(now, dt, elapsed)

        # Phase events (take-off / landing)
        if st["phase"] >= 0:
            pk = (st["cyc"], st["phase"])
            if pk != self._last_phase_key:
                self._last_phase_key = pk
                if st["phase"] == 1:
                    self._on_takeoff(now)
                elif st["phase"] == 2:
                    self._on_land(now)

        e = max(st["e"], self._flash_now(now))
        ctx = self._bg_ctx
        if ctx is not None:
            ctx.e = e
            ctx.lift = st["lift"]

        d_yaw = ((st["yaw"] - self._prev_yaw + 180.0) % 360.0) - 180.0
        self._prev_yaw = st["yaw"]

        box = self._bgbox
        bg = (box.frame if (box is not None and box.frame is not None and box.frame.size == (w, h))
              else self._bg0_pil)
        if bg is None or bg.size != (w, h):
            return None
        frame = bg.copy()

        cx, base_cy = self._cx, self._cy
        lift = st["lift"]
        pil = self._pil

        # 1) Anamorphic streak behind logo
        streaks = pil.get("streak")
        if streaks:
            lvl = int(round(max(0.0, (e - 0.40) / 0.60) * len(streaks)))
            if lvl > 0:
                _paste_center_rgba(frame, streaks[min(len(streaks), lvl) - 1], cx, base_cy - lift * 0.85)

        # 2) Back arcs of orbital rings (BEHIND logo)
        k = 1.0 - math.exp(-dt * 9.0)
        self._ring_lift += (lift - self._ring_lift) * k
        ring_cy = self._ring_cy0 - self._ring_lift
        rings = pil.get("ring")
        rv = 0 if e < 0.18 else (1 if e < 0.55 else 2)
        if rings:
            pair = rings[min(len(rings) - 1, rv)]
            _paste_center_rgba(frame, pair[0], cx, ring_cy)

        # 3) Height-reactive floor contact shadow + landing shockwave
        floors = pil.get("floor")
        if floors:
            fi = max(0, min(len(floors) - 1, int(round(st["height"] * (len(floors) - 1)))))
            _paste_center_rgba(frame, floors[fi], cx, self._floor_y)
        shocks = pil.get("shock")
        if shocks and self._shock_t0 is not None and (now - self._shock_t0) < 0.85:
            si = min(len(shocks) - 1, int((now - self._shock_t0) / 0.85 * len(shocks)))
            _paste_center_rgba(frame, shocks[si], cx, self._floor_y)

        # 4) Back orbital spheres (behind logo)
        parts = pil.get("particles")
        orb_spr = parts[4] if (parts and len(parts) > 4) else None
        orb_front_pts = []
        if orb_spr is not None and self._ring_geoms is not None:
            self._orb_ang += dt * (0.9 + 4.6 * e)
            specs = [(0, 0.0, +1.0), (0, math.pi, +1.0), (1, math.pi * 0.5, -0.8), (1, math.pi * 1.5, -0.8)]
            for ri, a0, dirn in specs:
                A, B, phi = self._ring_geoms[ri]
                a = a0 + dirn * self._orb_ang
                x0, y0 = A * math.cos(a), B * math.sin(a)
                ox = cx + x0 * math.cos(phi) + y0 * math.sin(phi)
                oy = ring_cy - x0 * math.sin(phi) + y0 * math.cos(phi)
                if math.sin(a) > 0.0:
                    orb_front_pts.append((ox, oy))
                else:
                    _paste_center_rgba(frame, orb_spr, ox, oy)

        # 5) Thick crystal 3D logo
        if not self._logo_missing:
            logo_im = self._render_logo_frame(st["yaw"], d_yaw, st["roll"], st["sx"], st["sy"], st["fade"])
            if logo_im is not None:
                _paste_center_rgba(frame, logo_im, cx, base_cy - lift)

        # 6) Front arcs of orbital rings (IN FRONT of logo -> rings wrap around it!)
        if rings:
            pair = rings[min(len(rings) - 1, rv)]
            _paste_center_rgba(frame, pair[1], cx, ring_cy)

        # 7) Front orbital spheres + spark bursts
        for ox, oy in orb_front_pts:
            _paste_center_rgba(frame, orb_spr, ox, oy)

        if self._spark_live and parts:
            g = 520.0 * st["ls"]
            live = 0
            for s in self._sparks:
                if not s[1]:
                    continue
                age = now - s[2]
                if age >= s[7]:
                    s[1] = False
                    continue
                live += 1
                idx = 3 - min(3, int(age / s[7] * 4.0))
                _paste_center_rgba(frame, parts[idx], s[3] + s[5] * age, s[4] + s[6] * age + 0.5 * g * age * age)
            self._spark_live = live > 0

        # 8) Loading bar track + gradient fill + shimmer + comet head + crisp percentage
        if self._bar_coords is not None and self._bar_track_pil is not None:
            bx0, by0, _bx1, _by1, bar_w, bar_h = self._bar_coords
            t_pad = self._bar_track_pad
            frame.paste(self._bar_track_pil, (bx0 - t_pad, by0 - t_pad), self._bar_track_pil)
            inner_w, inner_h = max(1, bar_w - 4), max(8, bar_h - 4)
            disp = self._disp
            fill_w = int(round(inner_w * (disp / 100.0)))
            shim_phase = (elapsed * 0.55) % 1.0
            sig = (fill_w, int(shim_phase * 36.0))
            if sig != self._last_bar_sig:
                self._last_bar_sig = sig
                if fill_w >= 4:
                    s_aa = 2
                    mask = Image.new("L", (fill_w * s_aa, inner_h * s_aa), 0)
                    ImageDraw.Draw(mask).rounded_rectangle(
                        (0, 0, fill_w * s_aa - 1, inner_h * s_aa - 1), radius=(inner_h * s_aa) // 2, fill=255
                    )
                    mask = mask.resize((fill_w, inner_h), Image.Resampling.LANCZOS)
                    body = self._bar_base.crop((0, 0, fill_w, inner_h))
                    shim = self._bar_shim
                    layer = Image.new("RGB", (fill_w, inner_h), (0, 0, 0))
                    layer.paste(shim, (int(shim_phase * (inner_w + shim.width)) - shim.width, 0))
                    body = ImageChops.add(body, layer).convert("RGBA")
                    body.putalpha(mask)
                    self._bar_fill_pil = body
                else:
                    self._bar_fill_pil = None
            if self._bar_fill_pil is not None:
                frame.paste(self._bar_fill_pil, (bx0 + 2, by0 + 2), self._bar_fill_pil)
            heads = pil.get("head")
            if heads:
                if fill_w >= 4 and disp < 99.95:
                    lvl = 1 if elapsed % 0.9 < 0.45 else 0
                    _paste_center_rgba(frame, heads[min(len(heads) - 1, lvl)], bx0 + 2 + fill_w, by0 + bar_h * 0.5)
                elif self._finale_t0 is not None:
                    _paste_center_rgba(frame, heads[min(len(heads) - 1, 2)], bx0 + 2 + fill_w, by0 + bar_h * 0.5)

            txt = "%d%%" % (100 if disp >= 99.95 else int(disp))
            pct_im = self._pct_cache.get(txt)
            if pct_im is None and self._pct_font is not None:
                pct_im = _render_pct_sprite_pil(txt, self._pct_font)
                self._pct_cache[txt] = pct_im
            if pct_im is not None:
                _paste_center_rgba(frame, pct_im, cx, self._pct_y)

        return frame

    def _direct_render_worker(self, gen, blitter, w, h):
        """Dedicated Win32 50-60 FPS animation & blit loop — completely independent of Tkinter's main thread!"""
        last_t = time.monotonic()
        next_t = last_t + _FRAME_SEC
        while self.active and gen == self._gen and not blitter.closed:
            if getattr(self.app, "_splash_dismissed", False):
                break
            now = time.monotonic()
            if now < next_t:
                time.sleep(min(0.008, next_t - now))
                continue
            dt = max(0.001, min(0.08, now - last_t))
            last_t = now
            try:
                frame = self._compose_full_frame_pil(now, dt, w, h)
                if frame is not None and gen == self._gen and self.active:
                    if blitter.blit_rgb(frame):
                        self._direct_frames_blitted += 1
                        self._count_fps(now)
            except Exception:
                self._err += 1
                if self._err <= 3:
                    traceback.print_exc()
            next_t += _FRAME_SEC
            t2 = time.monotonic()
            if next_t < t2:
                next_t = t2 + 0.002

    def _draw_bar(self, now):
        sc = getattr(self.app, "_splash_canvas", None)
        if sc is None or self._bar_fill_id is None or self._bar_coords is None:
            return
        try:
            if not sc.winfo_exists():
                return
        except Exception:
            return
        bx0, by0, _bx1, _by1, bar_w, bar_h = self._bar_coords
        inner_w, inner_h = max(1, bar_w - 4), max(8, bar_h - 4)
        disp = self._disp
        fill_w = int(round(inner_w * (disp / 100.0)))
        elapsed = now - self._start_mono
        shim_phase = (elapsed * 0.55) % 1.0
        sig = (fill_w, int(shim_phase * 40.0))
        if sig != self._last_bar_sig:
            self._last_bar_sig = sig
            if fill_w >= 4:
                s = 3
                mask = Image.new("L", (fill_w * s, inner_h * s), 0)
                ImageDraw.Draw(mask).rounded_rectangle((0, 0, fill_w * s - 1, inner_h * s - 1), radius=(inner_h * s) // 2, fill=255)
                mask = mask.resize((fill_w, inner_h), Image.Resampling.LANCZOS)
                body = self._bar_base.crop((0, 0, fill_w, inner_h))
                shim = self._bar_shim
                layer = Image.new("RGB", (fill_w, inner_h), (0, 0, 0))
                layer.paste(shim, (int(shim_phase * (inner_w + shim.width)) - shim.width, 0))
                body = ImageChops.add(body, layer).convert("RGBA")
                body.putalpha(mask)
                frame = Image.new("RGBA", (inner_w, inner_h), (0, 0, 0, 0))
                frame.paste(body, (0, 0))
                self._bar_photo.paste(frame)
                self._bar_blank_shown = False
            elif not getattr(self, "_bar_blank_shown", False):
                self._bar_photo.paste(self._bar_blank)
                self._bar_blank_shown = True

        # glowing comet head riding the tip of the bar
        heads = self._ph.get("head")
        if heads:
            if fill_w >= 4 and disp < 99.95:
                lvl = 1 if elapsed % 0.9 < 0.45 else 0
                self._show(sc, self._head_id, self._nearest(heads, lvl))
                self._mv(sc, self._head_id, bx0 + 2 + fill_w, by0 + bar_h * 0.5)
            elif self._finale_t0 is not None:
                self._show(sc, self._head_id, self._nearest(heads, 2))
                self._mv(sc, self._head_id, bx0 + 2 + fill_w, by0 + bar_h * 0.5)
            else:
                self._hide(sc, self._head_id)

        txt = "%d%%" % (100 if disp >= 99.95 else int(disp))
        if txt != self._last_pct_txt:
            self._last_pct_txt = txt
            sc.itemconfigure(self._pct_id, text=txt)

    # ---- logo frame -----------------------------------------------------------------------------------
    def _logo_at(self, angle_deg):
        """Premultiplied cross-fade between the two neighbouring baked angles."""
        pm = self._logo_pm
        n = _ANGLE_COUNT
        pos = (angle_deg % 360.0) / (360.0 / n)
        i0 = int(pos) % n
        f = pos - int(pos)
        i1 = (i0 + 1) % n
        a, b = pm[i0], pm[i1]
        if a is None and b is None:
            a = _pick(pm, i0)
            b = None
        elif a is None:
            a, b = b, None
        if a is None:
            return None
        if b is None or f < 0.03:
            return a
        if f > 0.97:
            return b
        return Image.blend(a, b, f)

    def _render_logo_frame(self, yaw, d_yaw, roll, sx, sy, fade):
        im = self._logo_at(yaw)
        if im is None:
            return None
        # light motion-blur trail while spinning fast (also hides the angle quantisation)
        ad = abs(d_yaw)
        if ad > 3.0:
            wgt = min(0.42, (ad - 3.0) / 24.0)
            trail = self._logo_at(yaw - d_yaw * 0.9)
            if trail is not None and wgt > 0.03:
                im = Image.blend(im, trail, wgt)
        if fade < 0.995:
            im = Image.blend(self._zero_pm, im, max(0.0, fade))
        if abs(roll) > 0.05 or abs(sx - 1.0) > 0.004 or abs(sy - 1.0) > 0.004:
            th = math.radians(roll)
            c, s = math.cos(th), math.sin(th)
            px_, py_ = self._logo_pad / 2.0, self._logo_pivot_y
            aa, bb = c / sx, s / sx
            dd, ee = -s / sy, c / sy
            coeffs = (aa, bb, px_ - (aa * px_ + bb * py_), dd, ee, py_ - (dd * px_ + ee * py_))
            im = im.transform(im.size, Image.Transform.AFFINE, coeffs, Image.Resampling.BILINEAR)
        return im.convert("RGBA")

    # ---- scene / events ------------------------------------------------------------------------------
    def _flash_now(self, now):
        return self._flash_amp * math.exp(-5.5 * max(0.0, now - self._flash_t0))

    def _trigger_flash(self, now, amp):
        cur = self._flash_now(now)
        if amp >= cur:
            self._flash_amp, self._flash_t0 = amp, now

    def _emit_sparks(self, now, x, y, n, speed, mode):
        if not self._pil.get("particles"):
            return
        rnd = self._rnd
        for s in self._sparks:
            if n <= 0:
                break
            if s[1]:
                continue
            if mode == "ground":
                ang = rnd.uniform(-math.pi * 0.96, -math.pi * 0.04)
                kx, ky = 1.25, 0.70
            else:
                ang = rnd.uniform(0.0, 2.0 * math.pi)
                kx, ky = 1.0, 0.85
            sp = speed * rnd.uniform(0.35, 1.0)
            s[1] = True
            s[2] = now
            s[3] = x + math.cos(ang) * 6.0
            s[4] = y + math.sin(ang) * 4.0
            s[5] = math.cos(ang) * sp * kx
            s[6] = math.sin(ang) * sp * ky
            s[7] = rnd.uniform(0.55, 1.15)
            s[8] = -1
            n -= 1
        self._spark_live = True

    def _on_ignite(self, now):
        self._trigger_flash(now, 1.0)
        self._shock_t0 = now
        self._emit_sparks(now, self._cx, self._cy, 22, 300.0, "ring")

    def _on_takeoff(self, now):
        self._trigger_flash(now, 0.45)
        self._emit_sparks(now, self._cx, self._floor_y, 12, 260.0, "ground")

    def _on_land(self, now):
        self._trigger_flash(now, 0.55)
        self._shock_t0 = now
        self._emit_sparks(now, self._cx, self._floor_y, 16, 340.0, "ground")

    def _on_finale(self, now):
        self._trigger_flash(now, 1.0)
        self._shock_t0 = now
        self._emit_sparks(now, self._cx, self._cy, 28, 430.0, "ring")

    def _lifecycle(self, now, elapsed):
        # logo ready -> start the show
        if self._choreo_t0 is None:
            ready = self._logo_missing
            if not ready:
                pm = self._logo_pm
                ready = all(pm[i] is not None for i in self._logo_gate)
            if ready or (now - self._build_t0) > _LOGO_WAIT_MAX_SEC:
                self._choreo_t0 = now
                self._on_ignite(now)
        if not self._logo_all:
            self._logo_all = all(p is not None for p in self._logo_pm)
            if self._logo_all and self._bg_ctx is not None:
                self._bg_ctx.slow = False
        elif self._bg_ctx is not None and self._bg_ctx.slow:
            self._bg_ctx.slow = False

        # completion: bar full + dismiss requested -> finale pulse, then hand over to the real dismiss
        if (self._dismiss_requested and self._finale_t0 is None and self._disp >= 99.95
                and elapsed >= _MIN_SPLASH_SEC - _FINALE_SEC):
            self._finale_t0 = now
            self._on_finale(now)
        if (self._finale_t0 is not None and now - self._finale_t0 >= _FINALE_SEC
                and elapsed >= _MIN_SPLASH_SEC):
            self._finish_pending = True

    def _scene(self, now, dt, elapsed):
        ls = max(0.75, min(1.35, self._h / 760.0))
        st = {"yaw": 0.0, "roll": 0.0, "sx": 1.0, "sy": 1.0, "lift": 0.0, "e": 0.0, "height": 0.12,
              "fade": 1.0, "phase": -2, "cyc": 0, "ls": ls}
        if self._choreo_t0 is None:
            # Logo is ALREADY visible from frame 0, gently floating while spin angles finish baking
            st["lift"] = 4.5 * ls * math.sin(elapsed * 2.8)
            st["height"] = max(0.0, min(1.0, (st["lift"] / max(1.0, ls) + 14.0) / 98.0))
            st["e"] = 0.28 + 0.14 * math.sin(elapsed * 2.0 * math.pi * 1.1)
            return st
        tc = now - self._choreo_t0
        # never let the first spin run on half-baked angles: hold the crouch until everything is ready
        if (_INTRO_SEC + 0.34 <= tc < _INTRO_SEC + 0.45 and not self._logo_all
                and self._stall < _STALL_MAX_SEC):
            self._choreo_t0 += dt
            self._stall += dt
            tc = now - self._choreo_t0
        if _INTRO_SEC > 0.0 and tc < _INTRO_SEC:
            u = tc / _INTRO_SEC
            scale = 0.60 + 0.40 * _ease_out_back(u)
            st.update(fade=1.0, sx=scale, sy=scale,
                      yaw=-20.0 * (1.0 - _smootherstep(u)), e=0.30 + 0.70 * (1.0 - u), phase=-1)
        else:
            tt = tc - _INTRO_SEC
            cyc = int(tt // _CYCLE_SEC)
            tcy = tt - cyc * _CYCLE_SEC
            ch = _eval_logo_choreography(tcy, ls)
            st.update(ch)
            st["fade"] = 1.0
            st["cyc"] = cyc
            st["phase"] = 0 if tcy < 0.40 else (1 if tcy < 1.85 else (2 if tcy < 2.45 else 3))
        if self._finale_t0 is not None:
            fa = now - self._finale_t0
            if fa < 0.6:
                pop = math.sin(math.pi * min(1.0, fa / 0.38))
                st["sx"] *= 1.0 + 0.12 * pop
                st["sy"] *= 1.0 + 0.12 * pop
                st["lift"] += 9.0 * ls * pop
                st["e"] = max(st["e"], pop)
        return st

    # ---- drawing (UI thread) ------------------------------------------------------------------------
    def _draw_background(self, sc, w, h):
        box = self._bgbox
        if box is None or self._bg_photo is None:
            return
        fr = box.frame
        seq = box.seq
        if fr is not None and seq != self._bg_seq_shown:
            self._bg_seq_shown = seq
            if fr.size == (w, h):
                self._bg_photo.paste(fr)

    def _draw_logo(self, sc, st, d_yaw):
        cx, base_cy = self._cx, self._cy
        fade = st["fade"]
        if fade > 0.01 and self._logo_photo is not None and not self._logo_missing:
            frame = self._render_logo_frame(st["yaw"], d_yaw, st["roll"], st["sx"], st["sy"], fade)
            if frame is not None:
                self._logo_photo.paste(frame)
                self._logo_blank = False
        elif not self._logo_blank and self._logo_photo is not None:
            self._logo_photo.paste(Image.new("RGBA", (self._logo_pad, self._logo_pad), (0, 0, 0, 0)))
            self._logo_blank = True
        self._mv(sc, self._logo_id, cx, base_cy - st["lift"])

    def _draw_rings_orbs(self, sc, now, dt, st, e):
        cx = self._cx
        k = 1.0 - math.exp(-dt * 9.0)
        self._ring_lift += (st["lift"] - self._ring_lift) * k
        ring_cy = self._ring_cy0 - self._ring_lift
        self._mv(sc, self._ring_back_id, cx, ring_cy)
        self._mv(sc, self._ring_front_id, cx, ring_cy)
        rings = self._ph.get("ring")
        if rings:
            rv = 0 if e < 0.18 else (1 if e < 0.55 else 2)
            pair = self._nearest(rings, rv)
            if pair is not None:
                self._show(sc, self._ring_back_id, pair[0])
                self._show(sc, self._ring_front_id, pair[1])

        parts = self._ph.get("particles")
        if parts and not self._orbs_ready:
            self._orbs_ready = True
            for oid in self._orb_ids:
                self._show(sc, oid, parts[4])
        if not self._orbs_ready or self._ring_geoms is None:
            return
        self._orb_ang += dt * (0.9 + 4.6 * e)
        specs = [(0, 0.0, +1.0), (0, math.pi, +1.0), (1, math.pi * 0.5, -0.8), (1, math.pi * 1.5, -0.8)]
        for oi, (ri, a0, dirn) in enumerate(specs):
            A, B, phi = self._ring_geoms[ri]
            a = a0 + dirn * self._orb_ang
            x0, y0 = A * math.cos(a), B * math.sin(a)
            ox = cx + x0 * math.cos(phi) + y0 * math.sin(phi)
            oy = ring_cy - x0 * math.sin(phi) + y0 * math.cos(phi)
            self._mv(sc, self._orb_ids[oi], ox, oy)
            front = math.sin(a) > 0.0
            if front != self._orb_front[oi]:
                self._orb_front[oi] = front
                if front:
                    sc.tag_raise(self._orb_ids[oi], self._logo_id)
                else:
                    sc.tag_lower(self._orb_ids[oi], self._logo_id)

    def _draw_floor_shock_streak(self, sc, now, st, e):
        floors = self._ph.get("floor")
        if floors:
            fi = int(round(st["height"] * (len(floors) - 1)))
            self._show(sc, self._floor_id, self._nearest(floors, fi))
        shocks = self._ph.get("shock")
        if shocks:
            if self._shock_t0 is not None and (now - self._shock_t0) < 0.85:
                si = min(len(shocks) - 1, int((now - self._shock_t0) / 0.85 * len(shocks)))
                self._show(sc, self._shock_id, self._nearest(shocks, si))
            else:
                self._hide(sc, self._shock_id)
        streaks = self._ph.get("streak")
        if streaks:
            lvl = int(round(max(0.0, (e - 0.40) / 0.60) * len(streaks)))
            if lvl <= 0:
                self._hide(sc, self._streak_id)
            else:
                self._show(sc, self._streak_id, self._nearest(streaks, min(len(streaks), lvl) - 1))
            self._mv(sc, self._streak_id, self._cx, self._cy - st["lift"] * 0.85)

    def _draw_sparks(self, sc, now, ls):
        if not self._spark_live:
            return
        sprites = self._ph.get("particles")
        if not sprites:
            return
        g = 520.0 * ls
        live = 0
        for s in self._sparks:
            if not s[1]:
                continue
            age = now - s[2]
            if age >= s[7]:
                s[1] = False
                sc.coords(s[0], -90, -90)
                continue
            live += 1
            sc.coords(s[0], int(s[3] + s[5] * age), int(s[4] + s[6] * age + 0.5 * g * age * age))
            idx = 3 - min(3, int(age / s[7] * 4.0))
            if idx != s[8]:
                s[8] = idx
                sc.itemconfigure(s[0], image=sprites[idx])
        self._spark_live = live > 0

    # ---- tick ----------------------------------------------------------------------------------------
    def _count_fps(self, now):
        self._fps_n += 1
        span = now - self._fps_t0
        if span >= 1.0:
            self._fps = self._fps_n / span
            self._fps_n = 0
            self._fps_t0 = now
            if os.environ.get("TWIXY_SPLASH_FPS"):
                bg = self._bgbox.seq if self._bgbox is not None else 0
                print("[splash] %.0f fps | bg frames composed: %d | elapsed %.1fs | progress %.0f%%" % (
                    self._fps, bg, now - self._start_mono, self._disp))

    def _render_tick(self):
        sc = getattr(self.app, "_splash_canvas", None)
        if not self.active or sc is None or getattr(self.app, "_splash_dismissed", False):
            self.stop()
            return
        try:
            if not sc.winfo_exists():
                self.stop()
                return
        except Exception:
            self.stop()
            return

        # Sync latest progress from main thread (atomic float read by the Win32 60 FPS render worker)
        try:
            self._raw_pct_cached = self._raw_pct()
        except Exception:
            pass

        # Fallback path only if Win32 direct blitter is unavailable (e.g. non-Windows)
        if self._blitter is None:
            w, h = self._w, self._h
            if w > 40 and h > 40 and self._bg_photo is not None:
                now = time.monotonic()
                dt = _FRAME_SEC if self._last_tick_mono is None else max(0.001, min(0.10, now - self._last_tick_mono))
                self._last_tick_mono = now
                frame = self._safe(self._compose_full_frame_pil, now, dt, w, h)
                if frame is not None:
                    self._bg_photo.paste(frame)
                    self._count_fps(now)

        if self._finish_pending:
            self._finish_dismiss()

    def _schedule_tick(self, first=False):
        if self._tick_job is not None:
            try:
                self.app.after_cancel(self._tick_job)
            except Exception:
                pass
            self._tick_job = None
        if not self.active or getattr(self.app, "_splash_dismissed", False):
            return
        if self._blitter is not None:
            # Win32 direct render thread handles 60 FPS blitting; UI thread only runs a tiny 50ms lifecycle check!
            delay = 65 if first else 50
        else:
            now = time.monotonic()
            if first or self._next_deadline <= 0.0:
                self._next_deadline = now + 0.065
                delay = 65
            else:
                self._next_deadline += _FRAME_SEC
                if self._next_deadline < now:
                    self._next_deadline = now + 0.012
                delay = max(10, int(round((self._next_deadline - now) * 1000.0)))

        def _step():
            self._tick_job = None
            if not self.active or getattr(self.app, "_splash_dismissed", False):
                return
            try:
                self._render_tick()
            except Exception:
                self._err += 1
                if self._err <= 3:
                    traceback.print_exc()
            self._schedule_tick()

        try:
            self._tick_job = self.app.after(delay, _step)
        except Exception:
            self._tick_job = None

    # ---- dismiss -------------------------------------------------------------------------------------
    def request_dismiss(self, cb):
        """Called when the app wants to close the splash.  Defers `cb` until the splash has been visible for
        >= _MIN_SPLASH_SEC and the finale pulse has played.  Returns True if the request was taken over."""
        if not self.active:
            return False
        if self._dismiss_requested:
            return True
        self._dismiss_requested = True
        self._dismiss_cb = cb
        try:
            now = time.monotonic()
            due = max(self._start_mono + _MIN_SPLASH_SEC + _WATCHDOG_EXTRA_SEC, now + _WATCHDOG_EXTRA_SEC)
            self._watchdog_job = self.app.after(int((due - now) * 1000.0) + 1, self._finish_dismiss)
        except Exception:
            self._watchdog_job = None
        return True

    def _finish_dismiss(self):
        cb = self._dismiss_cb
        self._dismiss_cb = None
        self._finish_pending = False
        if cb is None:
            return
        try:
            cb()
        except Exception:
            traceback.print_exc()

    def stop(self):
        self.active = False
        self._gen += 1                       # tells every worker thread to exit
        bl = getattr(self, "_blitter", None)
        if bl is not None:
            try:
                bl.close()                   # acquires blit lock -> guarantees zero GDI writes after stop()!
            except Exception:
                pass
            self._blitter = None
        for attr in ("_tick_job", "_resize_job", "_watchdog_job"):
            job = getattr(self, attr, None)
            if job is not None:
                try:
                    self.app.after_cancel(job)
                except Exception:
                    pass
                setattr(self, attr, None)
        self._dismiss_cb = None
        self._boost_timer(False)
        self._reset_scene_state()


def get_splash_animator(app):
    anim = getattr(app, "_twixy_splash_anim", None)
    if anim is None:
        anim = SplashAnimator(app)
        app._twixy_splash_anim = anim
    return anim


def _anim_render_splash_frame(self):
    if getattr(self, "_splash_suppress_render", False) or getattr(self, "_splash_dismissed", False):
        return
    get_splash_animator(self).mount_or_resize()


def _anim_draw_splash_progress_fill(self):
    if getattr(self, "_splash_dismissed", False):
        return
    anim = getattr(self, "_twixy_splash_anim", None)
    if anim is not None:
        anim.update_progress_only()


def _capture_window_client_rgb(app, w, h):
    """Captures the main window's client area (w x h) as an RGB PIL Image via Win32 PrintWindow."""
    import ctypes
    import ctypes.wintypes as wt

    u32 = ctypes.windll.user32
    g32 = ctypes.windll.gdi32
    raw_id = int(app.winfo_id())
    hwnd = int(u32.GetParent(raw_id) or raw_id)
    rect = wt.RECT()
    u32.GetClientRect(hwnd, ctypes.byref(rect))
    cw = max(1, rect.right - rect.left)
    ch = max(1, rect.bottom - rect.top)

    hdc_w = u32.GetDC(hwnd)
    hdc_m = g32.CreateCompatibleDC(hdc_w)
    hbmp = g32.CreateCompatibleBitmap(hdc_w, cw, ch)
    old = g32.SelectObject(hdc_m, hbmp)
    # PW_CLIENTONLY (1) | PW_RENDERFULLCONTENT (2) = 3 -> exact client area without titlebar!
    ok = u32.PrintWindow(hwnd, hdc_m, 3)
    if not ok:
        u32.PrintWindow(hwnd, hdc_m, 2)

    class _BMIH(ctypes.Structure):
        _fields_ = [
            ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
            ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
            ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
            ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
        ]

    bmi = _BMIH()
    bmi.biSize = ctypes.sizeof(_BMIH)
    bmi.biWidth = cw
    bmi.biHeight = -ch
    bmi.biPlanes = 1
    bmi.biBitCount = 32
    buf = ctypes.create_string_buffer(cw * ch * 4)
    g32.GetDIBits(hdc_m, hbmp, 0, ch, buf, ctypes.byref(bmi), 0)
    g32.SelectObject(hdc_m, old)
    g32.DeleteObject(hbmp)
    g32.DeleteDC(hdc_m)
    u32.ReleaseDC(hwnd, hdc_w)

    im = Image.frombuffer("RGB", (cw, ch), buf, "raw", "BGRX", 0, 1).copy()
    if (cw, ch) != (w, h):
        im = im.resize((w, h), Image.Resampling.BILINEAR)
    return im


def _fast_blur_rgb(im, radius=5.5):
    """Ultra-fast silky Gaussian blur (~3ms at 1920x1080) by blurring at 1/4 scale and bicubic upscaling."""
    w, h = im.size
    sw = max(64, w // 4)
    sh = max(36, h // 4)
    return im.resize((sw, sh), Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(radius=radius)).resize(
        (w, h), Image.Resampling.BILINEAR
    )


def _finalize_splash_dismiss(app):
    """Performs a fast, silky blur cross-fade transition from the final splash frame to the fully
    laid-out Home Dashboard — zero half-rendered streamer cards or menu flashes before reveal."""
    from .splash_cosmic import _redesigned_dismiss_splash_overlay
    from .theme import apply_win_titlebar_color

    anim = getattr(app, "_twixy_splash_anim", None)
    sc = getattr(app, "_splash_canvas", None)

    # 1) Grab exact splash geometry and final rendered RGB frame BEFORE stopping/destroying splash
    splash_rgb = None
    sx = sy = sw = sh = 0
    if sc is not None:
        try:
            if sc.winfo_exists():
                sx = int(sc.winfo_rootx())
                sy = int(sc.winfo_rooty())
                sw = int(sc.winfo_width() or 0)
                sh = int(sc.winfo_height() or 0)
        except Exception:
            sw = sh = 0

    if anim is not None:
        try:
            bl = getattr(anim, "_blitter", None)
            if bl is not None and bl.last_raw is not None and (bl.w, bl.h) == (sw, sh):
                splash_rgb = Image.frombuffer("RGB", (bl.w, bl.h), bl.last_raw, "raw", "BGRX", 0, 1).copy()
            elif getattr(anim, "_bg0_pil", None) is not None and anim._bg0_pil.size == (sw, sh):
                splash_rgb = anim._bg0_pil.copy()
        except Exception:
            splash_rgb = None
        try:
            anim.stop()
        except Exception:
            pass
        app._twixy_splash_anim = None

    # Helper to reveal header + workspace cleanly and settle Home Dashboard layout
    def _ensure_ui_packed_and_settled():
        try:
            hdr = getattr(app, "header", None)
            if hdr is not None and hdr.winfo_exists() and not hdr.winfo_manager():
                hdr.pack(side="top", fill="x")
        except Exception:
            pass
        try:
            ws = getattr(app, "workspace", None)
            if ws is not None and ws.winfo_exists() and not ws.winfo_manager():
                ws.pack(side="top", fill="both", expand=True)
        except Exception:
            pass
        try:
            apply_win_titlebar_color(app)
        except Exception:
            pass
        try:
            if hasattr(app, "_refresh_wallpaper_surfaces"):
                app._refresh_wallpaper_surfaces()
        except Exception:
            pass
        try:
            app.update_idletasks()
            app.update()
        except Exception:
            pass
        try:
            # Ensure Home canvas & carousels have laid out to the final packed dimensions
            if getattr(app, "_center_scene", "") == "home" and hasattr(app, "_home_render_all"):
                app._home_render_all()
            app.update_idletasks()
            app.update()
        except Exception:
            pass

    # Fallback if non-Windows or missing frame/geometry
    if os.name != "nt" or splash_rgb is None or sw < 100 or sh < 100:
        res = _redesigned_dismiss_splash_overlay(app)
        _ensure_ui_packed_and_settled()
        return res

    # 2) Place a pixel-perfect borderless curtain showing the exact final splash frame over the client area
    curtain = None
    curtain_blitter = None
    try:
        import tkinter as tk

        curtain = tk.Toplevel(app)
        curtain.withdraw()
        curtain.overrideredirect(True)
        curtain.configure(bg=_BG_HEX)
        curtain.geometry(f"{sw}x{sh}+{sx}+{sy}")
        try:
            curtain.transient(app)
        except Exception:
            pass
        c_cv = tk.Canvas(curtain, width=sw, height=sh, bg=_BG_HEX, highlightthickness=0, bd=0)
        c_cv.pack(fill="both", expand=True)
        c_ph = ImageTk.PhotoImage(splash_rgb)
        c_cv.create_image(0, 0, anchor="nw", image=c_ph)
        curtain._keep_ph = c_ph
        curtain.deiconify()
        curtain.lift()
        curtain.update()
        curtain_blitter = _Win32DirectBlitter(int(c_cv.winfo_id()), sw, sh)
        curtain_blitter.blit_rgb(splash_rgb)
    except Exception:
        if curtain is not None:
            try:
                curtain.destroy()
            except Exception:
                pass
        curtain = None
        curtain_blitter = None

    # 3) Behind the opaque curtain: destroy splash, pack header + workspace, and settle the FULL Home Dashboard!
    res = _redesigned_dismiss_splash_overlay(app)
    _ensure_ui_packed_and_settled()

    if curtain is None or curtain_blitter is None:
        return res

    # 4) Capture the completely rendered Home Dashboard and animate a silky ~240ms blur cross-fade!
    try:
        home_rgb = _capture_window_client_rgb(app, sw, sh)
        splash_blur = _fast_blur_rgb(splash_rgb, radius=6.5)
        home_blur = _fast_blur_rgb(home_rgb, radius=6.5)

        n_steps = 12
        step_ms = 18  # ~220ms total fast premium blur transition at ~55 fps

        def _anim_step(k=1):
            try:
                if not curtain.winfo_exists():
                    return
                u = k / float(n_steps)
                # Fast smooth blur-out of splash -> blur-in -> crisp reveal of Home Dashboard
                if u <= 0.45:
                    p = _smootherstep(u / 0.45)
                    s_cur = Image.blend(splash_rgb, splash_blur, p)
                    frame = Image.blend(s_cur, home_blur, p * 0.55)
                else:
                    p = _smootherstep((u - 0.45) / 0.55)
                    mid = Image.blend(splash_blur, home_blur, 0.55 + 0.45 * p)
                    frame = Image.blend(mid, home_rgb, p)
                curtain_blitter.blit_rgb(frame)
            except Exception:
                k = n_steps

            if k < n_steps:
                try:
                    app.after(step_ms, lambda nxt=k + 1: _anim_step(nxt))
                except Exception:
                    _close_curtain()
            else:
                try:
                    app.after(14, _close_curtain)
                except Exception:
                    _close_curtain()

        def _close_curtain():
            try:
                curtain_blitter.close()
            except Exception:
                pass
            try:
                if curtain.winfo_exists():
                    curtain.destroy()
            except Exception:
                pass

        _anim_step(1)
    except Exception:
        try:
            curtain_blitter.close()
        except Exception:
            pass
        try:
            if curtain.winfo_exists():
                curtain.destroy()
        except Exception:
            pass
    return res


def _anim_dismiss_splash_overlay(self):
    anim = getattr(self, "_twixy_splash_anim", None)
    if anim is not None and anim.active and not getattr(self, "_splash_dismissed", False):
        # the splash is guaranteed to stay on screen for >= 5 s: the real dismiss runs after the finale
        if anim.request_dismiss(lambda: _finalize_splash_dismiss(self)):
            return None
    return _finalize_splash_dismiss(self)
