#!/usr/bin/env python3
"""DALI install banner: a cute retrieval-augmented panda robot scientist with a Dali moustache.

Usage:
    python3 banner.py                 # print to terminal (truecolor ANSI)
    NO_COLOR=1 python3 banner.py      # plain text info only
    python3 banner.py --png out.png   # render a preview image (needs Pillow)

The values on the right come from environment variables (set by install.sh), else from
.dali/install.json (found from the current directory upwards), e.g.
    DALI_VERSION="0.3.1 · 84af276" DALI_SKILLS=19 python3 banner.py
DALI_MEMBRANE_OK=0 turns the membrane dot red (self-test failed).
Standard library only; Pillow is imported only for --png.
"""
import math
import os
import shutil
import sys

# ── palette ────────────────────────────────────────────────────────────────
VIOLET = (139, 92, 246)
PINK = (236, 72, 153)
CYAN = (34, 211, 238)
TEAL = (45, 212, 191)
GOLD = (251, 191, 36)
CREAM = (254, 243, 199)
DOC = (147, 197, 253)
TEXT = (203, 213, 225)
MUTED = (113, 128, 150)
GREEN = (74, 222, 128)
RED = (248, 113, 113)
FRAME = (71, 85, 105)
BG = (13, 17, 28)


def lerp(a, b, t):
    t = max(0.0, min(1.0, t))
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def cell(ch=" ", fg=None, bold=False, bg=None):
    return (ch, fg, bold, bg)


BLANK = cell()

# ── the panda robot scientist (pixel art, 2 pixels per terminal row) ───────
SPRITE = [
    "................GG..................",
    "...............GggG.................",
    "................GG..................",
    "................ss..................",
    "................ss..................",
    "......EEEE..............EEEE........",
    ".....EEEEEE..hhhhhhhh..EEEEEE.......",
    "....EEEeeeEhhhhhhhhhhhhEeeeEEE......",
    "....EEEeehhhhhhhhhhhhhhhheeEEE......",
    ".....EEehhhhhhhhhhhhhhhhhheEE.......",
    "......EhhhhhhhhhhhhhhhhhhhhE........",
    ".......hhhhhhhhhhhhhhhhhhhh.........",
    "..MM..hhhhhhhhhhhhhhhhhhhhhh..MM....",
    ".M....hhhhBBBBBhhhhBBBBBhhhh....M...",
    ".M....hhhBBBwCBhhhhBBwCBBhhh....M...",
    ".M....shhBBBCCBhhhhBBCCBBhhs....M...",
    "..M...shhBBBBBBhhhhBBBBBBhhs...M....",
    "...M..shPPBBBhhhNNhhhBBBPPhs..M.....",
    "....MMMMMhhhhMMMMMMMMhhhhMMMMM......",
    ".......ssMMMMhMMhhMMhMMMMss.........",
    "........sshhhhhhkkhhhhhhss..........",
    ".........sshhhhhhhhhhhhss...........",
    "...........sshhhhhhhhss.............",
    ".............ssssssss........yyy....",
    ".............ssssssss........y.y....",
    "..........lLLLLLVVLLLLLl.....y.y....",
    "........lLLLLLLkVVkLLLLLLl..y...y...",
    ".......EELLLLLLkVVkLLLLLLEEy..*..y..",
    ".......EELLLLLLkVVkLLLLLLEEyTTTTTy..",
    ".......EELLLLLLkVVkLLLLLLEEyTTTTTy..",
    ".......EELLLLLLkVVkLLLLLLEE.yyyyy...",
    ".......EELLLLLLLVVLLLLLLLEE.........",
]

SPRITE_COLORS = {
    "G": GOLD, "g": CREAM,                         # antenna orb
    "h": (245, 247, 250), "s": (190, 198, 214),    # white fur + shade
    "E": (34, 34, 44), "e": (91, 70, 140),         # black ears / arms, inner ear
    "B": (34, 34, 44),                             # eye patches
    "C": CYAN, "w": (240, 253, 255),               # glowing robot eyes + sparkle
    "N": (34, 34, 44),                             # nose
    "M": (120, 78, 48),                            # waxed Dali moustache
    "P": (244, 114, 182),                          # blush
    "V": VIOLET,                                   # tie
    "L": (236, 240, 247), "l": (176, 188, 208), "k": (148, 163, 184),  # lab coat
    "y": (125, 211, 252), "T": TEAL, "*": GOLD,    # flask
}

# documents streaming in from the left (retrieval)
DOCS = [
    "             ",
    "             ",
    "             ",
    "             ",
    "             ",
    "┌───┐        ",
    "│≡≡≡├─┐      ",
    "│≡≡≡│≡├─┐ · ·",
    "└┬──┘≡│≡│ · ›",
    " └┬───┘≡│    ",
    "  └─────┘    ",
]


def sprite_rows():
    w = max(len(r) for r in SPRITE)
    px = [r.ljust(w, ".") for r in SPRITE]
    if len(px) % 2:
        px.append("." * w)
    rows = []
    for r in range(0, len(px), 2):
        row = []
        for c in range(w):
            top = SPRITE_COLORS.get(px[r][c])
            bot = SPRITE_COLORS.get(px[r + 1][c])
            if top and bot:
                row.append(cell("▀", top, False, bot))
            elif top:
                row.append(cell("▀", top))
            elif bot:
                row.append(cell("▄", bot))
            else:
                row.append(BLANK)
        rows.append(row)
    return rows


def doc_cell(ch):
    if ch == " ":
        return BLANK
    if ch in "·›":
        return cell(ch, CYAN, True)
    if ch == "≡":
        return cell(ch, DOC)
    return cell(ch, lerp(DOC, VIOLET, 0.35))


def art_rows():
    width = len(DOCS[0])
    rows = []
    for i, srow in enumerate(sprite_rows()):
        docs = (DOCS[i] if i < len(DOCS) else "").ljust(width)
        rows.append([doc_cell(ch) for ch in docs] + [BLANK] + srow)
    return rows


# ── particle collision strip ───────────────────────────────────────────────
BRAILLE = {(0, 0): 0x01, (0, 1): 0x02, (0, 2): 0x04, (1, 0): 0x08,
           (1, 1): 0x10, (1, 2): 0x20, (0, 3): 0x40, (1, 3): 0x80}

# (start angle°, curvature, curvature growth, length, colour)
TRACKS = [
    (3, 0.006, 0, 200, CYAN),
    (-5, -0.009, 0, 200, VIOLET),
    (177, -0.007, 0, 200, PINK),
    (184, 0.010, 0, 200, TEAL),
    (16, 0.016, 0, 150, lerp(VIOLET, CYAN, 0.5)),
    (-18, -0.018, 0, 140, lerp(PINK, VIOLET, 0.4)),
    (163, -0.020, 0, 140, lerp(CYAN, TEAL, 0.5)),
    (199, 0.015, 0, 150, lerp(VIOLET, PINK, 0.5)),
]


def collision_strip(ncols, nrows=7):
    W, H = ncols * 2, nrows * 4
    cx, cy = W / 2, H / 2
    maxd = math.hypot(cx, cy)
    dots = {}

    def put(x, y, rgb, pri):
        xi, yi = int(round(x)), int(round(y))
        if 0 <= xi < W and 0 <= yi < H:
            if (xi, yi) not in dots or dots[(xi, yi)][0] <= pri:
                dots[(xi, yi)] = (pri, rgb)

    for x in range(0, W, 3):                       # beam line
        put(x, cy, FRAME, 0)
    for ang, k, dk, length, rgb in TRACKS:
        x, y, th = cx, cy, math.radians(ang)
        for step in range(int(length / 0.5)):
            x += math.cos(th) * 0.5
            y -= math.sin(th) * 0.5
            th += k * 0.5
            k += math.copysign(dk, k) * 0.5
            if not (0 <= x < W and 0 <= y < H):
                break
            if step > 8:
                fade = math.hypot(x - cx, y - cy) / maxd
                put(x, y, lerp(rgb, FRAME, fade * 0.9), 2)

    grid = []
    for r in range(nrows):
        row = []
        for c in range(ncols):
            bits, best = 0, (-1, None)
            for (dx, dy), b in BRAILLE.items():
                d = dots.get((c * 2 + dx, r * 4 + dy))
                if d:
                    bits |= b
                    best = max(best, d, key=lambda t: t[0])
            row.append(cell(chr(0x2800 + bits), best[1]) if bits else BLANK)
        grid.append(row)
    grid[nrows // 2][ncols // 2] = cell("✸", GOLD, True)
    return grid


# ── wordmark & info panel ──────────────────────────────────────────────────
WORDMARK = [
    "█▀▀▄  ▄▀▀▄  █     █",
    "█  █  █▄▄█  █     █",
    "█▄▄▀  █  █  █▄▄▄  █",
]


def _install_json():
    """.dali/install.json written by install.sh (searched from the cwd upwards)."""
    import json
    d = os.path.abspath(os.getcwd())
    for _ in range(8):
        f = os.path.join(d, ".dali", "install.json")
        if os.path.isfile(f):
            try:
                with open(f) as fh:
                    return json.load(fh)
            except (OSError, ValueError):
                return {}
        up = os.path.dirname(d)
        if up == d:
            break
        d = up
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "install.json")
    try:
        with open(here) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _from_json():
    j = _install_json()
    if not j:
        return {}
    ws = j.get("workspace", "-")
    if len(ws) > 30:
        ws = "\u2026/" + "/".join(ws.rstrip("/").split("/")[-3:])
    st = j.get("selftest", "not run")
    return {
        "DALI_VERSION": "%s \u00b7 %s" % (j.get("version", "dev"), j.get("sha", "")),
        "DALI_IDE": "%s  (scope: %s)" % (j.get("ide", "-"), j.get("scope", "-")),
        "DALI_WORKSPACE": ws,
        "DALI_SKILLS": str(j.get("skills", "-")),
        "DALI_AGENTS": ", ".join(j.get("agents", [])) or "none",
        "DALI_MEMBRANE": "self-test " + st,
        "DALI_MEMBRANE_OK": "1" if _all_passed(st) or st.startswith("skipped") else "0",
        "DALI_INDEXER": j.get("indexer", ".dali/bin/index_code.py"),
    }


def _all_passed(st):
    import re
    m = re.match(r"(\d+)/(\d+) passed", st or "")
    return bool(m) and m.group(1) == m.group(2)


_JSON = None


def env(key, default):
    """Environment first (set by install.sh), then .dali/install.json, then the default."""
    global _JSON
    if key in os.environ:
        return os.environ[key]
    if _JSON is None:
        _JSON = _from_json()
    return _JSON.get(key, default)


def info_rows():
    return [
        ("version", env("DALI_VERSION", "dev")),
        ("ide", env("DALI_IDE", "-")),
        ("workspace", env("DALI_WORKSPACE", "-")),
        ("skills", env("DALI_SKILLS", "-")),
        ("agents", env("DALI_AGENTS", "-")),
        ("membrane", env("DALI_MEMBRANE", "not run")),
        ("indexer", env("DALI_INDEXER", ".dali/bin/index_code.py")),
    ]


def membrane_ok():
    return env("DALI_MEMBRANE_OK", "1") not in ("0", "false", "no")


def wrap(s, width):
    out, cur = [], ""
    for word in s.split(" "):
        if cur and len(cur) + 1 + len(word) > width:
            out.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}" if cur else word
    return out + [cur]


def text(s, rgb, bold=False):
    return [cell(ch, rgb, bold) for ch in s]


def panel_rows(membrane_ok=True):
    p = [[]]
    for i, line in enumerate(WORDMARK):
        w = len(line)
        row = [cell(ch, lerp(VIOLET, CYAN, j / (w - 1)), True) if ch != " " else BLANK
               for j, ch in enumerate(line)]
        if i == 2:
            row += text("   agent harness", MUTED)
        p.append(row)
    p.append(text("retrieval-augmented scientist", lerp(PINK, VIOLET, 0.3)))
    p.append([])
    if membrane_ok:
        p.append(text("✔ ", GREEN, True) + text("installed successfully", TEXT, True))
    else:
        p.append(text("! ", RED, True) + text("installed, but the membrane self-test failed", TEXT, True))
    p.append(text("─" * 42, FRAME))
    for k, v in info_rows():
        dot = lerp(VIOLET, CYAN, 0.5)
        if k == "membrane":
            dot = GREEN if membrane_ok else RED
        lines = wrap(v, 30)
        p.append(text("● ", dot) + text(f"{k:<10}", MUTED) + text(lines[0], TEXT))
        for more in lines[1:]:
            p.append(text(" " * 12 + more, TEXT))
    return p


def build_grid(membrane_ok=True):
    art = art_rows()
    panel = panel_rows(membrane_ok)
    art_w = max(len(r) for r in art)
    height = max(len(art), len(panel))
    art_top = (height - len(art)) // 2
    rows = []
    for r in range(height):
        a = art[r - art_top] if 0 <= r - art_top < len(art) else []
        a = a + [BLANK] * (art_w - len(a))
        rows.append(a + [BLANK] * 3 + (panel[r] if r < len(panel) else []))
    content_w = max(len(r) for r in rows)
    rows.append([])
    rows += collision_strip(content_w)
    width = content_w + 2
    f = lambda ch: cell(ch, FRAME)
    framed = [[f("╭")] + [f("─")] * width + [f("╮")]]
    for row in [[]] + rows + [[]]:
        body = row + [BLANK] * (width - 2 - len(row))
        framed.append([f("│"), BLANK] + body + [BLANK, f("│")])
    framed.append([f("╰")] + [f("─")] * width + [f("╯")])
    return framed


def grid_width(grid):
    return max(len(r) for r in grid)


def to_ansi(grid, color=True):
    out = []
    for row in grid:
        s, last = [], None
        for ch, fg, bold, bg in row:
            if color:
                key = (fg, bold, bg)
                if key != last:
                    s.append("\x1b[0m")
                    if bold:
                        s.append("\x1b[1m")
                    if fg:
                        s.append("\x1b[38;2;%d;%d;%dm" % fg)
                    if bg:
                        s.append("\x1b[48;2;%d;%d;%dm" % bg)
                    last = key
            s.append(ch)
        if color:
            s.append("\x1b[0m")
        out.append("".join(s).rstrip())
    return "\n".join(out)


def plain_text(membrane_ok=True):
    """No-colour fallback: the art needs colour, so print just the info."""
    head = "DALI agent harness: installed successfully" if membrane_ok else \
        "DALI agent harness: installed, but the membrane self-test FAILED"
    lines = [head, ""]
    for k, v in info_rows():
        lines.append(f"  {k:<10} {v}")
    return "\n".join(lines)


def _font(bold):
    from PIL import ImageFont
    for d in ("/usr/share/fonts/truetype/dejavu/", "/usr/share/fonts/dejavu-sans-mono-fonts/",
              "/usr/share/fonts/dejavu/", "/Library/Fonts/", "/System/Library/Fonts/Supplemental/"):
        p = d + ("DejaVuSansMono-Bold.ttf" if bold else "DejaVuSansMono.ttf")
        if os.path.exists(p):
            return ImageFont.truetype(p, 22)
    return ImageFont.load_default()


def to_png(grid, path):
    from PIL import Image, ImageDraw
    reg, bld = _font(False), _font(True)
    size = 22
    cw = int(reg.getlength("M"))
    lh = int(size * 1.22)
    pad = 28
    W = grid_width(grid) * cw + pad * 2
    H = len(grid) * lh + pad * 2
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    for y, row in enumerate(grid):
        for x, (ch, fg, bold, bg) in enumerate(row):
            px, py = pad + x * cw, pad + y * lh
            if bg:
                d.rectangle([px, py, px + cw - 1, py + lh - 1], fill=bg)
            if ch == " ":
                continue
            col = fg or TEXT
            if ch == "█":
                d.rectangle([px, py, px + cw - 1, py + lh - 1], fill=col)
            elif ch == "▀":
                d.rectangle([px, py, px + cw - 1, py + lh // 2 - 1], fill=col)
            elif ch == "▄":
                d.rectangle([px, py + lh // 2, px + cw - 1, py + lh - 1], fill=col)
            elif 0x2800 < ord(ch) <= 0x28FF:
                bits = ord(ch) - 0x2800
                r_ = max(1.5, cw / 6)
                for (bx, by), b in BRAILLE.items():
                    if bits & b:
                        cx = px + (bx * 2 + 1) * cw / 4
                        cy = py + (by * 2 + 1) * lh / 8
                        d.ellipse([cx - r_, cy - r_, cx + r_, cy + r_], fill=col)
            else:
                d.text((px, py), ch, font=bld if bold else reg, fill=col)
    img.save(path)


def use_color():
    if os.environ.get("NO_COLOR"):
        return False
    return bool(sys.stdout.isatty() or os.environ.get("FORCE_COLOR"))


def main():
    ok = membrane_ok()
    grid = build_grid(ok)
    if "--png" in sys.argv:
        to_png(grid, sys.argv[sys.argv.index("--png") + 1])
        return
    enc = (getattr(sys.stdout, "encoding", "") or "").lower()
    cols = shutil.get_terminal_size((80, 24)).columns
    fits = cols >= grid_width(grid) or os.environ.get("FORCE_COLOR")
    if use_color() and fits and "utf" in enc:
        print(to_ansi(grid))
    else:
        print(plain_text(ok))


if __name__ == "__main__":
    main()
