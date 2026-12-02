"""Schermata di caricamento animata Minimal Obsidian Slate per Twixy Desktop (5.0s obbligatori).

Allineata cromaticamente alla nuova interfaccia Minimal Obsidian Slate:
- Colore principale: Obsidian Slate (`#0D0F14` base, `#12151D` / `#161A24` / `#1E2330` superfici scolpite),
  con accenti secondari Iride morbido (`#6E56CF` / `#7E67DB`) e riflessi Argento-Ardesia (`#94A3B8` / `#ECEEF4`).
- Atmosfera volumetrica scura vellutata + due grandi archi architettonici 3D in vetro ardesia satinato
  con bisellatura luminosa anti-aliasata agli angoli.
- Sfera di cristallo fumé 3D (`#141822`) attorno a `logo.png` con anello orbitale 3D fluido (occlusione fronte/retro,
  filamenti iride/argento/ardesia, pre-rendering asincrono a zero scatti).
- Sprite RGBA traslucidi (tessere vetro ardesia, stelle a 4 punte sobrie, stream binari minimali, polvere fine)
  e barra di avanzamento `#12151D`/`#1E2330` con riempimento `#6E56CF`, cometa morbida e micro-scintille,
  sincronizzata su 5.0 secondi obbligatori.
"""

import math
import os
import random
import sys
import threading
import time
import tkinter as tk

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageTk

from . import _state

SPLASH_MIN_DURATION_SEC = 5.0
SPLASH_MAX_FAVS_WAIT_SEC = 5.8
SPLASH_TICK_MS = 24  # ~42 FPS fluidi
ORB_TOTAL_FRAMES = 28


def _resolve_logo_png_path():
    core = getattr(_state, "core", None)
    cands = []
    if core is not None and getattr(core, "LOGO_PNG_PATH", None):
        cands.append(str(core.LOGO_PNG_PATH))
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    meipass = getattr(sys, "_MEIPASS", "") or ""
    exe_dir = os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False) else here
    cands.extend([
        os.path.join(here, "logo.png"),
        os.path.join(exe_dir, "logo.png"),
        os.path.join(meipass, "logo.png") if meipass else "",
    ])
    for p in cands:
        if p and os.path.isfile(p):
            return p
    return None


def _load_splash_font(size, bold=False, mono=False):
    win_fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    if mono:
        names = ["consolab.ttf" if bold else "consola.ttf", "cascadiamono.ttf", "courbd.ttf" if bold else "cour.ttf"]
    else:
        names = ["segoeuib.ttf" if bold else "segoeui.ttf", "arialbd.ttf" if bold else "arial.ttf"]
    for nm in names:
        fp = os.path.join(win_fonts, nm)
        if os.path.isfile(fp):
            try:
                return ImageFont.truetype(fp, int(size))
            except Exception:
                pass
    try:
        return ImageFont.load_default()
    except Exception:
        return None


def _make_annulus_mask(size_wh, outer_bbox, inner_bbox, blur_px=1.2):
    """Crea una maschera ad anello ultra-liscia (blur anti-alias) per archi 3D scolpiti senza scalettature."""
    m_out = Image.new("L", size_wh, 0)
    ImageDraw.Draw(m_out).ellipse(outer_bbox, fill=255)
    m_in = Image.new("L", size_wh, 0)
    ImageDraw.Draw(m_in).ellipse(inner_bbox, fill=255)
    ring = ImageChops.subtract(m_out, m_in)
    if blur_px > 0:
        ring = ring.filter(ImageFilter.GaussianBlur(radius=blur_px))
    return ring


def _build_cosmic_backdrop_rgba(w, h, logo_title_y):
    """Genera lo sfondo Minimal Obsidian Slate (`#0D0F14`):
    atmosfera profonda ardesia/grafite con velature iride `#6E56CF`, due grandi archi architettonici 3D
    in ardesia satinata (`#12151D` / `#1A1F2B`) con bisello luminoso agli angoli e wordmark 'Twixy' nitido."""
    w = max(640, int(w))
    h = max(420, int(h))
    sw, sh = max(320, w // 2), max(210, h // 2)
    rng = random.Random(20261125)

    # 1) Base esatta della nuova UI: #0D0F14 -> (13, 15, 20) per transizione 100% continua all'apertura dell'app
    sky = Image.new("RGBA", (sw, sh), (13, 15, 20, 255))

    neb1 = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    dn1 = ImageDraw.Draw(neb1)
    # Volumi atmosferici Obsidian Slate + delicata luce diffusa Iris (#6E56CF) e Steel Blue
    macro_blobs = [
        (0.14, 0.86, 0.38, 0.30, (24, 29, 42, 210)),
        (0.28, 0.72, 0.30, 0.24, (32, 38, 56, 165)),
        (0.49, 0.44, 0.34, 0.28, (26, 31, 46, 190)),
        (0.50, 0.38, 0.22, 0.18, (110, 86, 207, 72)),
        (0.76, 0.28, 0.34, 0.26, (26, 32, 48, 195)),
        (0.88, 0.18, 0.28, 0.24, (84, 72, 158, 68)),
        (0.20, 0.24, 0.24, 0.20, (72, 64, 138, 56)),
        (0.80, 0.72, 0.26, 0.22, (20, 24, 35, 175)),
    ]
    for rx, ry, rw_f, rh_f, col in macro_blobs:
        cx_s, cy_s = int(rx * sw), int(ry * sh)
        rx_s, ry_s = int(rw_f * sw), int(rh_f * sh)
        dn1.ellipse((cx_s - rx_s, cy_s - ry_s, cx_s + rx_s, cy_s + ry_s), fill=col)
    neb1 = neb1.filter(ImageFilter.GaussianBlur(radius=max(22, int(min(sw, sh) * 0.12))))
    sky = Image.alpha_composite(sky, neb1)

    # 2) Velature setose ardesia/argento/iride (sobrie, zero fucsia o viola fluo)
    neb_wisps = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    for _ in range(30):
        t_pos = rng.uniform(-0.06, 1.06)
        px = int((t_pos + rng.uniform(-0.18, 0.18)) * sw)
        py = int(((1.00 - t_pos * 0.76) + rng.uniform(-0.20, 0.20)) * sh)
        ww = max(24, int(rng.uniform(0.13, 0.28) * sw))
        wh = max(10, int(rng.uniform(0.035, 0.080) * sh))
        wisp = Image.new("RGBA", (ww * 2, wh * 2), (0, 0, 0, 0))
        dw = ImageDraw.Draw(wisp)
        if rng.random() < 0.34:
            w_col = (9, 11, 16, rng.randint(90, 150))
        else:
            w_col = rng.choice([
                (36, 43, 62, 95),
                (47, 56, 77, 82),
                (110, 86, 207, 46),
                (126, 103, 219, 38),
                (100, 116, 139, 44),
            ])
        dw.ellipse((ww // 3, wh // 2, ww * 2 - ww // 3, wh * 2 - wh // 2), fill=w_col)
        wisp = wisp.rotate(rng.uniform(-40, 40), resample=Image.Resampling.BILINEAR, expand=True)
        neb_wisps.alpha_composite(
            wisp,
            dest=(max(0, min(sw - 1, px - wisp.width // 2)), max(0, min(sh - 1, py - wisp.height // 2))),
        )
    neb_wisps = neb_wisps.filter(ImageFilter.GaussianBlur(radius=max(8, int(min(sw, sh) * 0.034))))
    sky = Image.alpha_composite(sky, neb_wisps)

    # 3) Alone ambientale controllato dietro i due archi angolari (Iris #6E56CF + Slate)
    rings_half = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))

    tl_glow = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    m_tl_glow = _make_annulus_mask(
        (sw, sh),
        (-int(0.36 * sw), -int(0.58 * sh), int(0.43 * sw), int(0.47 * sh)),
        (-int(0.36 * sw), -int(0.58 * sh), int(0.31 * sw), int(0.32 * sh)),
        blur_px=max(9, int(sh * 0.040)),
    )
    tl_glow.paste((110, 86, 207, 115), (0, 0), m_tl_glow)
    rings_half = Image.alpha_composite(rings_half, tl_glow)

    br_glow = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    m_br_glow = _make_annulus_mask(
        (sw, sh),
        (int(0.58 * sw), int(0.51 * sh), int(1.38 * sw), int(1.58 * sh)),
        (int(0.68 * sw), int(0.64 * sh), int(1.38 * sw), int(1.58 * sh)),
        blur_px=max(9, int(sh * 0.040)),
    )
    br_glow.paste((110, 86, 207, 120), (0, 0), m_br_glow)
    rings_half = Image.alpha_composite(rings_half, br_glow)

    sky = Image.alpha_composite(sky, rings_half)
    full = sky.resize((w, h), Image.Resampling.BICUBIC)

    # Micro-stelle fredde argento/ardesia (occluse realisticamente dagli archi in primo piano)
    d_stars = ImageDraw.Draw(full)
    for _ in range(175):
        sx = rng.randint(4, w - 5)
        sy = rng.randint(4, h - 5)
        br = rng.random()
        if br < 0.68:
            d_stars.point((sx, sy), fill=(133, 142, 158, rng.randint(55, 130)))
        elif br < 0.92:
            d_stars.ellipse((sx - 1, sy - 1, sx + 1, sy + 1), fill=(203, 213, 225, rng.randint(105, 185)))
        else:
            d_stars.ellipse((sx - 1, sy - 1, sx + 2, sy + 2), fill=(180, 172, 238, rng.randint(135, 205)))

    # Corpi 3D in vetro Obsidian-Slate anodizzato (#12151D interno + #1A202E esterno + bisello Iris/Argento)
    rings_hi = Image.new("RGBA", (w, h), (0, 0, 0, 0))

    # --- Arco Top-Left ---
    m_tl_in = _make_annulus_mask(
        (w, h),
        (-int(0.40 * w), -int(0.64 * h), int(0.325 * w), int(0.345 * h)),
        (-int(0.44 * w), -int(0.70 * h), int(0.245 * w), int(0.240 * h)),
        blur_px=1.6,
    )
    rings_hi.paste((18, 21, 29, 236), (0, 0), m_tl_in)  # #12151D

    m_tl_out = _make_annulus_mask(
        (w, h),
        (-int(0.34 * w), -int(0.56 * h), int(0.415 * w), int(0.455 * h)),
        (-int(0.38 * w), -int(0.61 * h), int(0.342 * w), int(0.368 * h)),
        blur_px=1.6,
    )
    rings_hi.paste((26, 32, 46, 242), (0, 0), m_tl_out)  # Elevated Slate

    tl_crest = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    m_tl_crest = _make_annulus_mask(
        (w, h),
        (-int(0.346 * w), -int(0.566 * h), int(0.415 * w), int(0.455 * h)),
        (-int(0.357 * w), -int(0.579 * h), int(0.397 * w), int(0.433 * h)),
        blur_px=max(3.2, min(w, h) * 0.0055),
    )
    tl_crest.paste((126, 103, 219, 195), (0, 0), m_tl_crest)  # #7E67DB iris bevel glow
    m_tl_core = _make_annulus_mask(
        (w, h),
        (-int(0.344 * w), -int(0.563 * h), int(0.415 * w), int(0.455 * h)),
        (-int(0.349 * w), -int(0.570 * h), int(0.408 * w), int(0.446 * h)),
        blur_px=1.3,
    )
    tl_crest.paste((226, 232, 240, 190), (0, 0), m_tl_core)  # Crisp silver-ice hairline
    rings_hi = Image.alpha_composite(rings_hi, tl_crest)

    # --- Arco Bottom-Right ---
    m_br_in = _make_annulus_mask(
        (w, h),
        (int(0.675 * w), int(0.635 * h), int(1.42 * w), int(1.66 * h)),
        (int(0.755 * w), int(0.740 * h), int(1.46 * w), int(1.72 * h)),
        blur_px=1.6,
    )
    rings_hi.paste((18, 21, 29, 238), (0, 0), m_br_in)  # #12151D

    m_br_out = _make_annulus_mask(
        (w, h),
        (int(0.588 * w), int(0.525 * h), int(1.36 * w), int(1.56 * h)),
        (int(0.656 * w), int(0.612 * h), int(1.40 * w), int(1.62 * h)),
        blur_px=1.6,
    )
    rings_hi.paste((26, 32, 46, 244), (0, 0), m_br_out)  # Elevated Slate

    br_crest = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    m_br_crest = _make_annulus_mask(
        (w, h),
        (int(0.588 * w), int(0.525 * h), int(1.36 * w), int(1.56 * h)),
        (int(0.604 * w), int(0.546 * h), int(1.37 * w), int(1.57 * h)),
        blur_px=max(3.2, min(w, h) * 0.0055),
    )
    br_crest.paste((126, 103, 219, 200), (0, 0), m_br_crest)  # #7E67DB iris bevel glow
    m_br_core = _make_annulus_mask(
        (w, h),
        (int(0.588 * w), int(0.525 * h), int(1.36 * w), int(1.56 * h)),
        (int(0.595 * w), int(0.534 * h), int(1.365 * w), int(1.565 * h)),
        blur_px=1.3,
    )
    br_crest.paste((226, 232, 240, 195), (0, 0), m_br_core)  # Crisp silver-ice hairline
    rings_hi = Image.alpha_composite(rings_hi, br_crest)

    full = Image.alpha_composite(full, rings_hi)

    # 4) Wordmark "Twixy" minimale e pulito (#ECEEF4 con alone soffuso #6E56CF)
    scale = max(0.72, min(1.35, min(w / 1460.0, h / 860.0)))
    title_sz = max(34, int(round(48 * scale)))
    font_title = _load_splash_font(title_sz, bold=True)
    txt_glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dtg = ImageDraw.Draw(txt_glow)
    cx = w // 2
    dtg.text((cx, int(logo_title_y)), "Twixy", font=font_title, fill=(110, 86, 207, 155), anchor="mm")
    txt_glow = txt_glow.filter(ImageFilter.GaussianBlur(radius=max(8, int(12 * scale))))
    full = Image.alpha_composite(full, txt_glow)

    dt_sharp = ImageDraw.Draw(full)
    dt_sharp.text((cx, int(logo_title_y) + 2), "Twixy", font=font_title, fill=(8, 10, 14, 215), anchor="mm")
    dt_sharp.text((cx, int(logo_title_y)), "Twixy", font=font_title, fill=(236, 238, 244, 255), anchor="mm")

    return full


def _draw_4pt_star_pil(draw, cx, cy, outer_r, inner_r, fill, glow_draw=None, glow_fill=None):
    pts = []
    for i in range(8):
        ang = i * (math.pi / 4.0) - (math.pi / 2.0)
        r = outer_r if (i % 2 == 0) else inner_r
        pts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))
    if glow_draw is not None and glow_fill is not None:
        g_pts = []
        for i in range(8):
            ang = i * (math.pi / 4.0) - (math.pi / 2.0)
            r = (outer_r * 1.65) if (i % 2 == 0) else (inner_r * 1.9)
            g_pts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))
        glow_draw.polygon(g_pts, fill=glow_fill)
    draw.polygon(pts, fill=fill)


def _prepare_orb_static_assets(orb_w, orb_h, logo_path):
    """Pre-costruisce la sfera di cristallo fumé Obsidian Slate (`#141822`) + `logo.png` con riflesso vitreo."""
    cx, cy = orb_w // 2, orb_h // 2
    sphere_r = int(min(orb_w, orb_h) * 0.285)

    # Alone atmosferico morbido Slate + Iris (#6E56CF)
    halo = Image.new("RGBA", (orb_w, orb_h), (0, 0, 0, 0))
    dh = ImageDraw.Draw(halo)
    dh.ellipse(
        (cx - int(sphere_r * 1.48), cy - int(sphere_r * 1.38), cx + int(sphere_r * 1.48), cy + int(sphere_r * 1.38)),
        fill=(110, 86, 207, 92),
    )
    dh.ellipse(
        (cx - int(sphere_r * 1.15), cy - int(sphere_r * 1.15), cx + int(sphere_r * 1.15), cy + int(sphere_r * 1.15)),
        fill=(47, 56, 77, 115),
    )
    halo = halo.filter(ImageFilter.GaussianBlur(radius=max(13, int(sphere_r * 0.35))))

    # Sfera vitrea Smoked Obsidian (#141822) in armonia con bg_card (#12151D) e bg_streamer_card (#161A24)
    sphere = Image.new("RGBA", (orb_w, orb_h), (0, 0, 0, 0))
    ds = ImageDraw.Draw(sphere)
    ds.ellipse((cx - sphere_r, cy - sphere_r, cx + sphere_r, cy + sphere_r), fill=(20, 24, 34, 238))

    inner_glow = Image.new("RGBA", (orb_w, orb_h), (0, 0, 0, 0))
    dig = ImageDraw.Draw(inner_glow)
    dig.ellipse(
        (cx - int(sphere_r * 0.88), cy - int(sphere_r * 0.76), cx + int(sphere_r * 0.88), cy + int(sphere_r * 0.94)),
        fill=(34, 41, 58, 210),
    )
    dig.ellipse(
        (cx - int(sphere_r * 0.64), cy - int(sphere_r * 0.36), cx + int(sphere_r * 0.64), cy + int(sphere_r * 0.88)),
        fill=(110, 86, 207, 118),
    )
    dig.ellipse(
        (cx - int(sphere_r * 0.46), cy + int(sphere_r * 0.18), cx + int(sphere_r * 0.50), cy + int(sphere_r * 0.92)),
        fill=(148, 163, 184, 88),
    )
    inner_glow = inner_glow.filter(ImageFilter.GaussianBlur(radius=max(9, int(sphere_r * 0.24))))

    mask = Image.new("L", (orb_w, orb_h), 0)
    ImageDraw.Draw(mask).ellipse((cx - sphere_r, cy - sphere_r, cx + sphere_r, cy + sphere_r), fill=255)
    mask_aa = mask.filter(ImageFilter.GaussianBlur(radius=0.8))

    inner_clipped = Image.new("RGBA", (orb_w, orb_h), (0, 0, 0, 0))
    inner_clipped.paste(inner_glow, (0, 0), mask_aa)
    sphere = Image.alpha_composite(sphere, inner_clipped)

    if logo_path and os.path.isfile(logo_path):
        try:
            raw_logo = Image.open(logo_path).convert("RGBA")
            logo_sz = int(sphere_r * 1.22)
            lw, lh = raw_logo.size
            if lw > 0 and lh > 0:
                sc_l = min(logo_sz / float(lw), logo_sz / float(lh))
                nw, nh = max(16, int(round(lw * sc_l))), max(16, int(round(lh * sc_l)))
                logo_img = raw_logo.resize((nw, nh), Image.Resampling.LANCZOS)
                # Leggera desaturazione armonica verso l'iride #6E56CF per integrare il logo nel cristallo fumé
                r_ch, g_ch, b_ch, a_ch = logo_img.split()
                tint = Image.new("RGB", (nw, nh), (198, 196, 236))
                blended_rgb = ImageChops.multiply(Image.merge("RGB", (r_ch, g_ch, b_ch)), tint)
                logo_harmonized = Image.blend(
                    logo_img,
                    Image.merge("RGBA", (*blended_rgb.split(), a_ch)),
                    0.28,
                )
                logo_layer = Image.new("RGBA", (orb_w, orb_h), (0, 0, 0, 0))
                logo_layer.paste(
                    logo_harmonized,
                    (cx - nw // 2, cy - nh // 2 + int(sphere_r * 0.03)),
                    logo_harmonized,
                )
                sphere = Image.alpha_composite(sphere, logo_layer)
        except Exception:
            pass

    # Riflesso speculare curvo vitreo superiore
    spec = Image.new("RGBA", (orb_w, orb_h), (0, 0, 0, 0))
    dspec = ImageDraw.Draw(spec)
    dspec.ellipse(
        (cx - int(sphere_r * 0.70), cy - int(sphere_r * 0.92), cx + int(sphere_r * 0.60), cy - int(sphere_r * 0.20)),
        fill=(255, 255, 255, 62),
    )
    spec = spec.filter(ImageFilter.GaussianBlur(radius=max(5, int(sphere_r * 0.12))))
    spec_clipped = Image.new("RGBA", (orb_w, orb_h), (0, 0, 0, 0))
    spec_clipped.paste(spec, (0, 0), mask_aa)
    sphere = Image.alpha_composite(sphere, spec_clipped)

    # Rim Fresnel argento-ardesia + iride sottile attorno alla sfera
    rim_l = Image.new("RGBA", (orb_w, orb_h), (0, 0, 0, 0))
    m_rim = _make_annulus_mask(
        (orb_w, orb_h),
        (cx - sphere_r, cy - sphere_r, cx + sphere_r, cy + sphere_r),
        (cx - sphere_r + 2, cy - sphere_r + 2, cx + sphere_r - 2, cy + sphere_r - 2),
        blur_px=0.9,
    )
    rim_l.paste((182, 188, 214, 175), (0, 0), m_rim)
    sphere = Image.alpha_composite(sphere, rim_l)

    return {
        "orb_w": orb_w,
        "orb_h": orb_h,
        "sphere_r": sphere_r,
        "halo": halo,
        "sphere": sphere,
        "frames": {},
        "lock": threading.Lock(),
    }


def _render_orb_plasma_frame(assets, frame_idx, total_frames=ORB_TOTAL_FRAMES):
    """Renderizza un frame RGBA dell'anello energetico 3D attorno alla sfera in palette Iris + Slate Silver."""
    idx = int(frame_idx) % int(total_frames)
    with assets["lock"]:
        if idx in assets["frames"]:
            return assets["frames"][idx]

    orb_w = assets["orb_w"]
    orb_h = assets["orb_h"]
    sphere_r = assets["sphere_r"]
    cx, cy_base = orb_w // 2, orb_h // 2

    phase = (2.0 * math.pi * idx) / float(total_frames)
    bob_y = int(round(math.sin(phase) * max(2.0, sphere_r * 0.05)))
    cy = cy_base + bob_y

    tilt = -0.37  # ~ -21.2 gradi
    cos_t, sin_t = math.cos(tilt), math.sin(tilt)
    rx_base = sphere_r * 1.68
    ry_base = sphere_r * 0.54

    def _ring_pt(ang, r_mult=1.0, y_wobble=0.0):
        lx = math.cos(ang) * (rx_base * r_mult)
        ly = math.sin(ang) * (ry_base * r_mult) + y_wobble
        return (cx + lx * cos_t - ly * sin_t, cy + lx * sin_t + ly * cos_t)

    def _draw_half_vortex(is_front):
        aura_l = Image.new("RGBA", (orb_w, orb_h), (0, 0, 0, 0))
        mid_l = Image.new("RGBA", (orb_w, orb_h), (0, 0, 0, 0))
        core_l = Image.new("RGBA", (orb_w, orb_h), (0, 0, 0, 0))
        da = ImageDraw.Draw(aura_l)
        dm = ImageDraw.Draw(mid_l)
        dc = ImageDraw.Draw(core_l)

        a_start = -0.08 if is_front else (math.pi - 0.08)
        a_end = (math.pi + 0.08) if is_front else (2.0 * math.pi + 0.08)
        steps = 48

        # Nastri orbitali raffinati: Muted Iris (#6E56CF / #7E67DB) + Steel Slate (#64748B) + Ice Silver (#ECEEF4)
        ribbons = [
            (1.00, 3.0, sphere_r * 0.048, 1.0, (110, 86, 207, 210), (165, 152, 236, 225), (236, 238, 244, 240), 18, 7, 2),
            (0.93, 4.0, sphere_r * 0.040, -2.0, (71, 85, 118, 205), (148, 163, 184, 225), (241, 245, 249, 240), 16, 6, 2),
            (1.06, 2.0, sphere_r * 0.052, 2.0, (126, 103, 219, 185), (196, 188, 246, 210), (248, 250, 252, 215), 16, 5, 2),
            (0.97, 5.0, sphere_r * 0.028, 3.0, (52, 64, 92, 185), (129, 140, 218, 205), (226, 232, 240, 225), 13, 4, 2),
        ]

        for r_m, freq, amp, spd, a_col, m_col, c_col, aw, mw, cw_px in ribbons:
            pts = []
            for s in range(steps + 1):
                u_s = s / float(steps)
                ang = a_start + (a_end - a_start) * u_s
                wob = math.sin(ang * freq + phase * spd) * amp
                rm_dyn = r_m + 0.035 * math.cos(ang * 2.0 - phase * spd)
                pts.append(_ring_pt(ang, rm_dyn, wob))

            for s in range(steps):
                ang_m = a_start + (a_end - a_start) * ((s + 0.5) / float(steps))
                persp = (0.82 + 0.34 * max(0.0, math.sin(ang_m))) if is_front else 0.66
                surge = 0.70 + 0.30 * math.sin(ang_m * 2.0 - phase * 2.0)
                aa = min(255, int(a_col[3] * persp * surge))
                ma = min(255, int(m_col[3] * persp * (0.74 + 0.26 * surge)))
                ca = min(255, int(c_col[3] * persp * (0.68 + 0.32 * surge)))
                da.line([pts[s], pts[s + 1]], fill=(a_col[0], a_col[1], a_col[2], aa), width=max(5, int(round(aw * persp))))
                dm.line([pts[s], pts[s + 1]], fill=(m_col[0], m_col[1], m_col[2], ma), width=max(3, int(round(mw * persp))))
                if surge > 0.74:
                    dc.line([pts[s], pts[s + 1]], fill=(c_col[0], c_col[1], c_col[2], ca), width=max(1, int(round(cw_px * persp))))

        # Nodi luminosi lungo l'orbita (Iris + Ice Silver)
        for k_n in range(8):
            orb_ang = (phase + k_n * (math.pi / 4.0)) % (2.0 * math.pi)
            in_half = (0.0 <= orb_ang <= math.pi) if is_front else (orb_ang > math.pi)
            if not in_half:
                continue
            nx, ny = _ring_pt(orb_ang, 1.0 + 0.025 * math.sin(phase * 2.0 + k_n), 0.0)
            nr = 4.6 if is_front else 3.0
            g_c = (148, 163, 184, 195) if (k_n % 2 == 0) else (126, 103, 219, 205)
            da.ellipse((nx - nr * 2.6, ny - nr * 2.6, nx + nr * 2.6, ny + nr * 2.6), fill=g_c)
            dc.ellipse((nx - nr * 0.70, ny - nr * 0.70, nx + nr * 0.70, ny + nr * 0.70), fill=(248, 250, 252, 240))

        aura_l = aura_l.filter(ImageFilter.GaussianBlur(radius=max(8, int(sphere_r * 0.15))))
        mid_l = mid_l.filter(ImageFilter.GaussianBlur(radius=max(2, int(sphere_r * 0.032))))
        core_l = core_l.filter(ImageFilter.GaussianBlur(radius=0.7))
        comp = Image.alpha_composite(aura_l, mid_l)
        return Image.alpha_composite(comp, core_l)

    out = Image.new("RGBA", (orb_w, orb_h), (0, 0, 0, 0))
    out.paste(assets["halo"], (0, bob_y), assets["halo"])
    out = Image.alpha_composite(out, _draw_half_vortex(is_front=False))
    if bob_y == 0:
        out = Image.alpha_composite(out, assets["sphere"])
    else:
        shifted_sp = Image.new("RGBA", (orb_w, orb_h), (0, 0, 0, 0))
        shifted_sp.paste(assets["sphere"], (0, bob_y), assets["sphere"])
        out = Image.alpha_composite(out, shifted_sp)
    out = Image.alpha_composite(out, _draw_half_vortex(is_front=True))

    # Due stelle 4-punte sobrie ai fianchi dell'orbita (Silver-Ice + Iris)
    star_glow = Image.new("RGBA", (orb_w, orb_h), (0, 0, 0, 0))
    star_sharp = Image.new("RGBA", (orb_w, orb_h), (0, 0, 0, 0))
    dsg = ImageDraw.Draw(star_glow)
    dss = ImageDraw.Draw(star_sharp)
    p1 = 0.80 + 0.22 * math.sin(phase * 2.0 + 0.4)
    p2 = 0.80 + 0.22 * math.sin(phase * 2.0 + 2.5)
    _draw_4pt_star_pil(
        dss, cx - sphere_r * 1.40, cy - sphere_r * 0.18,
        outer_r=sphere_r * 0.21 * p1, inner_r=sphere_r * 0.052 * p1,
        fill=(236, 238, 244, 240), glow_draw=dsg, glow_fill=(126, 103, 219, 165),
    )
    _draw_4pt_star_pil(
        dss, cx + sphere_r * 1.25, cy + sphere_r * 0.44,
        outer_r=sphere_r * 0.17 * p2, inner_r=sphere_r * 0.044 * p2,
        fill=(226, 232, 240, 235), glow_draw=dsg, glow_fill=(148, 163, 184, 155),
    )
    star_glow = star_glow.filter(ImageFilter.GaussianBlur(radius=5))
    star_sharp = star_sharp.filter(ImageFilter.GaussianBlur(radius=0.5))
    out = Image.alpha_composite(out, star_glow)
    out = Image.alpha_composite(out, star_sharp)

    with assets["lock"]:
        assets["frames"][idx] = out
    return out


def _build_rgba_sprites(scale):
    """Pre-genera sprite RGBA sfumati in palette Obsidian Slate + Iris (#1E2330, #2F384D, #6E56CF)."""
    sq_photos = {}
    for key, px_sz, col_rgba, rim_rgba in [
        ("sm_v", max(10, int(round(12 * scale))), (30, 36, 50, 165), (71, 85, 105, 110)),
        ("md_v", max(16, int(round(20 * scale))), (26, 31, 43, 155), (62, 74, 98, 105)),
        ("lg_v", max(22, int(round(28 * scale))), (24, 29, 41, 145), (110, 86, 207, 95)),
        ("sm_m", max(10, int(round(13 * scale))), (110, 86, 207, 118), (165, 152, 236, 115)),
    ]:
        pad = 8
        im = Image.new("RGBA", (px_sz + pad * 2, px_sz + pad * 2), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        rad = max(3, int(round(px_sz * 0.26)))
        d.rounded_rectangle(
            (pad, pad, pad + px_sz, pad + px_sz),
            radius=rad,
            fill=col_rgba,
            outline=rim_rgba,
            width=1,
        )
        im = im.filter(ImageFilter.GaussianBlur(radius=1.15))
        sq_photos[key] = ImageTk.PhotoImage(im)

    star_photos = []
    for mult in (0.68, 0.88, 1.08):
        r_o = max(6.5, 13.5 * scale * mult)
        pad = int(r_o * 2.0) + 6
        im = Image.new("RGBA", (pad * 2, pad * 2), (0, 0, 0, 0))
        gl = Image.new("RGBA", (pad * 2, pad * 2), (0, 0, 0, 0))
        _draw_4pt_star_pil(
            ImageDraw.Draw(im), pad, pad, r_o, r_o * 0.23,
            fill=(236, 238, 244, 230),
            glow_draw=ImageDraw.Draw(gl),
            glow_fill=(110, 86, 207, 150),
        )
        gl = gl.filter(ImageFilter.GaussianBlur(radius=3.8))
        im = im.filter(ImageFilter.GaussianBlur(radius=0.5))
        star_photos.append(ImageTk.PhotoImage(Image.alpha_composite(gl, im)))

    # Testa di cometa morbida Iris (#6E56CF) + Silver White sulla punta della progress bar
    cr = max(22, int(round(32 * scale)))
    comet = Image.new("RGBA", (cr * 2, cr * 2), (0, 0, 0, 0))
    dc = ImageDraw.Draw(comet)
    dc.ellipse(
        (cr - int(cr * 0.82), cr - int(cr * 0.50), cr + int(cr * 0.82), cr + int(cr * 0.50)),
        fill=(110, 86, 207, 130),
    )
    dc.ellipse(
        (cr - int(cr * 0.52), cr - int(cr * 0.38), cr + int(cr * 0.52), cr + int(cr * 0.38)),
        fill=(165, 152, 236, 155),
    )
    comet = comet.filter(ImageFilter.GaussianBlur(radius=max(6, int(cr * 0.28))))
    dc2 = ImageDraw.Draw(comet)
    r_core = max(4, int(round(6.5 * scale)))
    dc2.ellipse((cr - r_core * 2, cr - r_core * 2, cr + r_core * 2, cr + r_core * 2), fill=(203, 213, 225, 170))
    comet = comet.filter(ImageFilter.GaussianBlur(radius=1.5))
    dc3 = ImageDraw.Draw(comet)
    dc3.ellipse((cr - r_core, cr - r_core, cr + r_core, cr + r_core), fill=(248, 250, 252, 255))
    comet_photo = ImageTk.PhotoImage(comet)

    return {
        "squares": sq_photos,
        "stars": star_photos,
        "comet": comet_photo,
    }


def _init_splash_particles(w, h):
    rng = random.Random(90421)
    scale = max(0.7, min(1.35, min(w / 1460.0, h / 860.0)))

    sq_anchors = [
        (0.08, 0.14, "md_v"), (0.04, 0.23, "sm_m"), (0.20, 0.39, "lg_v"), (0.09, 0.51, "sm_v"),
        (0.15, 0.55, "sm_m"), (0.08, 0.63, "lg_v"), (0.20, 0.69, "md_v"), (0.12, 0.81, "lg_v"),
        (0.75, 0.21, "lg_v"), (0.87, 0.18, "md_v"), (0.93, 0.27, "lg_v"), (0.79, 0.31, "sm_v"),
        (0.86, 0.42, "lg_v"), (0.78, 0.53, "sm_m"), (0.77, 0.72, "sm_v"), (0.92, 0.87, "sm_v"),
        (0.96, 0.81, "md_v"), (0.31, 0.86, "sm_m"), (0.66, 0.13, "sm_v"),
    ]
    squares = []
    for rx, ry, sp_key in sq_anchors:
        squares.append({
            "bx": rx * w,
            "by": ry * h,
            "sp_key": sp_key,
            "vy": -rng.uniform(7.0, 16.0),
            "sway_amp": rng.uniform(4.5, 12.5),
            "sway_freq": rng.uniform(0.8, 1.7),
            "phase": rng.uniform(0.0, math.tau),
        })

    stars4 = []
    for rx, ry in [
        (0.055, 0.92), (0.34, 0.86), (0.69, 0.08), (0.845, 0.07),
        (0.895, 0.11), (0.23, 0.16), (0.63, 0.26), (0.36, 0.67), (0.65, 0.73),
    ]:
        stars4.append({
            "x": rx * w,
            "y": ry * h,
            "freq": rng.uniform(1.6, 3.1),
            "phase": rng.uniform(0.0, math.tau),
        })

    motes = []
    mote_cols = ["#ECEEF4", "#CBD5E1", "#94A3B8", "#A597E8", "#7E67DB", "#64748B"]
    for _ in range(42):
        motes.append({
            "x": rng.uniform(0.03 * w, 0.97 * w),
            "y": rng.uniform(0.04 * h, 0.96 * h),
            "vx": rng.uniform(-7.0, 7.0),
            "vy": rng.uniform(-14.5, -4.0),
            "r": rng.uniform(1.0, 2.2) * scale,
            "freq": rng.uniform(2.0, 4.4),
            "phase": rng.uniform(0.0, math.tau),
            "col": mote_cols[rng.randrange(len(mote_cols))],
        })

    bin_rows = []
    for cx_f, top_f, count in ((0.265, 0.46, 8), (0.735, 0.33, 8)):
        for i in range(count):
            bits = " ".join(
                "".join(rng.choice("01") for _ in range(rng.randint(3, 7)))
                for _ in range(rng.randint(2, 3))
            )
            bin_rows.append({
                "x": (cx_f + rng.uniform(-0.028, 0.028)) * w,
                "y": (top_f + i * 0.030) * h,
                "min_y": (top_f - 0.04) * h,
                "max_y": (top_f + count * 0.030 + 0.02) * h,
                "vy": -rng.uniform(6.0, 11.0),
                "text": bits,
                "phase": rng.uniform(0.0, math.tau),
                "freq": rng.uniform(1.4, 3.0),
            })

    return {
        "squares": squares,
        "stars4": stars4,
        "motes": motes,
        "bin_rows": bin_rows,
        "sparks": [],
        "rng": rng,
    }


def _redesigned_compose_splash_artwork(self, cw, ch):
    cache = getattr(self, "_twixy_cosmic_cache", None)
    if isinstance(cache, dict) and cache.get("size") == (cw, ch):
        return cache

    scale = max(0.68, min(1.35, min(cw / 1460.0, ch / 860.0)))
    orb_cy = int(ch * 0.375)
    orb_w = max(270, int(round(440 * scale)))
    orb_h = max(204, int(round(320 * scale)))
    orb_x0 = (cw - orb_w) // 2
    orb_y0 = orb_cy - orb_h // 2

    title_y = orb_cy + int(round(126 * scale))
    sub_y = title_y + int(round(38 * scale))
    bar_w = max(280, min(int(cw * 0.34), int(round(450 * scale))))
    bar_h = max(10, int(round(11 * scale)))
    bar_x0 = (cw - bar_w) // 2
    bar_y0 = sub_y + int(round(24 * scale))

    backdrop_rgba = _build_cosmic_backdrop_rgba(cw, ch, title_y)
    bg_photo = ImageTk.PhotoImage(backdrop_rgba.convert("RGB"))
    orb_bg_patch = backdrop_rgba.crop((orb_x0, orb_y0, orb_x0 + orb_w, orb_y0 + orb_h))

    logo_path = _resolve_logo_png_path()
    orb_assets = _prepare_orb_static_assets(orb_w, orb_h, logo_path)
    _render_orb_plasma_frame(orb_assets, 0, ORB_TOTAL_FRAMES)

    def _bg_warm_orb_frames(a_ref=orb_assets):
        for fi in range(1, ORB_TOTAL_FRAMES):
            try:
                _render_orb_plasma_frame(a_ref, fi, ORB_TOTAL_FRAMES)
            except Exception:
                break

    threading.Thread(target=_bg_warm_orb_frames, daemon=True, name="twixy_splash_orb").start()

    sprites = _build_rgba_sprites(scale)
    particles = _init_splash_particles(cw, ch)

    cache = {
        "size": (cw, ch),
        "scale": scale,
        "backdrop_rgba": backdrop_rgba,
        "bg_photo": bg_photo,
        "orb_box": (orb_x0, orb_y0, orb_w, orb_h),
        "orb_bg_patch": orb_bg_patch,
        "orb_assets": orb_assets,
        "orb_composited_photos": {},
        "sprites": sprites,
        "title_y": title_y,
        "sub_y": sub_y,
        "bar_coords": (bar_x0, bar_y0, bar_x0 + bar_w, bar_y0 + bar_h),
        "particles": particles,
        "last_t": time.monotonic(),
    }
    self._twixy_cosmic_cache = cache
    self._splash_bar_coords = cache["bar_coords"]
    return cache


def _get_orb_photo_for_frame(cache, frame_idx):
    photos = cache["orb_composited_photos"]
    idx = int(frame_idx) % ORB_TOTAL_FRAMES
    if idx in photos:
        return photos[idx]
    orb_rgba = _render_orb_plasma_frame(cache["orb_assets"], idx, total_frames=ORB_TOTAL_FRAMES)
    comp = Image.alpha_composite(cache["orb_bg_patch"], orb_rgba).convert("RGB")
    ph = ImageTk.PhotoImage(comp)
    photos[idx] = ph
    return ph


def _redesigned_render_splash_frame(self):
    if getattr(self, "_splash_suppress_render", False):
        return
    sc = getattr(self, "_splash_canvas", None)
    if sc is None or getattr(self, "_splash_dismissed", False):
        return
    try:
        if not sc.winfo_exists():
            return
        cw = int(sc.winfo_width() or 0)
        ch = int(sc.winfo_height() or 0)
    except Exception:
        return
    if cw <= 40 or ch <= 40:
        return

    try:
        sc.configure(bg="#0D0F14", highlightthickness=0, bd=0)
    except Exception:
        pass

    if getattr(self, "_splash_last_size", (0, 0)) == (cw, ch) and getattr(sc, "_bg_photo", None) is not None:
        _redesigned_draw_splash_progress_fill(self)
        return

    cache = _redesigned_compose_splash_artwork(self, cw, ch)
    self._splash_last_size = (cw, ch)

    sc.delete("all")
    sc._bg_photo = cache["bg_photo"]
    sc._sprites_ref = cache["sprites"]
    sc.create_image(0, 0, anchor="nw", image=sc._bg_photo, tags=("splash_bg",))

    orb_x0, orb_y0, _, _ = cache["orb_box"]
    orb_ph0 = _get_orb_photo_for_frame(cache, 0)
    sc._orb_photo = orb_ph0
    sc._orb_item_id = sc.create_image(orb_x0, orb_y0, anchor="nw", image=orb_ph0, tags=("splash_orb",))

    scale = cache["scale"]
    sub_sz = max(11, int(round(13 * scale)))
    sc._sub_shadow_id = sc.create_text(
        cw // 2, cache["sub_y"] + 1,
        text="Caricamento in corso...",
        font=("Segoe UI", sub_sz),
        fill="#08090D",
        tags=("splash_static_ui",),
    )
    sc._sub_text_id = sc.create_text(
        cw // 2, cache["sub_y"],
        text="Caricamento in corso...",
        font=("Segoe UI", sub_sz),
        fill="#98A1B3",
        tags=("splash_static_ui",),
    )

    # Track della barra in stile Minimal Obsidian Slate (#12151D con hairline #242B3B)
    bx0, by0, bx1, by1 = cache["bar_coords"]
    r_b = (by1 - by0) / 2.0
    by_mid = (by0 + by1) / 2.0
    sc.create_line(
        bx0 + r_b, by_mid, bx1 - r_b, by_mid,
        fill="#242B3B", width=(by1 - by0) + 2, capstyle=tk.ROUND, tags=("splash_bar_track",),
    )
    sc.create_line(
        bx0 + r_b, by_mid, bx1 - r_b, by_mid,
        fill="#12151D", width=(by1 - by0), capstyle=tk.ROUND, tags=("splash_bar_track",),
    )

    _redesigned_draw_splash_progress_fill(self)


def _redesigned_draw_splash_progress_fill(self):
    sc = getattr(self, "_splash_canvas", None)
    if sc is None or getattr(self, "_splash_dismissed", False):
        return
    try:
        if not sc.winfo_exists():
            return
    except Exception:
        return
    cache = getattr(self, "_twixy_cosmic_cache", None)
    if not isinstance(cache, dict):
        return

    now_m = time.monotonic()
    t0 = float(getattr(self, "_splash_start_mono", now_m) or now_m)
    t = max(0.0, now_m - t0)
    dt = max(0.005, min(0.08, now_m - float(cache.get("last_t", now_m))))
    cache["last_t"] = now_m
    cw, ch = cache["size"]
    scale = cache["scale"]

    # 1) Aggiorna il frame 3D della sfera fumé + anello orbitale rotante
    frame_idx = int(t * 14.0) % ORB_TOTAL_FRAMES
    orb_ph = _get_orb_photo_for_frame(cache, frame_idx)
    sc._orb_photo = orb_ph
    orb_item = getattr(sc, "_orb_item_id", None)
    if orb_item:
        try:
            sc.itemconfigure(orb_item, image=orb_ph)
        except Exception:
            pass

    # 2) Aggiorna particelle, stream binari ardesia, tessere RGBA e stelle 4-punte RGBA
    sc.delete("splash_fx")
    parts = cache["particles"]
    sprites = cache["sprites"]
    rng = parts["rng"]

    bin_palette = ("#252C3D", "#323B52", "#46526E", "#6356A8")
    mono_sz = max(8, int(round(9 * scale)))
    for b in parts["bin_rows"]:
        b["y"] += b["vy"] * dt
        if b["y"] < b["min_y"]:
            b["y"] = b["max_y"]
        if rng.random() < 0.06:
            chars = list(b["text"])
            pos = rng.randrange(len(chars))
            if chars[pos] in ("0", "1"):
                chars[pos] = "1" if chars[pos] == "0" else "0"
                b["text"] = "".join(chars)
        shimmer = 0.5 + 0.5 * math.sin(t * b["freq"] + b["phase"])
        c_idx = min(len(bin_palette) - 1, int(shimmer * len(bin_palette)))
        sc.create_text(
            b["x"], b["y"],
            text=b["text"],
            font=("Consolas", mono_sz),
            fill=bin_palette[c_idx],
            tags=("splash_fx",),
        )

    sq_map = sprites["squares"]
    for sq in parts["squares"]:
        sy = (sq["by"] + sq["vy"] * t) % (ch + 60) - 30
        sx = sq["bx"] + math.sin(t * sq["sway_freq"] + sq["phase"]) * sq["sway_amp"]
        sc.create_image(sx, sy, image=sq_map[sq["sp_key"]], tags=("splash_fx",))

    for m in parts["motes"]:
        m["x"] = (m["x"] + m["vx"] * dt) % cw
        m["y"] = (m["y"] + m["vy"] * dt) % ch
        tw = 0.5 + 0.5 * math.sin(t * m["freq"] + m["phase"])
        if tw < 0.24:
            continue
        rm = m["r"] * (0.65 + 0.48 * tw)
        sc.create_oval(
            m["x"] - rm, m["y"] - rm, m["x"] + rm, m["y"] + rm,
            fill=m["col"], outline="", tags=("splash_fx",),
        )

    star_list = sprites["stars"]
    for st in parts["stars4"]:
        tw = 0.5 + 0.5 * math.sin(t * st["freq"] + st["phase"])
        s_idx = 0 if tw < 0.34 else (1 if tw < 0.72 else 2)
        sc.create_image(st["x"], st["y"], image=star_list[s_idx], tags=("splash_fx",))

    # 3) Barra di avanzamento Iris (#6E56CF -> #7E67DB -> #ECEEF4) + cometa sfumata + micro-scintille
    bx0, by0, bx1, by1 = cache["bar_coords"]
    bw_tot = max(10.0, float(bx1 - bx0))
    bh = float(by1 - by0)
    by_mid = (by0 + by1) / 2.0
    prog = max(0.025, min(1.0, float(getattr(self, "_splash_progress", 0.03) or 0.03)))
    tip_x = bx0 + max(bh, bw_tot * prog)

    grad_stops = [
        (0.00, "#5541A8"),
        (0.48, "#6E56CF"),
        (0.76, "#7E67DB"),
        (0.90, "#A597E8"),
        (1.00, "#ECEEF4"),
    ]
    fill_len = max(2.0, (tip_x - bh * 0.35) - (bx0 + bh * 0.5))
    x_start = bx0 + bh * 0.5
    sc.create_line(
        x_start, by_mid, tip_x - bh * 0.35, by_mid,
        fill="#5541A8", width=max(2.5, bh - 2), capstyle=tk.ROUND, tags=("splash_fx",),
    )
    for idx_g in range(1, len(grad_stops)):
        u0, _ = grad_stops[idx_g - 1]
        u1, col_g = grad_stops[idx_g]
        gx0 = x_start + fill_len * u0
        gx1 = x_start + fill_len * u1
        if gx1 - gx0 > 1.5:
            sc.create_line(
                gx0, by_mid, gx1, by_mid,
                fill=col_g, width=max(2.5, bh - 2), capstyle=tk.ROUND, tags=("splash_fx",),
            )

    # Scintille fisiche sottili e pulite (Silver White / Iris)
    sparks = parts["sparks"]
    if len(sparks) < 26:
        for _ in range(2):
            ang_s = rng.uniform(-math.pi * 0.65, math.pi * 0.65)
            spd_s = rng.uniform(38.0, 130.0) * scale
            sparks.append({
                "x": tip_x + rng.uniform(-2.0, 2.0),
                "y": by_mid + rng.uniform(-bh * 0.22, bh * 0.22),
                "vx": math.cos(ang_s) * spd_s + rng.uniform(5.0, 22.0),
                "vy": math.sin(ang_s) * spd_s,
                "life": 0.0,
                "max_life": rng.uniform(0.22, 0.52),
                "col": rng.choice(("#FFFFFF", "#ECEEF4", "#CBD5E1", "#A597E8", "#7E67DB")),
            })

    alive_sparks = []
    for sp in sparks:
        sp["life"] += dt
        if sp["life"] >= sp["max_life"]:
            continue
        px_prev, py_prev = sp["x"], sp["y"]
        sp["x"] += sp["vx"] * dt
        sp["y"] += sp["vy"] * dt
        sp["vx"] *= 0.94
        sp["vy"] = sp["vy"] * 0.94 + 18.0 * dt
        dx_s = sp["x"] - px_prev
        dy_s = sp["y"] - py_prev
        sc.create_line(
            sp["x"] - dx_s * 1.7, sp["y"] - dy_s * 1.7, sp["x"], sp["y"],
            fill=sp["col"], width=1.3, capstyle=tk.ROUND, tags=("splash_fx",),
        )
        alive_sparks.append(sp)
    parts["sparks"] = alive_sparks

    sc.create_image(tip_x, by_mid, image=sprites["comet"], tags=("splash_fx",))

    try:
        sc.tag_raise("splash_orb", "splash_bg")
        sc.tag_raise("splash_static_ui", "splash_orb")
        sc.tag_raise("splash_bar_track", "splash_static_ui")
        sc.tag_raise("splash_fx", "splash_bar_track")
    except Exception:
        pass

    sub_id = getattr(sc, "_sub_text_id", None)
    sub_sh = getattr(sc, "_sub_shadow_id", None)
    pct = min(100, max(1, int(round(prog * 100))))
    lbl_txt = f"Caricamento in corso...  {pct}%"
    if sub_id:
        try:
            sc.itemconfigure(sub_id, text=lbl_txt)
            if sub_sh:
                sc.itemconfigure(sub_sh, text=lbl_txt)
        except Exception:
            pass


def _redesigned_tick_splash_animation(self):
    """Loop di animazione dello splash (~42 FPS) con durata minima obbligatoria di 5.0 secondi."""
    if getattr(self, "_splash_dismissed", False) or not getattr(self, "app_running", True):
        return
    now_m = time.monotonic()
    start_m = getattr(self, "_splash_start_mono", None)
    if start_m is None:
        start_m = now_m
        self._splash_start_mono = start_m
    elapsed = max(0.0, now_m - float(start_m))

    sc = getattr(self, "_splash_canvas", None)
    if sc is not None:
        try:
            if sc.winfo_exists():
                tk.Misc.lift(sc)
        except Exception:
            pass

    ui_ready = bool(getattr(self, "_splash_ui_ready", False))
    eng_ready = bool(getattr(self, "_splash_engine_ready", False))
    favs_ready = bool(getattr(self, "_splash_favs_ready", False))
    boot_ready = ui_ready and eng_ready and (favs_ready or elapsed >= SPLASH_MAX_FAVS_WAIT_SEC)

    u_time = min(1.0, elapsed / (SPLASH_MIN_DURATION_SEC - 0.12))
    smooth_u = u_time * u_time * (3.0 - 2.0 * u_time)
    paced_target = 0.02 + 0.95 * (0.35 * u_time + 0.65 * smooth_u)

    if not ui_ready:
        paced_target = min(paced_target, 0.45)
    elif not eng_ready:
        paced_target = min(paced_target, 0.78)
    elif not boot_ready:
        paced_target = min(paced_target, 0.94)

    if elapsed >= SPLASH_MIN_DURATION_SEC and boot_ready:
        paced_target = 1.0

    self._splash_target = paced_target
    cur = float(getattr(self, "_splash_progress", 0.02) or 0.02)
    if cur < paced_target:
        step = max(0.008, (paced_target - cur) * 0.22)
        cur = min(paced_target, cur + step)
        self._splash_progress = cur

    self._draw_splash_progress_fill()

    if elapsed >= SPLASH_MIN_DURATION_SEC and boot_ready and cur >= 0.995:
        if not getattr(self, "_splash_closing_scheduled", False):
            self._splash_closing_scheduled = True
            self._splash_progress = 1.0
            self._draw_splash_progress_fill()
            self.after(110, self._dismiss_splash_overlay)
        return

    self.after(SPLASH_TICK_MS, self._tick_splash_animation)


def _redesigned_dismiss_splash_overlay(self):
    if getattr(self, "_splash_dismissed", False):
        return
    res = None
    orig_fn = getattr(_state.orig, "_orig_dismiss_splash_overlay", None)
    if callable(orig_fn):
        res = orig_fn(self)
    else:
        self._splash_dismissed = True
        sc = getattr(self, "_splash_canvas", None)
        self._splash_canvas = None
        if sc is not None:
            try:
                if sc.winfo_exists():
                    sc.destroy()
            except Exception:
                pass
    self._twixy_cosmic_cache = None
    self._splash_closing_scheduled = False
    return res
