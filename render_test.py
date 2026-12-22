#!/usr/bin/env python3
"""Golden-image test of the built font.

HarfBuzz shapes a fixed corpus and Pillow fills the outlines of the built OTF,
so the image does not depend on a browser or system fonts. It is compared
pixel for pixel with tests/golden.png. After an intended change, run
`build_full_set.py --update-golden` and look at the new image before
committing it.
"""
import os

import uharfbuzz as hb
from fontTools.pens.recordingPen import RecordingPen
from fontTools.ttLib import TTFont
from PIL import Image, ImageChops, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
GOLDEN = os.path.join(HERE, "tests", "golden.png")
ACTUAL = os.path.join(HERE, "build", "render_actual.png")
DIFF = os.path.join(HERE, "build", "render_diff.png")

SCALE = 0.064                 # pixels per font unit (1000 upm -> 64 px)
ASCENT, DESCENT = 1100, 100   # row box in font units, a little over the ink
MARGIN = 10                   # pixels
PER_ROW = 13                  # corpus items per row


def corpus(spellings, extra=()):
    """Rows of (text, flat) items; spellings = one X-SAMPA spelling per sound,
    extra = further blocks to show (one per join drawing)."""
    groups = [
        [(s + "p", False) for s in spellings],       # every sound on top
        [("p" + s, False) for s in spellings],       # every sound below
        [(s, True) for s in spellings],              # every sound on its own
        # clusters, their exceptions, and the z variants
        [(s, False) for s in ("ll", "lr\\", "r\\l", "r\\r\\", "ww", "jj", "ss",
                              "pl", "pr\\", "pw", "pj", "ps",
                              "r\\m", "lv", "mz", "r\\z", "lz", "pz", "sz", "zz", "s@", "w@", "j@", "Nk")],
        # nulls and odd tails
        [(s, False) for s in ("~k", "k~", "@~", "~~", "k", "@", "k@t", "k@@")],
        [(s, False) for s in "0123456789.,?!-:"] + [("k@'", False)],
        [(s, False) for s in extra],
    ]
    for group in groups:
        for i in range(0, len(group), PER_ROW):
            yield group[i:i + PER_ROW]


def render(otf_path, spellings, extra=()):
    """-> (grayscale image, names of the glyphs drawn)."""
    order = TTFont(otf_path).getGlyphOrder()
    glyphs = TTFont(otf_path).getGlyphSet()
    with open(otf_path, "rb") as fh:
        font = hb.Font(hb.Face(fh.read()))

    def contours(name):
        pen = RecordingPen()
        glyphs[name].draw(pen)
        out = []
        for op, args in pen.value:
            if op == "moveTo":
                out.append([args[0]])
            elif op == "lineTo":
                out[-1].append(args[0])
            else:
                assert op in ("closePath", "endPath"), f"{name}: unexpected {op}"
        return out

    rows = list(corpus(spellings, extra))
    row_h = round((ASCENT + DESCENT) * SCALE)
    placed, used, width = [], set(), 0
    for r, row in enumerate(rows):
        x = 0
        baseline = MARGIN + r * row_h + ASCENT * SCALE
        for text, flat in row:
            buf = hb.Buffer()
            buf.add_str(text)
            buf.guess_segment_properties()
            hb.shape(font, buf, {"liga": False, "flat": True} if flat else {})
            for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
                name = order[info.codepoint]
                rings = [[(MARGIN + (x + pos.x_offset + px) * SCALE,
                           baseline - (pos.y_offset + py) * SCALE)
                          for px, py in ring] for ring in contours(name)]
                if rings:
                    placed.append(rings)
                    used.add(name)
                x += pos.x_advance
            x += 300                                  # gap between items
        width = max(width, x)

    size = (round(width * SCALE) + 2 * MARGIN, len(rows) * row_h + 2 * MARGIN)
    canvas = Image.new("1", size, 0)
    for rings in placed:
        # even-odd fill per glyph (holes), OR-ed onto the canvas (stacking)
        glyph = Image.new("1", size, 0)
        for ring in rings:
            mask = Image.new("1", size, 0)
            ImageDraw.Draw(mask).polygon(ring, fill=1)
            glyph = ImageChops.logical_xor(glyph, mask)
        canvas = ImageChops.logical_or(canvas, glyph)
    return ImageChops.invert(canvas.convert("L")), used


def check(otf_path, spellings, extra=(), update=False):
    image, used = render(otf_path, spellings, extra)

    tt = TTFont(otf_path)
    glyphs = tt.getGlyphSet()

    def has_ink(name):
        pen = RecordingPen()
        glyphs[name].draw(pen)
        return bool(pen.value)

    missing = sorted(n for n in tt.getGlyphOrder() if has_ink(n) and n not in used)
    assert not missing, f"render corpus does not show these glyphs: {missing}"

    if update:
        os.makedirs(os.path.dirname(GOLDEN), exist_ok=True)
        image.save(GOLDEN)
        print(f"  wrote {GOLDEN} {image.size}: look at it before committing")
        return
    assert os.path.exists(GOLDEN), \
        f"{GOLDEN} is missing; create it with --update-golden"
    golden = Image.open(GOLDEN).convert("L")
    if golden.size == image.size and not ImageChops.difference(golden, image).getbbox():
        print(f"  render matches {GOLDEN} ({len(used)} glyphs)")
        return

    # diff image: unchanged ink grey, changed pixels red
    size = (max(golden.width, image.width), max(golden.height, image.height))

    def pad(img):
        out = Image.new("L", size, 255)
        out.paste(img, (0, 0))
        return out

    old, new = pad(golden), pad(image)
    changed = ImageChops.difference(old, new).point(lambda v: 255 if v else 0)
    diff = new.point(lambda v: 160 if v < 128 else 255).convert("RGB")
    diff.paste((220, 0, 0), mask=changed)
    diff.save(DIFF)
    image.save(ACTUAL)
    raise AssertionError(
        f"render differs from {GOLDEN} (size {golden.size} -> {image.size}); "
        f"see {DIFF} and {ACTUAL}. Intended? Run with --update-golden.")
