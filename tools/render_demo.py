#!/usr/bin/env python3
"""Render the agent-eyes terminal demo GIF and static screenshots.

Deterministic: every frame is drawn from fixtures in tests/fixtures/cards and from
extract.py's own render_card()/render_trace() output (color=True), parsed as ANSI.
Timings shown are ILLUSTRATIVE fixture values, not live measurements. The GIF is
labelled "simulated demo" in the final frame.

Usage:
  python3 tools/render_demo.py                 # writes assets/demo.gif + screenshots
  python3 tools/render_demo.py --demo-only
Requires Pillow (dev-only; the tool itself never imports Pillow).
"""
import json
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import extract  # noqa: E402

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

ASSETS = os.path.join(ROOT, "assets")
FIX = os.path.join(ROOT, "tests", "fixtures", "cards")

BG = (12, 25, 36)        # #0c192b deep navy content
BG_OUTER = (8, 16, 26)
BAR = (20, 45, 67)       # #142d43
TEXT = (229, 245, 255)   # #e5f5ff
CYAN = (128, 186, 255)   # #80baff
MINT = (96, 237, 205)    # #60edcd
DIM = (138, 188, 228)    # #8abce4
RED = (255, 107, 129)
PROMPT = (96, 237, 205)

FONT_REG = os.path.expanduser("~/.local/share/fonts/JetBrainsMonoNerdFont-Regular.ttf")
FONT_BOLD = os.path.expanduser("~/.local/share/fonts/JetBrainsMonoNerdFont-Bold.ttf")
FALLBACKS = ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"]

ANSI_RE = re.compile(r"\x1b\[([0-9;]*)m")
EMOJI_RE = re.compile("[\U0001F000-\U0001FFFF\uFE0F\u200D\u2B50\u2B06-\u2B07\u2764]")


def _font(paths, size):
    for p in paths:
        if p and os.path.isfile(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def parse_ansi(line):
    """ANSI SGR -> [(text, fg_rgb_or_None, bold_bool)]."""
    style = {"fg": None, "bold": False}
    out = []
    pos = 0
    for m in ANSI_RE.finditer(line):
        if m.start() > pos:
            out.append((line[pos:m.start()], style["fg"], style["bold"]))
        codes = m.group(1).split(";") if m.group(1) else ["0"]
        i = 0
        while i < len(codes):
            c = codes[i]
            if c == "0":
                style = {"fg": None, "bold": False}
            elif c == "1":
                style["bold"] = True
            elif c == "38" and i + 4 < len(codes) + 1 and i + 1 < len(codes) and codes[i + 1] == "2":
                try:
                    style["fg"] = (int(codes[i + 2]), int(codes[i + 3]), int(codes[i + 4]))
                except (ValueError, IndexError):
                    pass
                i += 4
            i += 1
        pos = m.end()
    if pos < len(line):
        out.append((line[pos:], style["fg"], style["bold"]))
    return out


class Terminal:
    def __init__(self, width=1040, height=640, cols=104, rows=27, font_size=15):
        self.width, self.height = width, height
        self.cols, self.rows = cols, rows
        self.font = _font([FONT_REG] + FALLBACKS, font_size)
        self.bold = _font([FONT_BOLD] + FALLBACKS, font_size)
        self.pad_x = 22
        self.bar_h = 34
        self.top = self.bar_h + 14
        self.line_h = 21
        self.char_w = self.font.getlength("M")

    def render(self, lines, footer=None, title="agent-eyes  ·  bash"):
        """lines: list of ANSI or plain strings. Returns PIL RGB image."""
        img = Image.new("RGB", (self.width, self.height), BG_OUTER)
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([0, 0, self.width - 1, self.height - 1], radius=14, fill=BG)
        d.rounded_rectangle([0, 0, self.width - 1, self.bar_h], radius=14, fill=BAR)
        d.rectangle([0, self.bar_h - 14, self.width - 1, self.bar_h], fill=BAR)
        for i, c in enumerate(((255, 107, 129), (255, 200, 97), (96, 237, 205))):
            cx = 20 + i * 20
            d.ellipse([cx, 11, cx + 11, 22], fill=tuple(int(v * 0.75) for v in c))
        d.text((92, 9), title, font=self.font, fill=DIM)
        y = self.top
        for ln in lines:
            x = self.pad_x
            for seg, fg, bold in parse_ansi(ln):
                seg = EMOJI_RE.sub("", seg)
                if not seg:
                    continue
                use_bold = bold and self.bold is not None
                f = self.bold if bold else self.font
                d.text((x, y), seg, font=f, fill=fg or TEXT, anchor="la")
                x += self.char_w * len(seg)
            y += self.line_h
            if y > self.height - 18:
                break
        if footer:
            d.text((self.width - 22, self.height - 16), footer, font=self.font, fill=DIM, anchor="rs")
        return img


def fixture(name):
    with open(os.path.join(FIX, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def prompt_line(cmd):
    return "  \x1b[38;2;96;237;205m$\x1b[0m " + cmd


def type_frames(cmd, n, prefix_lines):
    """Yield terminal line lists for typing cmd in n steps."""
    for i in range(n + 1):
        shown = cmd[: max(0, int(round(len(cmd) * i / n)))]
        yield prefix_lines + [prompt_line(shown)]


def ansi_trace_ok(color=True):
    return "\x1b[38;2;96;237;205mSuccess\x1b[0m", "\x1b[38;2;255;107;129mFailed\x1b[0m"


def _syndication_example(post):
    # This fallback does not supply repost or view counts.
    return dict(post, source_method="syndication",
                metrics=dict(post["metrics"], shares=None, views=None))


def ui_frames():
    """Build the timeline as (image_lines, duration_seconds) pairs, in order."""
    frames = []
    X = fixture("x")
    YT = fixture("youtube")
    X_URL = "https://x.com/trending_repos/status/2137156988572197079"
    YT_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    cmd1 = f"python3 extract.py {X_URL} --card --trace"
    cmd2 = f"python3 extract.py {X_URL} --pretty | head -n 11"
    cmd3 = f"python3 extract.py {YT_URL} --card"

    live = [
        {"name": "fxtwitter", "ok": False, "category": "http-404", "ms": 420.0},
        {"name": "vxtwitter", "ok": False, "category": "transport", "ms": 610.0},
        {"name": "syndication", "ok": True, "category": "ok", "ms": 380.0},
    ]
    trace_tree = extract.render_trace("X / Twitter", live, 1410, color=True, unicode_ok=True).splitlines()
    card_x = extract.render_card(_syndication_example(X), elapsed_ms=1410, width=92, color=True).splitlines()

    # Scene 1: type command 1 (1.5 s over 15 steps = 0.1 s per step)
    for lines in type_frames(cmd1, 15, []):
        frames.append((lines, 0.10))
    frames.append(([prompt_line(cmd1)], 0.30))

    # live trace lines appear one by one
    base = [prompt_line(cmd1)]
    for rec in live:
        base = base + [extract._fmt_trace_record("X / Twitter", rec, color=True)]
        frames.append((list(base), 0.45))

    # final trace tree + card
    frames.append((base + trace_tree, 0.9))
    frames.append(([prompt_line(cmd1)] + card_x, 2.6))

    # Scene 2: JSON snippet (clears screen)
    for lines in type_frames(cmd2, 12, []):
        frames.append((lines, 0.09))
    pretty = json.dumps(X, indent=2, ensure_ascii=False).splitlines()[:11]
    json_block = []
    for ln in pretty:
        if len(ln) > 96:
            ln = ln[:95] + "…"
        colored = re.sub(r'^(\s*)"([^"]+)":',
                         lambda m: m.group(1) + "\x1b[38;2;128;186;255m\"" + m.group(2) + "\":\x1b[0m", ln)
        colored = re.sub(r'(?<![\w"])(-?\d[\d.]*)(,?)$',
                         lambda m: "\x1b[38;2;96;237;205m" + m.group(1) + "\x1b[0m" + m.group(2), colored)
        colored = colored.replace("true", "\x1b[38;2;96;237;205mtrue\x1b[0m").replace("null", "\x1b[38;2;96;237;205mnull\x1b[0m")
        json_block.append("  " + colored)
    json_block.append("  \x1b[38;2;138;188;228m…\x1b[0m")
    frames.append(([prompt_line(cmd2)] + json_block, 2.0))

    # Scene 3: YouTube card
    card_yt = extract.render_card(YT, elapsed_ms=1040, width=92, color=True, max_text_lines=4).splitlines()
    for lines in type_frames(cmd3, 11, []):
        frames.append((lines, 0.09))
    frames.append(([prompt_line(cmd3)] + card_yt, 2.4))
    frames.append(([prompt_line(cmd3)] + card_yt, 1.6))
    return frames


def shared_palette(images, colors=128):
    """Build one palette from frames spread across the whole timeline so every scene
    contributes its colours (typing, trace, card, json)."""
    w, h = images[0].size
    n = min(len(images), 8)
    idx = sorted({min(len(images) - 1, int(i * (len(images) - 1) / max(1, n - 1))) for i in range(n)})
    montage = Image.new("RGB", (w, h * len(idx)))
    for j, i in enumerate(idx):
        montage.paste(images[i], (0, j * h))
    return montage.quantize(colors=colors, method=Image.Quantize.MEDIANCUT)


def render_gif():
    frames = ui_frames()
    term = Terminal()
    imgs = []
    durations = []
    for lines, dur in frames:
        imgs.append(term.render(lines, footer="simulated demo · illustrative timings"))
        durations.append(int(round(dur * 1000)))
    pal = shared_palette(imgs)
    pframes = [im.quantize(palette=pal, dither=Image.Dither.NONE) for im in imgs]
    out = os.path.join(ASSETS, "demo.gif")
    pframes[0].save(out, save_all=True, append_images=pframes[1:], duration=durations,
                    loop=0, optimize=True, disposal=2)
    print("wrote", out, os.path.getsize(out) // 1024, "KB,", len(pframes), "frames")
    # representative stills for inspection
    term.render(ui_frames()[-1][0], footer="simulated demo · deterministic fixtures · illustrative timings").save(
        os.path.join(ASSETS, "demo-final-frame.png"))
    return out


def render_screenshots():
    term = Terminal(width=860, height=390, cols=84, rows=15)
    X = fixture("x")
    card = extract.render_card(X, elapsed_ms=842, width=76, color=True).splitlines()
    img = term.render(["  " + card[0]] + card[1:], footer="example card · fixture data · illustrative timing")
    img.save(os.path.join(ASSETS, "screenshot-card.png"))
    print("wrote", os.path.join(ASSETS, "screenshot-card.png"))

    term2 = Terminal(width=860, height=300, cols=84, rows=11)
    recs = [
        {"name": "fxtwitter", "ok": False, "category": "http-404", "ms": 420.0},
        {"name": "vxtwitter", "ok": False, "category": "transport", "ms": 610.0},
        {"name": "syndication", "ok": True, "category": "ok", "ms": 380.0},
    ]
    tree = extract.render_trace("X / Twitter", recs, 1410, color=True, unicode_ok=True).splitlines()
    img2 = term2.render(tree, footer="example trace · fixture data · illustrative timings")
    img2.save(os.path.join(ASSETS, "screenshot-trace.png"))
    print("wrote", os.path.join(ASSETS, "screenshot-trace.png"))

    term3 = Terminal(width=860, height=300, cols=84, rows=11)
    fail = fixture("failure")
    fail = dict(fail)
    fail["reason"] = "all sources failed: arctic-shift http 500, old.reddit http 403, wayback http 404"
    cardf = extract.render_card(fail, elapsed_ms=9120, width=76, color=True).splitlines()
    img3 = term3.render(cardf, footer="example failure card · fixture data")
    img3.save(os.path.join(ASSETS, "screenshot-failure.png"))
    print("wrote", os.path.join(ASSETS, "screenshot-failure.png"))


def render_before_after():
    """Two-panel comparison: raw JSON only (v0.1) vs --card --trace (now)."""
    X = fixture("x")
    X_URL = "https://x.com/trending_repos/status/2137156988572197079"
    left = Terminal(width=720, height=452, cols=84, rows=17)
    raw = json.dumps(_syndication_example(X), ensure_ascii=False)
    chunks = [raw[i:i + 70] for i in range(0, min(len(raw), 70 * 12), 70)]
    before = ["  \x1b[38;2;96;237;205m$\x1b[0m python3 extract.py " + X_URL[:45] + "…"]
    before += ["  \x1b[38;2;138;188;228m" + c + "\x1b[0m" for c in chunks]
    before.append("  \x1b[38;2;138;188;228m… one long unreadable line\x1b[0m")
    img_l = left.render(before, footer="before · v0.1 · JSON only", title="before · raw JSON output")

    right = Terminal(width=720, height=452, cols=84, rows=17)
    recs = [
        {"name": "fxtwitter", "ok": False, "category": "http-404", "ms": 420.0},
        {"name": "vxtwitter", "ok": False, "category": "transport", "ms": 610.0},
        {"name": "syndication", "ok": True, "category": "ok", "ms": 380.0},
    ]
    after = ["  \x1b[38;2;96;237;205m$\x1b[0m python3 extract.py …URL… --card --trace"]
    after += [ln for ln in extract.render_trace("X / Twitter", recs, 1410, color=True, unicode_ok=True).splitlines() if ln.strip()]
    after += extract.render_card(_syndication_example(X), elapsed_ms=1410, width=76, color=True, max_text_lines=2).splitlines()
    img_r = right.render(after, footer="after · --card --trace", title="after · human card + trace")

    canvas = Image.new("RGB", (1480, 476), BG_OUTER)
    canvas.paste(img_l, (14, 12))
    canvas.paste(img_r, (746, 12))
    out = os.path.join(ASSETS, "before-after.png")
    canvas.save(out)
    print("wrote", out)


if __name__ == "__main__":
    os.makedirs(ASSETS, exist_ok=True)
    if "--demo-only" not in sys.argv:
        render_screenshots()
        render_before_after()
    render_gif()
