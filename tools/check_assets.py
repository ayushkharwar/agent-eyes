#!/usr/bin/env python3
"""Programmatic visual QA for the rendered demo assets.

Checks (no network, no vision model):
- every glyph used in frames exists in the chosen font (no tofu / .notdef boxes)
- every frame line fits the terminal columns and rows (no clipping or overflow)
- GIF duration is 12-20 s, frame count sane, no brightness flashing
- palette contains the brand mint/cyan and text contrast against the navy background
Run from the repo root: python3 tools/check_assets.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, ROOT)
import render_demo as rd  # noqa: E402
from PIL import Image  # noqa: E402


def relative_luminance(rgb):
    def ch(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a, b):
    la, lb = relative_luminance(a), relative_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def glyph_exists(font, ch):
    sentinel = "\U0010FFFD"
    if ch in " \t\n":
        return True
    a = bytes(font.getmask(ch))
    b = bytes(font.getmask(sentinel))
    if rd.EMOJI_RE.match(ch):
        return True  # stripped before drawing
    return not (a == b and len(a) > 0)


def main():
    errors = []
    term = rd.Terminal()
    frames = rd.ui_frames()
    # 1. glyph coverage + line fit on every frame
    missing = {}
    max_cols = 0
    max_rows = 0
    for lines, _dur in frames:
        plain = [rd.ANSI_RE.sub("", ln) for ln in lines]
        max_rows = max(max_rows, len(plain))
        for ln in plain:
            max_cols = max(max_cols, len(ln))
            for ch in ln:
                if ch in " \t\n" or rd.EMOJI_RE.match(ch):
                    continue
                if not glyph_exists(term.font, ch):
                    missing[ch] = lines[0][:40]
    if missing:
        errors.append("missing glyphs: " + ", ".join(f"U+{ord(c):04X}" for c in missing))
    if max_cols > term.cols:
        errors.append(f"line too long for terminal: {max_cols} cols > {term.cols}")
    if max_rows > term.rows:
        errors.append(f"frame too tall: {max_rows} rows > {term.rows}")

    # 2. GIF checks
    gif = Image.open(os.path.join(rd.ASSETS, "demo.gif"))
    durations = []
    frames_gif = 0
    lum = []
    brand = {"mint": False, "cyan": False}
    while True:
        try:
            gif.seek(frames_gif)
        except EOFError:
            break
        durations.append(gif.info.get("duration", 0))
        rgb = gif.convert("RGB")
        small = rgb.resize((52, 32))
        px = list(small.getdata())
        lum.append(sum(0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in px) / len(px))
        colors = rgb.getcolors(maxcolors=1 << 20) or []
        for _n, c in colors:
            if abs(c[0] - 96) < 24 and abs(c[1] - 237) < 24 and abs(c[2] - 205) < 24:
                brand["mint"] = True
            if abs(c[0] - 128) < 24 and abs(c[1] - 186) < 24 and abs(c[2] - 255) < 24:
                brand["cyan"] = True
        frames_gif += 1
    total_s = sum(durations) / 1000.0
    print(f"gif: {frames_gif} frames, {total_s:.1f}s, avg duration {sum(durations)/max(1,len(durations)):.0f}ms")
    if not 12 <= total_s <= 20:
        errors.append(f"gif duration {total_s:.1f}s outside 12-20s")
    if not brand["mint"] or not brand["cyan"]:
        errors.append(f"brand palette missing: {brand}")
    deltas = [abs(lum[i + 1] - lum[i]) for i in range(len(lum) - 1)]
    if deltas and max(deltas) > 18:
        errors.append(f"possible flash: max frame luminance delta {max(deltas):.1f}")
    print(f"luminance delta max {max(deltas) if deltas else 0:.2f} (no flashing when small)")

    # 3. contrast of card colors against the terminal background
    bg = rd.BG
    for name, col in (("text", rd.TEXT), ("cyan", rd.CYAN), ("mint", rd.MINT),
                      ("dim", rd.DIM), ("red", rd.RED)):
        cr = contrast(col, bg)
        print(f"contrast {name:5s} on bg: {cr:.1f}:1")
        if cr < 4.5:
            errors.append(f"low contrast {name}: {cr:.1f}")

    # 4. static screenshot sizes and palette
    for f, expect in (("screenshot-card.png", "mint"), ("screenshot-trace.png", "mint"),
                      ("screenshot-failure.png", "red"), ("before-after.png", "mint")):
        im = Image.open(os.path.join(rd.ASSETS, f)).convert("RGB")
        cols = set(c for _n, c in (im.getcolors(maxcolors=1 << 20) or []))
        if expect == "mint" and not any(abs(c[0] - 96) < 14 and abs(c[1] - 237) < 16 for c in cols):
            errors.append(f"{f}: mint pixels missing")
        if expect == "red" and not any(abs(c[0] - 255) < 14 and abs(c[1] - 107) < 16 for c in cols):
            errors.append(f"{f}: red pixels missing")
        print(f"{f}: {im.size[0]}x{im.size[1]} colors={len(cols)}")

    if errors:
        print("\nFAIL")
        for e in errors:
            print(" -", e)
        return 1
    print("\nAll asset checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
