#!/usr/bin/env python3
# Parts of this script (the rail rules and tuck_under_rail) are derived from the
# Avatarian toolkit, Copyright (c) 2026 TechFilmer, MIT License; see LICENSE.
"""Build the FULL-SET zero-advance Avatarian font, then test it.

One input path: ASCII input = X-SAMPA input; IPA
codepoints are the other spelling set. All 39 sounds (24 consonants + 15
vowels) become top+bottom block glyphs:
  - input glyphs:  empty zero-advance glyphs on every spelling character
                   (ig_*), consumed by the ligature rules.
  - bottom glyph:  PUA-only (U+E020+), normal advance.
  - top glyph:     PUA-only (U+E060+), zero advance, lifted.
  - GSUB liga:     spelling sequences pair positionally (1st=top, 2nd=bot);
                   multi-char spellings (tS, dZ, r\, tʃ, ...) win over splits.
                   The null (∅/~) is a full token: both slots draw a cup, short beside a
                   consonant and tall beside a vowel. Odd tails get that cup appended automatically.
                   Stress/length (ˈ ː ") pass through invisibly.
  - contextual:    after a top VOWEL, null_v -> null_c (tall);
                   after a top CONSONANT, null_v stays short.
Output: build/Avatarian.otf, then shaping checks, a golden-image render test
(render_test.py).
"""
import datetime
import json
import os
import re
import subprocess
import sys

from shapely.geometry import box
from shapely.ops import unary_union
from ufoLib2 import Font
from ufoLib2.objects import Glyph, Contour, Point as UPoint
import ufo2ft
from fontTools.feaLib.builder import addOpenTypeFeaturesFromString

import build_font as bf
import render_test

SRC, OUT, SCALE, UPM = bf.SRC, bf.OUT, bf.SCALE, bf.UPM
BASELINE_SVG_Y, SIDE_BEARING = bf.BASELINE_SVG_Y, bf.SIDE_BEARING

# Vowels mirrored BY SLOT (wiki/Lua `flips`): the BOTTOM slot is drawn
# upside-down, the TOP slot stays normal. IPA set -> internal keys via MAPPING.
FLIPS_IPA = {"ɪ", "e", "æ", "ə", "ɑ", "aɪ", "ɔɪ"}
FLIPS_KEYS = {k for k, (ipa, _) in bf.MAPPING.items() if ipa in FLIPS_IPA}

# Vowels drawn BOTTOM-UP (wiki/Lua `DRAWN_BOTTOM_UP`, orientationOf returns
# "bottom" for the TOP slot): the TOP slot is mirrored, the BOTTOM stays
# normal — inverse of `flips`. IPA set {u, ɔ, ʊ} -> keys {U, O, u}.
BOTTOM_UP_IPA = {"u", "ɔ", "ʊ"}
BOTTOM_UP_KEYS = {k for k, (ipa, _) in bf.MAPPING.items() if ipa in BOTTOM_UP_IPA}

# 39 sound keys = MAPPING keys whose glyph file is a sound (not a digit/mark)
# marks (digits + punctuation) are plain glyphs, never paired: render.js
# draws them solo, one column wide, nine rows tall (.avatarian-mark).
SOUND_KEYS = [k for k in bf.MAPPING if k.isalpha() or k == "@"]
MARK_KEYS = [k for k in bf.MAPPING if k not in SOUND_KEYS]
# MAPPING lists the consonants first; the 15 vowels start at "a"
VOWELS = SOUND_KEYS[SOUND_KEYS.index("a"):]

# The null (∅) is a FULL token in the pairing table: spellings ∅ and ~. It is
# written in either slot, as on the wiki.
# Its BOTTOM glyph is the cup (null_v), promoted to tall null_c after a vowel
# top by the FORMS rule. Odd tails get the cup appended by the TAIL rule.
# mark source svg: lattice rows of 16 units, box (9 rows) bottom at y=154;
# sit that box on the baseline (font y=14) like a consonant's ink bottom.
MARK_BOX_BOTTOM_SVG = 154.0
MARK_BOTTOM = -35.0           # font y of that box bottom, measured on the wiki
MARK_GAP = 28                 # extra space the wiki leaves between block and mark
# the possessive is NOT a nine-row mark: the wiki (and its example images)
# put it in the TOP slot of the word's last block, ink-top on the consonant
# top line, empty slot beneath.
POSS_TOP = 966.0              # the consonant top line, as the wiki draws it
assert len(SOUND_KEYS) == 39, f"expected 39 sounds, got {len(SOUND_KEYS)}: {SOUND_KEYS}"

# Merged token table: ASCII input is X-SAMPA input; IPA codepoints are the
# other spelling set (one input path, no mode switching).
# X-SAMPA spelling per sound key; the IPA string joins when it differs.
# Most keys are their own spelling.
X_SAMPA = {k: k for k in SOUND_KEYS} | {
    "y": "j", "j": "dZ", "r": "r\\", "C": "tS", "a": "{", "o": "oU",
    "W": "aU", "Y": "aI", "Q": "OI",
}
NULL_KEY = "\u2205"                 # ∅ — the null sound
NULL_SPELLINGS = ["\u2205", "~"]    # ∅ and its X-SAMPA extension ~
SPELLINGS = {}
for _k in SOUND_KEYS:
    _ipa = bf.MAPPING[_k][0]
    SPELLINGS[_k] = list(dict.fromkeys((X_SAMPA[_k], _ipa)))
SPELLINGS[NULL_KEY] = list(NULL_SPELLINGS)
# Pasted IPA: the script g (U+0261) and the tie bar (U+0361) forms.
SPELLINGS["g"].append("\u0261")
for _k in SOUND_KEYS:
    _ipa = bf.MAPPING[_k][0]
    if len(_ipa) == 2:                # affricates and diphthongs
        SPELLINGS[_k].append("\u0361".join(_ipa))
# other codepoints that render like an ASCII mark (autocorrect forms)
MARK_ALIASES = {"'": [0x2019], "-": [0x2013, 0x2014]}
PAIR_KEYS = SOUND_KEYS + [NULL_KEY]   # pairing table: 39 sounds + the null
assert sum(len(v) for v in SPELLINGS.values()) == 68, "expected 68 spellings"
_sp_all = [s for v in SPELLINGS.values() for s in v]
assert len(set(_sp_all)) == 68, "spellings must be unique across sounds"

# Every glyph gets a PUA codepoint (U+E020+, MAPPING order); pua_map.json
# records the table. Since ASCII input now means empty input glyphs, the
# sound BOTTOM glyphs are PUA-only (their ASCII codepoints are taken by the
# ig_* input glyphs); marks keep the dual ASCII+PUA mapping. Top glyphs sit
# above that range (U+E060+) so the tables stay disjoint.
PUA_SOUND_BASE = 0xE020
PUA_OF = {k: PUA_SOUND_BASE + i for i, k in enumerate(bf.MAPPING)}
PUA_TOP_BASE = 0xE060   # top glyphs (direct PUA access), 39 -> U+E060..U+E086
LIFT = 441                # consonant-top lift (font units); between C-V and C-C
# In a block the wiki draws vowels (and the short null) from the flat
# *_flat.svg set: an 80-unit box beside the consonants' 100. A bottom-slot box
# ends where a consonant box ends; a top-slot box sits TOP_VOWEL_LIFT higher.
# Standalone (flat mode) keeps the square drawings.
VOWEL_BOX, CONSONANT_BOX = 80.0, 100.0
TOP_VOWEL_LIFT = 574
# The wiki stacks every block from its top, so under a vowel (20 units shorter
# than a consonant) the bottom vowel sits that much higher.
VV_LIFT = 140                 # (CONSONANT_BOX - VOWEL_BOX) * SCALE
# A vowel drawn on three of its four rows leaves the top one empty; the wiki
# pulls it up by that row (16 svg units) when it stands upright on top or
# mirrored below.
FOUR_ROW_IPA = {"ɪ", "e", "u", "ʊ", "ɑ", "aʊ", "ɔɪ"}
ROW = 16.0

# C-C cluster/variant forms: prebuilt outlines GSUB selects by context; typed
# text never reaches them directly (PUA-only, no ASCII map).
CLUSTER_KEYS = ["l", "r", "w", "y"]   # glyphs with a baked-stem cluster svg
PUA_CC_BASE = 0xE100      # new PUA range: bottom-oriented variant forms
RAILS = ["rail_top_l", "rail_top_r", "rail_bot_l", "rail_bot_r",
         "rail_bot_r_short", "rail_top_r_m", "rail_top_r_n"]
# Above these vowels the wiki draws /b/ and /s/ without their dot; the join
# takes its place.
NODOT_TOPS = ["b", "s"]
NODOT_VOWELS = ["A", "e", "I", "u", "U", "Q"]


def load_svg(svg_text):
    """svg text -> (rings, viewBox width)."""
    geom = bf.build_geometry(svg_text)
    rings = [bf.dedupe_ring(r) for r in (bf.geom_contours(geom) if geom else [])]
    vb = re.search(r'viewBox="([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)"',
                   svg_text)
    vbw = float(vb.group(3)) if vb else 100.0
    return rings, vbw


def load(fn):
    return load_svg(open(os.path.join(SRC, fn), encoding="utf-8").read())


def load_block_vowel(fn, flip, pull=0.0):
    """rings of the flat drawing: raised by pull, then mirrored in its box if
    flip (the order of the wiki's CSS transform), seated so the box bottom
    matches a consonant box's."""
    rings, vbw = load(fn.replace(".svg", "_flat.svg"))
    drop = CONSONANT_BOX - VOWEL_BOX

    def place(y):
        y -= pull
        return (VOWEL_BOX - y if flip else y) + drop
    return [[(x, place(y)) for x, y in ring] for ring in rings], vbw


def tuck_under_rail(svg_text, x):
    """Keep a glyph's strokes from poking out past a rail on column x (port of
    render.js tuckUnderRail; the wiki's *_t18 / *_t82 masks). A stroke ending
    in a corner of the rail is pulled back half a stroke; a point aimed into
    the rail is blunted just inside it."""
    n = r"(-?[\d.]+)"
    half_stroke, cut, inset = 4.5, 1, 3

    def fmt(v):
        return "%g" % round(v, 2)

    def back(ex, ey, px, py):
        dx, dy = ex - px, ey - py
        length = (dx * dx + dy * dy) ** 0.5
        if not dx or not length:          # lies along the rail
            return None
        return (fmt(ex - dx / length * half_stroke),
                fmt(ey - dy / length * half_stroke))

    def end(m):
        cmd, px, py, ey = m.groups()
        p = back(x, float(ey), float(px), float(py))
        return f'{cmd} {px} {py} L {p[0]} {p[1]}"' if p else m.group(0)

    def start(m):
        ey, px, py = m.groups()
        p = back(x, float(ey), float(px), float(py))
        return f'd="M {p[0]} {p[1]} L {px} {py}' if p else m.group(0)

    def point(m):
        px, py, vy, nx, ny = map(float, m.groups())
        if not 18 < vy < 82 or (px - x) * (nx - x) <= 0 or (py - vy) * (ny - vy) >= 0:
            return m.group(0)
        a = vy + (cut if py > vy else -cut)
        b = vy + (cut if ny > vy else -cut)
        cx = x + (inset if px > x else -inset)
        return " ".join([m.group(1), m.group(2), "L", fmt(cx), fmt(a), "L",
                         fmt(cx), fmt(b), "L", m.group(4), m.group(5)])

    svg_text = re.sub(rf'([ML]) {n} {n} L {x} (18|82)"', end, svg_text)
    svg_text = re.sub(rf'd="M {x} (18|82) L {n} {n}', start, svg_text)
    return re.sub(rf"{n} {n} L {x} {n} L {n} {n}", point, svg_text)


def load_joins():
    """joins.json (strokes the wiki draws from one glyph into its partner,
    see fetch_joins.py) -> ({(top key, bottom key): glyph name},
    {glyph name: rectangles in font units}). Equal drawings share a glyph."""
    key_of = {ipa: k for k, (ipa, _) in bf.MAPPING.items()}
    with open(os.path.join(bf.HERE, "joins.json"), encoding="utf-8") as fh:
        table = json.load(fh)
    pairs, shapes = {}, {}
    for pair, rects in table.items():
        top, bottom = (key_of[ipa] for ipa in pair.split(" "))
        out = []
        for slot, x, y, w, h in rects:
            key = top if slot == "top" else bottom
            if key in VOWELS:
                y += CONSONANT_BOX - VOWEL_BOX
                lift = TOP_VOWEL_LIFT if slot == "top" else 0
                if slot == "bottom" and top in VOWELS:
                    lift = VV_LIFT
            else:
                lift = LIFT if slot == "top" else 0
            (x0, y0), (x1, y1) = bf.to_font([(x, y), (x + w, y + h)])
            out.append((round(x0), round(y1 + lift), round(x1), round(y0 + lift)))
        out = tuple(sorted(out))
        pairs[top, bottom] = shapes.setdefault(out, f"join_{len(shapes):02d}")
    return pairs, {name: rects for rects, name in shapes.items()}


def add_glyph(font, name, rings, lift, unicodes, width, flip=False):
    g = Glyph()
    g.unicodes = unicodes
    g.width = width
    pts = [bf.to_font(ring) for ring in rings]
    if flip:
        # mirror vertically around the glyph's own center (bottom-slot flip)
        ys = [y for ring in pts for (_, y) in ring]
        c = (min(ys) + max(ys)) / 2.0
        pts = [[(x, 2 * c - y) for (x, y) in ring] for ring in pts]
    for ring in pts:
        cont = Contour()
        # UFO3: type None means OFF-CURVE; an all-off-curve contour compiles
        # to beziers and rounds every corner. Mark on-curve line segments.
        for i, (x, y) in enumerate(ring):
            cont.append(UPoint(round(x), round(y + lift),
                               "move" if i == 0 else "line"))
        g.contours.append(cont)
    font[name] = g


def build():
    font = Font()
    font.info.familyName = "Avatarian"
    font.info.styleName = "Regular"
    font.info.unitsPerEm = UPM
    space = Glyph(); space.unicodes = [0x20, 0xA0]; space.width = 400; font["space"] = space
    notdef = Glyph(); notdef.width = 700; font[".notdef"] = notdef

    top_names = []   # (key, top_glyph_name, is_vowel)
    drawings = {}    # glyph name -> (svg text, lift, flip), consonant forms

    def read(fn):
        return open(os.path.join(SRC, fn), encoding="utf-8").read()
    for i, key in enumerate(SOUND_KEYS):
        ipa, fn = bf.MAPPING[key]
        rings, vbw = load(fn)
        if not rings:
            print(f"  skip {key} (no contours)", file=sys.stderr)
            continue
        name = bf.glyph_name(key, ord(key))
        w = int(round(vbw * SCALE + SIDE_BEARING))
        tname = "top_" + name
        if key in VOWELS:
            pull = 0.0 if ipa in FOUR_ROW_IPA else ROW
            flip_bot, flip_top = key in FLIPS_KEYS, key in BOTTOM_UP_KEYS
            bottom, _ = load_block_vowel(fn, flip_bot, pull if flip_bot else 0.0)
            top, _ = load_block_vowel(fn, flip_top, 0.0 if flip_top else pull)
            add_glyph(font, name, bottom, 0, [PUA_OF[key]], w)
            add_glyph(font, tname, top, TOP_VOWEL_LIFT, [PUA_TOP_BASE + i], 0)
            add_glyph(font, name + "_hi", bottom, VV_LIFT, [], w)   # under a vowel
            # standalone (flat mode): the square drawing, natural orientation
            add_glyph(font, "solo_" + name, rings, 0, [], w)
        else:
            add_glyph(font, name, rings, 0, [PUA_OF[key]], w)
            add_glyph(font, tname, rings, LIFT, [PUA_TOP_BASE + i], 0)
            drawings[name] = (read(fn), 0, False)
            drawings[tname] = (read(fn), LIFT, False)
        top_names.append((key, tname, key in VOWELS))

    # --- C-C cluster / variant forms (PUA-only; GSUB picks them) -----------
    # Tops: vertical mirror of the source at the base-top lift (LIFT), zero
    # advance. to_font's y-flip then puts the mirrored ink-top exactly on the
    # line the reference renderer gives a flipped glyph in the top box (same
    # as base tops for symmetric ink, lower for /s/ whose tip mirrors away).
    # The mirror keeps x, so the baked stem side (l/w left x=18, r/y right
    # x=82) is unchanged in the top variant. Bottoms: lift 0, normal advance.
    cc_top_names, cc_bot_names = [], []
    pua_i = 0
    for key in CLUSTER_KEYS:
        rings, vbw = load(f"{key}_cluster.svg")
        w = int(round(vbw * SCALE + SIDE_BEARING))
        tname = f"top_{key}_cc"
        add_glyph(font, tname, rings, LIFT,
                  [PUA_TOP_BASE + len(top_names) + len(cc_top_names)], 0,
                  flip=True)
        bname = f"{key}_cc"
        add_glyph(font, bname, rings, 0, [PUA_CC_BASE + pua_i], w)
        drawings[tname] = (read(f"{key}_cluster.svg"), LIFT, True)
        drawings[bname] = (read(f"{key}_cluster.svg"), 0, False)
        cc_top_names.append(tname)
        cc_bot_names.append(bname)
        pua_i += 1

    # /s/ and /z/ redraw in a C-C block (reference render.js clusterForm):
    # /s/ insets its caret vertex so the miter tip fuses at the seam
    # ("L 50 18 L" -> "L 50 27 L"); /z/ drops or shifts its two dots
    # (cx=18 left dot, cx=82 right dot, cy=26).
    s_svg = open(os.path.join(SRC, "s.svg"), encoding="utf-8").read()
    assert "L 50 18 L" in s_svg, "s.svg vertex surgery anchor missing"
    s_rings, s_vbw = load_svg(s_svg.replace("L 50 18 L", "L 50 27 L"))
    s_w = int(round(s_vbw * SCALE + SIDE_BEARING))
    # mirrored in its box like the wiki, not around its ink: the inset caret is
    # not centred, so the two differ.
    add_glyph(font, "top_s_cc",
              [[(x, CONSONANT_BOX - y) for x, y in r] for r in s_rings], LIFT,
              [PUA_TOP_BASE + len(top_names) + len(cc_top_names)], 0)
    add_glyph(font, "s_cc", s_rings, 0, [PUA_CC_BASE + pua_i], s_w)
    s_inset = s_svg.replace("L 50 18 L", "L 50 27 L")
    drawings["s_cc"] = (s_inset, 0, False)
    drawings["top_s_cc"] = (s_inset, LIFT, "box")
    cc_top_names.append("top_s_cc")
    cc_bot_names.append("s_cc")
    pua_i += 1

    z_svg = open(os.path.join(SRC, "z.svg"), encoding="utf-8").read()

    def z_form(drop_left=False, drop_right=False, dy=0.0):
        def fix(m):
            tag = m.group(0)
            cx = float(re.search(r'cx="([\d.]+)"', tag).group(1))
            if (cx < 50 and drop_left) or (cx >= 50 and drop_right):
                return ""
            if dy:
                tag = re.sub(r'cy="([\d.]+)"',
                             lambda c: 'cy="%s"' % (float(c.group(1)) + dy), tag)
            return tag
        return load_svg(re.sub(r"<circle[^>]*>", fix, z_svg))

    for name, kw in (("z_dropR", {"drop_right": True}),
                     ("z_dropL", {"drop_left": True}),
                     ("z_shift", {"dy": 6.0}),
                     ("z_dropBoth", {"drop_left": True, "drop_right": True})):
        rings, vbw = z_form(**kw)
        add_glyph(font, name, rings, 0, [PUA_CC_BASE + pua_i],
                  int(round(vbw * SCALE + SIDE_BEARING)))
        cc_bot_names.append(name)
        pua_i += 1

    z_tops = {"top_z_dropR": {"drop_right": True},
              "top_z_dropL": {"drop_left": True},
              "top_z_dropBoth": {"drop_left": True, "drop_right": True}}
    for name, kw in z_tops.items():
        rings, _ = z_form(**kw)
        add_glyph(font, name, rings, LIFT, [], 0)

    for k in NODOT_TOPS:
        with open(os.path.join(SRC, f"{k}.svg"), encoding="utf-8") as fh:
            svg, n = re.subn(r"<circle[^>]*>", "", fh.read())
        assert n == 1, f"{k}.svg: expected one dot, found {n}"
        rings, _ = load_svg(svg)
        add_glyph(font, f"top_{k}_nodot", rings, LIFT, [], 0)

    # /k/ under /ŋ/ has its own drawing (wiki BLOCK_ALT).
    rings, vbw = load("k_alt_low.svg")
    add_glyph(font, "k_low", rings, 0, [PUA_CC_BASE + pua_i],
              int(round(vbw * SCALE + SIDE_BEARING)))
    cc_bot_names.append("k_low")
    pua_i += 1

    # --- cluster rails (wiki Module:Avatarian railSpan) ---------------------
    # Beside a cluster-form /l/ or /r/ the OTHER consonant carries that
    # approximant's stem (l: x=18, r: x=82) over its own box. A rail is a
    # zero-advance overlay that GSUB inserts next to the glyph. The short one
    # is the wiki's exception for /m/ under /r/: seam down to m's first ink.
    # /m/ and /n/ above /j/ carry a short piece of its stem, from their own
    # ink down to the seam.
    for name, x, y_start, y_end, lift in (
            ("rail_top_l", 18, 18, 82, LIFT), ("rail_top_r", 82, 18, 82, LIFT),
            ("rail_bot_l", 18, 18, 82, 0), ("rail_bot_r", 82, 18, 82, 0),
            ("rail_bot_r_short", 82, 18, 50, 0),
            ("rail_top_r_m", 82, 50, 82, LIFT), ("rail_top_r_n", 82, 59, 82, LIFT)):
        rings, _ = load_svg(f'<svg xmlns="http://www.w3.org/2000/svg" '
                            f'viewBox="0 0 100 100"><path d="M {x} {y_start} L {x} {y_end}"/></svg>')
        add_glyph(font, name, rings, lift, [], 0)

    # beside any consonant /s/ /w/ /y/ always take their cluster form
    for base in ("s", "w", "y"):
        del drawings[base], drawings["top_" + base]
    tucked = {}      # (glyph name, rail column) -> tucked variant
    for name, (svg, lift, flip) in drawings.items():
        for x in (18, 82):
            variant = tuck_under_rail(svg, x)
            if variant == svg:
                continue
            rings, _ = load_svg(variant)
            if flip == "box":
                rings = [[(a, CONSONANT_BOX - b) for a, b in r] for r in rings]
            tucked[name, x] = f"{name}_t{x}"
            add_glyph(font, tucked[name, x], rings, lift, [], font[name].width,
                      flip=(flip is True))

    def with_tucked(names):
        return [g for n in names
                for g in [n, *(tucked[n, x] for x in (18, 82) if (n, x) in tucked)]]

    # --- joins: zero-advance overlays GSUB puts between top and bottom -----
    join_pairs, join_shapes = load_joins()
    for name, rects in join_shapes.items():
        # merged into one outline: overlapping contours (a stem and its bar)
        # leave a hole in renderers that fill even-odd
        g = Glyph(); g.width = 0
        for ring in bf.geom_contours(unary_union([box(*r) for r in rects])):
            cont = Contour()
            for i, (x, y) in enumerate(bf.dedupe_ring(ring)):
                cont.append(UPoint(round(x), round(y),
                                   "move" if i == 0 else "line"))
            g.contours.append(cont)
        font[name] = g

    # marks (digits + punctuation): plain glyphs on the ASCII codepoint,
    # normal advance, nine-row mark box sitting on the baseline.
    mark_lift = MARK_BOTTOM - (bf.BASELINE_SVG_Y - MARK_BOX_BOTTOM_SVG) * SCALE
    for key in MARK_KEYS:
        ipa, fn = bf.MAPPING[key]
        rings, vbw = load(fn)
        if not rings:
            print(f"  skip {key} (no contours)", file=sys.stderr)
            continue
        name = bf.glyph_name(key, ord(key))
        w = int(round(vbw * SCALE + SIDE_BEARING))
        lift = mark_lift
        if key == "'":
            pts = [bf.to_font(r) for r in rings]
            lift = POSS_TOP - max(y for ring in pts for (_, y) in ring)
        add_glyph(font, name, rings, lift, [ord(key), PUA_OF[key], *MARK_ALIASES.get(key, [])], w)

    # nulls: null_v (short cup, PUA U+E001) is the null token's BOTTOM glyph;
    # null_c (tall cup, PUA U+E000) is what FORMS turns it into. The null's
    # TOP glyph (top_nul) is a zero-advance cup like every other top.
    # '~' and '∅' are input glyphs (ig_*), not direct null_v maps.
    nr, nvw = load_block_vowel("null_v.svg", False)
    add_glyph(font, "null_v", nr, 0, [0xE001], int(round(nvw * SCALE + SIDE_BEARING)))
    cr, cvw = load("null_c.svg")
    add_glyph(font, "null_c", cr, 0, [0xE000], int(round(cvw * SCALE + SIDE_BEARING)))
    # A null typed in the top slot is written too (wiki resolveBlocks): the
    # short cup beside a consonant, the tall one (top_nul_c) beside a vowel.
    short, _ = load_block_vowel("null_v.svg", False, ROW)
    add_glyph(font, "top_nul", short, TOP_VOWEL_LIFT, [], 0)
    add_glyph(font, "top_nul_c", cr, LIFT, [], 0)
    add_glyph(font, "null_v_hi", nr, VV_LIFT, [], int(round(nvw * SCALE + SIDE_BEARING)))
    # ^ renders as a plain blank advance
    caret = Glyph(); caret.unicode = 0x5E; caret.width = 400; font["caret"] = caret

    gap = Glyph(); gap.width = MARK_GAP; font["mark_gap"] = gap

    # --- merged input glyphs (X-SAMPA + IPA spellings, one path) ----------
    ig_chars = sorted({ch for sp in SPELLINGS.values() for s in sp for ch in s})
    IG = {ch: f"ig_{ord(ch):04X}" for ch in ig_chars}
    for ch in ig_chars:
        g = Glyph(); g.width = 0; g.unicodes = [ord(ch)]; font[IG[ch]] = g
    # Stress and length marks, curly quotes and any other printable Latin-1 or
    # IPA character share one empty glyph, so they render as nothing instead
    # of a 700-unit .notdef blank.
    taken = {u for g in font for u in g.unicodes}
    g = Glyph(); g.width = 0; font["ignored"] = g
    g.unicodes = [cp for cp in [*range(0x21, 0x100), *range(0x250, 0x2B0),
                                *map(ord, "ˈˌː‘“”…")] if cp not in taken]

    # Vertical metrics from measured ink, not ufo2ft's 0.8/0.2 em fallbacks:
    # nine-row marks reach y=1042 and the possessive y=994, well past the
    # default ascender 800. typoLineGap 0 keeps hhea, OS/2 typo and Win
    # metrics all equal to the ink extremes.
    ink_top = max((p.y for name in font.keys() for c in font[name].contours
                   for p in c.points), default=800)
    ink_bottom = min((p.y for name in font.keys() for c in font[name].contours
                      for p in c.points), default=-200)
    font.info.ascender = ink_top
    font.info.descender = ink_bottom
    font.info.openTypeOS2TypoAscender = ink_top
    font.info.openTypeOS2TypoDescender = ink_bottom
    font.info.openTypeOS2TypoLineGap = 0
    font.info.openTypeOS2Type = []   # fsType 0: free to embed, as CC BY allows
    font.info.openTypeOS2WinAscent = ink_top
    font.info.openTypeOS2WinDescent = abs(ink_bottom)
    print(f"  metrics from ink: ascender={ink_top} descender={ink_bottom}")

    out = os.path.join(OUT, "Avatarian.otf")
    # CFF rather than CFF2: the font is static, and older desktop software
    # handles CFF2 unreliably.
    otf = ufo2ft.compileOTF(font, cffVersion=1)   # -> TTFont (feaLib needs this)

    top_vowels = [t for (k, t, v) in top_names if v]
    bot_vowels = [bf.glyph_name(k, ord(k)) for k in VOWELS]
    bot_cons = [bf.glyph_name(k, ord(k)) for k in SOUND_KEYS if k not in VOWELS]
    top_cons = [t for (k, t, v) in top_names if not v]
    top_cons_all = top_cons + cc_top_names + list(z_tops)
    # @TopConsOther lists every top consonant except the three with a dedicated z rule.
    top_cons_other = [g for g in top_cons_all
                      if g not in ("top_r", "top_l", "top_m")]
    bot_cons_z = bot_cons + ["z_dropR", "z_dropL", "z_shift", "z_dropBoth"]
    top_glyphs = with_tucked(
        [t for (_k, t, _v) in top_names] + cc_top_names) + [
            *z_tops, "top_nul", "top_nul_c"]
    bot_glyphs = [bf.glyph_name(k, ord(k)) for k in SOUND_KEYS] + cc_bot_names + \
        ["null_v", "null_c", "z_dropR", "z_dropL", "z_shift", "z_dropBoth"]
    bot_glyphs += [g for g in with_tucked(bot_glyphs) if g not in bot_glyphs]
    bot_glyphs += [f"{g}_hi" for g in bot_vowels] + ["null_v_hi"]
    fea = (f"@TopGlyphs = [{' '.join(top_glyphs)}];\n"
           f"@BotGlyphs = [{' '.join(bot_glyphs)}];\n"
           f"@TopVowels = [{' '.join(top_vowels)}];\n"
           f"@BotCons = [{' '.join(bot_cons)}];\n"
           f"@BotConsZ = [{' '.join(bot_cons_z)}];\n"
           f"@TopCons = [{' '.join(top_cons_all)}];\n"
           f"@TopConsOther = [{' '.join(top_cons_other)}];\n"
           "@BotR = [r r_cc];\n"
           "@BotL = [l l_cc];\n")
    # Invisible input glyphs left over after COLLAPSE (stress, length, unknown
    # characters) are classed as GDEF marks, and every contextual lookup skips
    # marks, so they never split a block ("kˈa" pairs like "ka").
    fea += f"table GDEF {{ GlyphClassDef , , [{' '.join([*IG.values(), 'ignored', *RAILS, *join_shapes])}], ; }} GDEF;\n"
    bot = {k: bf.glyph_name(k, ord(k)) for k in SOUND_KEYS}
    top = {k: t for (k, t, _v) in top_names}
    bot[NULL_KEY] = "null_v"      # null token: cup bottom
    top[NULL_KEY] = "top_nul"     # null token: cup top
    # One input path for X-SAMPA and IPA: every spelling character has an
    # empty zero-advance input glyph (ig_*); ligature rules consume them.
    # HarfBuzz applies GSUB lookups in LookupList index order, so the fea
    # definition order carries the application order. The null (∅/~) is a full
    # member of the PAIR matrix; odd tails are completed by TAIL.
    # Spellings collapse onto top glyphs first, then PAIR
    # converts every second top glyph into its bottom. COLLAPSE_LIG
    # (multi-char spellings) runs before COLLAPSE_SINGLE (single-char) so a
    # multi-char spelling ("tS") is not eaten by its single-char prefix ("t");
    # no multi-char spelling is a prefix of another, so no longest-first sort is
    # needed.
    collapse_lig, collapse_single = [], []
    for k in PAIR_KEYS:
        for s in SPELLINGS[k]:
            if len(s) >= 2:
                collapse_lig.append(([IG[c] for c in s], top[k]))
            else:
                collapse_single.append((IG[s], top[k]))
    fea += "lookup COLLAPSE_LIG {\n"
    for seq, tok in collapse_lig:
        fea += f"        sub {' '.join(seq)} by {tok};\n"
    fea += "} COLLAPSE_LIG;\n"
    fea += "lookup COLLAPSE_SINGLE {\n"
    for ig, tok in collapse_single:
        fea += f"        sub {ig} by {tok};\n"
    fea += "} COLLAPSE_SINGLE;\n"
    # Order: PAIR turns every second top into its bottom, TAIL completes odd
    # words, so FORMS, RAIL and JOIN only ever see whole blocks.
    tops40, bots40 = [top[k] for k in PAIR_KEYS], [bot[k] for k in PAIR_KEYS]
    def cls(*g):
        return "[" + " ".join(g) + "]"
    fea += "lookup PAIR {\n        lookupflag IgnoreMarks;\n"
    fea += f"        sub {cls(*tops40)} {cls(*tops40)}' by {cls(*bots40)};\n}} PAIR;\n"
    fea += "lookup ADDNULL {\n"
    for t in tops40 + cc_top_names:
        fea += f"        sub {t} by {t} null_v;\n"
    fea += "} ADDNULL;\n"
    fea += "lookup TAIL {\n        lookupflag IgnoreMarks;\n"
    fea += "        ignore sub @TopGlyphs' @BotGlyphs;\n"
    fea += "        sub @TopGlyphs' lookup ADDNULL;\n} TAIL;\n"
    cc = CLUSTER_KEYS + ["s"]
    def but(*drop):
        return cls(*(g for g in bot_cons_z if g not in drop))
    # Forms that depend on the partner. A bottom l keeps the plain top_r and
    # a bottom r the plain top_l (render.js rlPair). /z/ counts as a cluster
    # partner too, so the right context includes it (@BotConsZ).
    fea += "lookup FORMS {\n        lookupflag IgnoreMarks;\n"
    fea += f"        sub top_l' {but('r')} by top_l_cc;\n"
    fea += f"        sub top_r' {but('l')} by top_r_cc;\n"
    fea += f"        sub [top_w top_y top_s]' @BotConsZ by [top_w_cc top_y_cc top_s_cc];\n"
    fea += "        sub top_z' [r r_cc] by top_z_dropR;\n"
    fea += "        sub top_z' [l l_cc] by top_z_dropL;\n"
    fea += f"        sub top_z' {but('r', 'l', 'm')} by top_z_dropBoth;\n"
    fea += f"        sub top_nul' {cls(*bot_vowels)} by top_nul_c;\n"
    fea += "        sub [top_r top_r_cc] z' by z_dropR;\n"
    fea += "        sub [top_l top_l_cc] z' by z_dropL;\n"
    fea += "        sub top_m z' by z_shift;\n"
    fea += "        sub @TopCons z' by z_dropBoth;\n"
    fea += f"        sub @TopCons {cls(*cc)}' by {cls(*(k + '_cc' for k in cc))};\n"
    fea += "        sub top_N k' by k_low;\n"
    fea += (f"        sub {cls(*(f'top_{k}' for k in NODOT_TOPS))}' "
            f"{cls(*(bot[k] for k in NODOT_VOWELS))} by "
            f"{cls(*(f'top_{k}_nodot' for k in NODOT_TOPS))};\n")
    fea += "        sub top_nul null_v' by null_v_hi;\n"
    fea += "        sub @TopVowels null_v' by null_c;\n"
    fea += f"        sub @TopVowels {cls(*bot_vowels)}' by {cls(*(g + '_hi' for g in bot_vowels))};\n"
    fea += "} FORMS;\n"
    # Rails: after FORMS, so the context sees which approximant
    # really took its cluster form (the r/l pair's top glyph does not).
    for side in "lr":
        for pos in ("top", "bot"):
            glyphs = (top_cons_all if pos == "top" else
                      list(dict.fromkeys(bot_cons_z + cc_bot_names)))
            names = [f"rail_{pos}_{side}"] + (["rail_bot_r_short"]
                                              if (pos, side) == ("bot", "r") else [])
            for rail in names:
                fea += f"lookup ADD_{rail} {{\n"
                for g in glyphs:
                    shown = tucked.get((g, 18 if side == "l" else 82), g)
                    seq = f"{shown} {rail}" if pos == "top" else f"{rail} {shown}"
                    fea += f"        sub {g} by {seq};\n"
                fea += f"}} ADD_{rail};\n"
    fea += f"@BotConsAll = [{' '.join(dict.fromkeys(bot_cons_z + cc_bot_names))}];\n"
    for k in "mn":
        fea += f"lookup ADD_rail_top_r_{k} {{\n"
        fea += f"        sub top_{k} by top_{k} rail_top_r_{k};\n}} ADD_rail_top_r_{k};\n"
    fea += "lookup RAIL {\n        lookupflag IgnoreMarks;\n"
    for k in "mn":
        fea += f"        sub top_{k}' lookup ADD_rail_top_r_{k} y_cc;\n"
    for side in "lr":
        tops = cls(*with_tucked([f"top_{side}_cc"]))
        fea += f"        sub @TopCons' lookup ADD_rail_top_{side} {side}_cc;\n"
        if side == "r":
            fea += f"        sub {tops} m' lookup ADD_rail_bot_r_short;\n"
        fea += f"        sub {tops} @BotConsAll' lookup ADD_rail_bot_{side};\n"
    fea += "} RAIL;\n"
    # Joins run last, on the final forms of both glyphs of a block.
    def top_forms(k):
        if k == "z":
            return ["top_z", *z_tops]
        return ([top[k]] + ([f"top_{k}_cc"] if k in "swy" else [])
                + ([f"top_{k}_nodot"] if k in NODOT_TOPS else []))

    def bottom_forms(k):
        more = {"z": ["z_dropR", "z_dropL", "z_shift", "z_dropBoth"],
                "k": ["k_low"]}.get(k, [])
        if k in VOWELS:
            more = [f"{bot[k]}_hi"]
        return [bot[k]] + more

    for name in join_shapes:
        tops = dict.fromkeys(g for (a, _), n in join_pairs.items() if n == name
                             for g in top_forms(a))
        fea += f"lookup ADD_{name} {{\n"
        for g in tops:
            fea += f"        sub {g} by {g} {name};\n"
        fea += f"}} ADD_{name};\n"
    fea += "lookup JOIN {\n        lookupflag IgnoreMarks;\n"
    for (a, b), name in join_pairs.items():
        fea += (f"        sub [{' '.join(top_forms(a))}]' lookup ADD_{name} "
                f"[{' '.join(bottom_forms(b))}];\n")
    fea += "} JOIN;\n"
    # A mark that follows a block gets the wiki's extra space in front.
    marks = [bf.glyph_name(k, ord(k)) for k in MARK_KEYS]
    fea += "lookup ADD_GAP {\n"
    for g in marks:
        fea += f"        sub {g} by mark_gap {g};\n"
    fea += "} ADD_GAP;\n"
    fea += "lookup GAP {\n        lookupflag IgnoreMarks;\n"
    fea += f"        sub @BotGlyphs [{' '.join(marks)}]' lookup ADD_GAP;\n"
    fea += "} GAP;\n"
    fea += "feature liga {\n"
    fea += "    lookup COLLAPSE_LIG; lookup COLLAPSE_SINGLE;\n"
    fea += "    lookup PAIR; lookup TAIL; lookup FORMS; lookup RAIL;\n"
    fea += "    lookup JOIN; lookup GAP;\n"
    fea += "} liga;\n"
    # --- flat feature ------------------------------------------------------
    # A second input mode for the SAME merged spellings: with "liga" off and
    # "flat" on, every spelling resolves to its STANDALONE glyph (normal
    # advance) instead of a top+bottom block — no positional pairing, no
    # null tails. Standalone = bottom glyph, except the vowels, whose block
    # vowels, which use solo_* (natural orientation, like the wiki's Solo).
    # Flat shares COLLAPSE (spellings -> top glyphs), then FLAT_MAP turns
    # each top glyph into its standalone form; longest-match is inherited
    # from COLLAPSE_LIG running first, so "tS" -> C, not t + S. Stress/length marks
    # (ˈ ː ") have no rule and pass through invisibly; ASCII marks render as
    # their plain glyphs. CSS enablement: font-feature-settings "liga" 0,
    # "flat" 1 (see docs/index.template.html .flat-run).
    flat_target = dict(bot)
    for k in VOWELS:
        flat_target[k] = "solo_" + bf.glyph_name(k, ord(k))
    fea += "lookup FLAT_MAP {\n"
    for k in PAIR_KEYS:
        fea += f"        sub {top[k]} by {flat_target[k]};\n"
    fea += "} FLAT_MAP;\n"
    fea += "feature flat {\n"
    fea += "    lookup COLLAPSE_LIG; lookup COLLAPSE_SINGLE;\n"
    fea += "    lookup FLAT_MAP;\n"
    fea += "} flat;\n"
    addOpenTypeFeaturesFromString(otf, fea)           

    # Font metadata (name table; platform 3 / Windows Unicode / en-US, matching
    # the existing records). The version comes from AVATARIAN_VERSION (the
    # release workflow passes the tag, e.g. v1.2.0; default 1.1.0). The build
    # date + short git rev ride in the unique identifier (nameID 3), the
    # standard field for build-identifying info, so the version string
    # (nameID 5) stays clean for version comparison.
    version = os.environ.get("AVATARIAN_VERSION", "1.1.0").lstrip("v")
    try:
        rev = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True,
            cwd=os.path.dirname(os.path.abspath(__file__))).stdout.strip() or "unknown"
    except Exception:
        rev = "unknown"
    bdate = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    for nid, val in {
        0:  "Font (c) 2026 Thomas Gritzan. "
            "Glyph drawings from the Avatarian toolkit by TechFilmer, "
            "https://avatarian.techfilmer.com (CC BY 4.0, "
            "https://creativecommons.org/licenses/by/4.0/), adapted. "
            "Avatarian script: franchise IP (unofficial fan work).",
        3:  f"{version};Avatarian-Regular;{bdate};{rev}",
        5:  f"Version {version}",
        9:  "TechFilmer",
        10: "An unofficial fan font for the Avatarian script. Type sounds in "
            "X-SAMPA or IPA, and they form stacked blocks.",
        11: "https://github.com/Phygon/avatarian-font",
        13: "Copyright (c) 2026 Thomas Gritzan. Glyph drawings (c) 2026 TechFilmer, "
            "adapted. This font is licensed under Creative Commons Attribution "
            "4.0 International (CC BY 4.0): "
            "https://creativecommons.org/licenses/by/4.0/",
        14: "https://creativecommons.org/licenses/by/4.0/",
    }.items():
        otf["name"].setName(val, nid, 3, 1, 0x409)
    otf["head"].fontRevision = float(".".join(version.split(".")[:2]))  # major.minor, in sync with nameID 5

    otf.save(out)
    # web flavor for @font-face embedding (needs the brotli package)
    otf.flavor = "woff2"
    otf.save(os.path.join(OUT, "Avatarian.woff2"))
    otf.flavor = None
    embed_demo(os.path.join(OUT, "Avatarian.woff2"))
    pua_map = {k: {"pua": "U+%04X" % cp, "codepoint": cp, "ipa": bf.MAPPING[k][0]}
               for k, cp in PUA_OF.items()}
    with open(os.path.join(OUT, "pua_map.json"), "w") as fh:
        json.dump(pua_map, fh, indent=2)
        fh.write("\n")
    # cluster/variant forms are PUA-only (never typed): record their codepoints
    # in a companion table so pua_map.json keeps its dual-mapping schema.
    variants = {}
    for i, tname in enumerate(cc_top_names):
        variants[tname] = "U+%04X" % (PUA_TOP_BASE + len(top_names) + i)
    for i, bname in enumerate(cc_bot_names):
        variants[bname] = "U+%04X" % (PUA_CC_BASE + i)
    with open(os.path.join(OUT, "pua_variants.json"), "w") as fh:
        json.dump(variants, fh, indent=2)
        fh.write("\n")
    print(f"wrote {out}  ({len(otf.getGlyphNames())} glyphs, {len(top_names)} top sounds)")
    print(f"  top vowels in @TopVowels: {len(top_vowels)}")
    examples = {}
    for (a, b), name in join_pairs.items():
        examples.setdefault(name, SPELLINGS[a][0] + "\u02c8" + SPELLINGS[b][0])
    spelled = {bf.glyph_name(k, ord(k)): SPELLINGS[k][0] for k in SOUND_KEYS}
    for k in VOWELS:
        g = bf.glyph_name(k, ord(k))
        examples.setdefault(g + "_hi", SPELLINGS["a"][0] + "\u02c8" + SPELLINGS[k][0])
    for i, other in enumerate(("\u0279", "l", "p", "\u2205")):
        examples.setdefault(f"z{i}", "z\u02c8" + other)
    for a, b in (("b", "A"), ("s", "A"), ("m", "y"), ("n", "y")):
        examples.setdefault(a + b, SPELLINGS[a][0] + "\u02c8" + SPELLINGS[b][0])
    examples.setdefault("nul_c", "\u2205\u02c8@")
    examples.setdefault("nul_hi", "\u2205\u02c8\u2205")
    for base, x in tucked:
        plain = base.removeprefix("top_").removesuffix("_cc")
        rail = "l" if x == 18 else SPELLINGS["r"][0]
        pair = ((spelled[plain], rail) if base.startswith("top_")
                else (rail, spelled[plain]))
        examples.setdefault(tucked[base, x], "\u02c8".join(pair))
    return out, list(examples.values())


def demo_tables():
    """The demo's JS tokenizer tables, generated from the tables the font is
    built from so the two cannot drift. TOK is longest-spelling-first."""
    import json
    def js(v):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    pua = {k: PUA_OF[k] for k in SOUND_KEYS}
    pua.update({NULL_KEY: 0xE001, NULL_KEY + "c": 0xE000})   # short, tall null
    # both nulls are typed the same; the font picks the height
    spell = {**{k: X_SAMPA[k] for k in SOUND_KEYS},
             NULL_KEY: NULL_KEY, NULL_KEY + "c": NULL_KEY}
    tok = sorted(([s, k] for k in PAIR_KEYS for s in SPELLINGS[k]),
                 key=lambda t: -len(t[0]))
    marks = MARK_KEYS + [chr(cp) for cps in MARK_ALIASES.values() for cp in cps]
    return (f"const PUA={js(pua)};\nconst SPELL={js(spell)};\n"
            f"const TOK={js(tok)};\nconst MARKS=new Set({js(marks)});")


def embed_demo(woff2_path):
    """Generate docs/index.html (the GitHub Pages demo) from
    docs/index.template.html, embedding the freshly built woff2, so the
    page can never drift from build/Avatarian.woff2. Asserts on read-back."""
    import base64
    root = os.path.dirname(os.path.abspath(__file__))
    template = os.path.join(root, "docs", "index.template.html")
    out = os.path.join(root, "docs", "index.html")
    assert os.path.exists(template), f"docs/index.template.html missing: {template}"
    html = open(template, encoding="utf-8").read()
    b64 = base64.b64encode(open(woff2_path, "rb").read()).decode()
    html2, n = re.subn(r"(data:font/woff2;base64,)[A-Za-z0-9+/=]+",
                       lambda m: m.group(1) + b64, html, count=1)
    assert n == 1, "docs/index.template.html @font-face base64 blob not found"
    assert html2.count("/*@@TABLES@@*/") == 1, "template tables marker missing"
    html2 = html2.replace("/*@@TABLES@@*/", demo_tables())
    open(out, "w", encoding="utf-8").write(html2)
    embedded = base64.b64decode(
        re.search(r"data:font/woff2;base64,([A-Za-z0-9+/=]+)", html2).group(1))
    assert embedded == open(woff2_path, "rb").read(), \
        "docs/index.html embed does not match the build artifact"
    print(f"  generated docs/index.html from template, embedded {woff2_path}")


def verify(out):
    import uharfbuzz as hb
    from fontTools.ttLib import TTFont
    order = TTFont(out).getGlyphOrder()
    blob = open(out, "rb").read()
    font = hb.Font(hb.Face(blob))
    def shape(s, features=None):
        """Glyph names and advances of s as HarfBuzz shapes it."""
        buf = hb.Buffer()
        buf.add_str(s)
        buf.guess_segment_properties()
        hb.shape(font, buf, features)
        return ([order[g.codepoint] for g in buf.glyph_infos],
                [p.x_advance for p in buf.glyph_positions])

    def gn(k):
        return bf.glyph_name(k, ord(k))

    def fn_flat(k):
        if k == NULL_KEY:
            return "null_v"
        if k in VOWELS:
            return "solo_" + gn(k)
        return gn(k)

    tests = [
        ("k@tAr\\@", ["top_k", gn("@"), "top_t", gn("A"), "top_r", gn("@")]),
        ("k@tAɹ@", ["top_k", gn("@"), "top_t", gn("A"), "top_r", gn("@")]),
        ("k@t~", ["top_k", gn("@"), "top_t", "null_v"]),
        ("k@@~", ["top_k", gn("@"), "top_at", "null_c"]),
        ("tSendZ", ["top_C", gn("e"), "top_n", gn("j")]),
        ("sVmTIN", ["top_s", gn("V"), "top_m", gn("T"), "top_I", gn("N")]),
        ("fIS~", ["top_f", gn("I"), "top_S", "null_v"]),
        ("VgVm'", ["top_V", gn("g"), "top_V", gn("m"), "mark_gap", "possessive"]),
        # X-SAMPA canaries (multi-char spellings win over splits)
        ("tSp", ["top_C", gn("p")]),
        ("dZOI", ["top_j", gn("Q")]),
        ("aUp", ["top_W", gn("p")]),
        ("{p", ["top_a", gn("p")]),
        ("r\\@", ["top_r", gn("@")]),
        ("AN", ["top_A", gn("N")]),
        # IPA canaries
        ("pɔ", ["top_p", gn("O")]),
        ("aʊp", ["top_W", gn("p")]),      # longest-match canary
        ("tʃɪ", ["top_C", gn("I")]),      # multi-char token canary
        ("ˈɪp", ["ignored", "top_I", gn("p")]),
        ("fiʃ~", ["top_f", "i", "top_S", "null_v"]),  # ʃ = U+0283, not key S
        ("ʌ~", ["top_V", "null_c"]),
        # the null as a full matrix member: empty on top, cup on bottom
        ("\u2205k", ["top_nul", gn("k")]),    # ∅ on top: short cup over k
        ("~k", ["top_nul", gn("k")]),         # ~k -> same as ∅k
        ("k\u2205", ["top_k", "null_v"]),     # k∅ -> odd tail (short null)
        ("@\u2205", ["top_at", "null_c"]),    # @∅ -> odd tail (tall null)
        ("\u2205\u2205", ["top_nul", "null_v_hi"]),  # ∅∅ -> two short cups
        ("\u2205@", ["top_nul_c", gn("@")]),      # tall cup beside a vowel
        # a lone null still completes its block
        ("~", ["top_nul", "null_v_hi"]),
        ("k@~ k@", ["top_k", gn("@"), "top_nul", "null_v_hi", "space", "top_k", gn("@")]),
        # z adapts to its block, never to the block before it
        ("h{ndz", ["top_h", gn("a"), "top_n", gn("d"), "top_z", "null_v"]),
        ("@pz@", ["top_at", gn("p"), "top_z", gn("@")]),
        # odd tails typed without ~: the null is appended
        ("k", ["top_k", "null_v"]),
        ("@", ["top_at", "null_c"]),          # vowel tail -> tall null
        ("k@t", ["top_k", gn("@"), "top_t", "null_v"]),
        ("k@t k@", ["top_k", gn("@"), "top_t", "null_v", "space", "top_k", gn("@")]),
        ("k@t.", ["top_k", gn("@"), "top_t", "null_v", "mark_gap", "period"]),
        ("12", ["one", "two"]),                  # no gap between marks
        ("kˈ@ˈ.", ["top_k", "ignored", gn("@"), "ignored", "mark_gap", "period"]),
        # invisible characters do not split a block
        ("kˈ@", ["top_k", "ignored", gn("@")]),
        ("kˌ@", ["top_k", "ignored", gn("@")]),
        ("kː", ["top_k", "null_v", "ignored"]),
        ("@ːk", ["top_at", "ignored", gn("k")]),
        ("lˈl", ["top_l_cc", "rail_top_l", "ignored", "rail_bot_l", "l_cc"]),
        ("‘“”…", ["ignored", "ignored", "ignored", "ignored"]),
        # pasted IPA and autocorrect forms
        ("ɡ@", ["top_g", gn("@")]),
        ("t͡ʃd͡ʒ", ["top_C", gn("j")]),
        ("a’–—", ["ig_0061", "possessive", "hyphen", "hyphen"]),
        ("k@\u00a0k@", ["top_k", gn("@"), "space", "top_k", gn("@")]),
    ]
    # cluster/variant shape checks: positional form -> expected glyph names
    cluster_tests = [
        ("ll", ["top_l_cc", "rail_top_l", "rail_bot_l", "l_cc"]),
        ("l\u0279", ["top_l", "rail_top_r", "r_cc"]),
        ("\u0279l", ["top_r", "rail_top_l", "l_cc"]),
        ("\u0279\u0279", ["top_r_cc", "rail_top_r", "rail_bot_r", "r_cc"]),
        ("wp", ["top_w_cc", "p"]),
        ("jp", ["top_y_cc", "p"]),
        ("sp", ["top_s_cc", "p"]),
        ("ss", ["top_s_cc", "s_cc"]),
        ("mz", ["top_m", "z_shift"]),
        ("\u0279z", ["top_r_cc", "rail_bot_r", "z_dropR"]),
        ("lz", ["top_l_cc", "rail_bot_l", "z_dropL"]),
        ("pz", ["top_p", "z_dropBoth"]),
        ("sz", ["top_s_cc", "z_dropBoth"]),
        ("l@", ["top_l", "at"]),
        ("s@", ["top_s", "at"]),
        ("l~", ["top_l", "null_v"]),
        ("zz", ["top_z_dropBoth", "z_dropBoth"]),
        ("z\u0279", ["top_z_dropR", "rail_top_r", "r_cc"]),
        ("zl", ["top_z_dropL", "rail_top_l", "l_cc"]),
        ("zm", ["top_z", "m"]),
        ("zp", ["top_z_dropBoth", "p"]),
        ("z@", ["top_z", "at"]),
        # rails: the neighbour of a cluster /l/ /r/ carries its stem
        ("lv", ["top_l_cc", "rail_bot_l", "v"]),
        ("pl", ["top_p", "rail_top_l", "l_cc"]),
        ("Nk", ["top_N", "k_low"]),
        ("@k", ["top_at", "k"]),
        ("\u0279m", ["top_r_cc", "rail_bot_r_short", "m"]),
        ("mj", ["top_m", "rail_top_r_m", "y_cc"]),
        ("nj", ["top_n", "rail_top_r_n", "y_cc"]),
        ("bI", ["top_b_nodot", gn("I")]),
        ("sA", ["top_s_nodot", gn("A")]),
        ("bi", ["top_b", gn("i")]),
        ("p\u02c8l", ["top_p", "rail_top_l", "ignored", "l_cc"]),
    ]
    names = [n for n in shape("AA")[0] if not n.startswith("join_")]
    assert names == ["top_A", "A_hi"], f"vowel under vowel: {names}"

    # beside a rail, strokes that would poke through it use the tucked glyph
    for s, tucked in (("pl", "top_p_t18"), ("lp", "p_t18"), ("p\u0279", "top_p_t82"),
                      ("sl", "top_s_cc_t18"), ("ls", "s_cc_t18")):
        names = shape(s)[0]
        assert tucked in names, f"{s!r}: {tucked} missing in {names}"
    print("  tucked forms beside rails ok")

    # flat feature: "liga" off + "flat" on -> every spelling becomes
    # its standalone glyph (no pairing, no null tails). Longest-match:
    # multi-char spellings win over their single-char prefixes.
    flat_tests = [
        ("k@", [fn_flat("k"), fn_flat("@")]),
        ("tSp", [fn_flat("C"), fn_flat("p")]),          # longest-match: tS -> C, not t+S
        ("dZOI", [fn_flat("j"), fn_flat("Q")]),
        ("aUp", [fn_flat("W"), fn_flat("p")]),
        ("r\\@", [fn_flat("r"), fn_flat("@")]),
        ("k@tAr\\@", [fn_flat("k"), fn_flat("@"), fn_flat("t"), fn_flat("A"), fn_flat("r"), fn_flat("@")]),
        ("tʃɪ", [fn_flat("C"), fn_flat("I")]),          # IPA spellings
        ("pɔ", [fn_flat("p"), fn_flat("O")]),
        ("sVmTIN", [fn_flat("s"), fn_flat("V"), fn_flat("m"), fn_flat("T"), fn_flat("I"), fn_flat("N")]),
        # the null in flat mode -> its bottom glyph (the cup)
        ("\u2205", ["null_v"]),
        ("~", ["null_v"]),
        ("\u2205k", ["null_v", gn("k")]),
    ]
    # joins are checked on their own below; tucked forms count as their base
    for features, cases in ((None, tests + cluster_tests),
                            ({"liga": False, "flat": True}, flat_tests)):
        for s, expected in cases:
            names = [re.sub(r"_t(18|82)$", "", n) for n in shape(s, features)[0]
                     if not n.startswith("join_")]
            status = "ok " if names == expected else "FAIL"
            print(f"  {status} {s!r:10} -> {names}")
            assert names == expected, f"{s!r}: {names} != {expected}"

    # exhaustive sweeps: every spelling, every pair, PUA direct access
    def blocks(s, features=None):
        """shape() without rails and joins, variants folded into their base."""
        kept = [(n, a) for n, a in zip(*shape(s, features))
                if n not in RAILS and not n.startswith("join_")]
        return ([re.sub(r"_(t18|t82|hi)$", "", n) for n, _ in kept],
                [a for _, a in kept])

    # every spelling in flat mode -> exactly its standalone glyph (longest match)
    for k in PAIR_KEYS:
        expect = fn_flat(k)
        for s in SPELLINGS[k]:
            names, _ = blocks(s, {"liga": 0, "flat": 1})
            assert names == [expect], f"flat spelling {s!r} of {k!r}: {names} != [{expect}]"
    print(f"  all {sum(len(v) for v in SPELLINGS.values())} spellings in flat mode ok")

    # every spelling in liga mode, as the first sound of a pair with 'p':
    # top of the spelling's sound over bottom 'p' (cluster tops allowed)
    for k in PAIR_KEYS:
        if k == NULL_KEY:
            tops = {"top_nul"}
        elif k == "z":
            tops = {"top_z_dropBoth"}
        elif k in CLUSTER_KEYS or k == "s":
            tops = {f"top_{k}", f"top_{k}_cc"}
        else:
            tops = {f"top_{gn(k)}"}
        for s in SPELLINGS[k]:
            names, advs = blocks(s + "p")
            assert len(names) == 2 and names[0] in tops and names[1] == "p" \
                and advs[0] == 0 and advs[1] > 0, \
                f"liga spelling {s!r} of {k!r}: {names} adv={advs}"
    print("  all spellings in liga pairing ok")

    # all 40x40 pairs: exactly [top, bottom], top zero-advance, bottom > 0,
    # with cluster/z/null-variants allowed where the context rules apply
    def top_options(k):
        if k == NULL_KEY:
            return {"top_nul", "top_nul_c"}
        if k == "z":
            return {"top_z", "top_z_dropR", "top_z_dropL", "top_z_dropBoth"}
        nodot = {f"top_{k}_nodot"} if k in NODOT_TOPS else set()
        if k in CLUSTER_KEYS or k == "s":
            return {f"top_{k}", f"top_{k}_cc"} | nodot
        return {f"top_{gn(k)}"} | nodot

    def bot_options(k):
        if k == NULL_KEY:
            return {"null_v", "null_c"}
        if k in CLUSTER_KEYS or k == "s":
            return {k, f"{k}_cc"}
        if k == "k":
            return {"k", "k_low"}
        if k == "z":
            return {"z", "z_dropR", "z_dropL", "z_shift", "z_dropBoth"}
        return {gn(k)}

    # Some pairs have no representation: their concatenated first spellings
    # are themselves a spelling ("t"+"S" = "tS" = C, "d"+"Z" = "dZ" = j,
    # "O"+"I" = "OI" = Q), and greedy longest match reads them as one sound.
    firsts = {SPELLINGS[k][0]: k for k in PAIR_KEYS}
    for k1 in PAIR_KEYS:
        for k2 in PAIR_KEYS:
            if firsts.get(SPELLINGS[k1][0] + SPELLINGS[k2][0]) not in (None, k1, k2):
                continue
            names, advs = blocks(SPELLINGS[k1][0] + SPELLINGS[k2][0])
            assert len(names) == 2 and names[0] in top_options(k1) \
                and names[1] in bot_options(k2) and advs[0] == 0 and advs[1] > 0, \
                f"pair {k1!r}+{k2!r}: {names} adv={advs}"
    print("  all representable pairs ok (concatenations that are themselves")
    print("  a spelling, e.g. t+S = C, are single sounds and skipped)")

    # joins: every pair in joins.json gets its drawing, no other pair gets one
    join_pairs, _ = load_joins()
    for k1 in SOUND_KEYS:
        for k2 in SOUND_KEYS:
            got = [n for n in shape(SPELLINGS[k1][0] + "\u02c8" + SPELLINGS[k2][0])[0]
                   if n.startswith("join_")]
            want = [join_pairs[k1, k2]] if (k1, k2) in join_pairs else []
            assert got == want, f"join {k1!r}+{k2!r}: {got} != {want}"
    print(f"  joins ok ({len(join_pairs)} pairs)")

    # PUA direct access: bottom and top codepoints shape to themselves
    for i, k in enumerate(SOUND_KEYS):
        names, advs = blocks(chr(PUA_OF[k]))
        assert names == [gn(k)] and advs[0] > 0, f"PUA bottom {k!r}: {names} adv={advs}"
        names, advs = blocks(chr(PUA_TOP_BASE + i))   # lone top -> completed
        null = "null_c" if k in VOWELS else "null_v"
        assert names == [f"top_{gn(k)}", null] and advs[0] == 0, \
            f"PUA top {k!r}: {names} adv={advs}"
    for cp, expect in ((0xE001, "null_v"), (0xE000, "null_c")):
        names, _ = blocks(chr(cp))
        assert names == [expect], f"PUA null U+{cp:04X}: {names}"
    print("  PUA direct access ok")

    # out-of-table characters render as nothing: empty zero-advance ig_* glyphs
    for s in ("\u00e7", "x", "B", "\u026d", "\u0252", "\u028f"):
        names, advs = shape(s)
        assert names == ["ignored"] and advs == [0], \
            f"unknown char {s!r}: {names} adv={advs}"
    print("  unknown-char invisibility checks passed")

    # bounds: mirrored cluster tops sit on the flipped-glyph line (equal to
    # the base tops' line for symmetric ink); the vertical mirror keeps the
    # baked stem side (l/w stem stays LEFT).
    from fontTools.pens.boundsPen import BoundsPen
    tt = TTFont(out)
    gset = tt.getGlyphSet()

    def bbox(n):
        bp = BoundsPen(gset)
        gset[n].draw(bp)
        return bp.bounds

    ref_top = bbox("top_l")[3]
    for n in ("top_l_cc", "top_r_cc", "top_w_cc", "top_y_cc"):
        b = bbox(n)
        print(f"  bounds {n}: {b}")
        assert b[3] == ref_top, f"{n} ink-top {b[3]} != {ref_top} (top_l line)"
    b = bbox("top_s_cc")
    print(f"  bounds top_s_cc: {b}")
    # its slanted end caps reach a little past the square ones
    assert ref_top <= b[3] < ref_top + 25, f"top_s_cc ink-top {b[3]} off the {ref_top} line"
    for cc, base in (("top_l_cc", "top_l"), ("top_w_cc", "top_w")):
        assert bbox(cc)[0] == bbox(base)[0], f"{cc} stem side moved (xmin)"
    for cc, base in (("top_r_cc", "top_r"), ("top_y_cc", "top_y")):
        assert bbox(cc)[2] == bbox(base)[2], f"{cc} stem side moved (xmax)"
    # vertical metrics cover the ink: hhea and OS/2 typo/Win extremes must
    # reach the highest and lowest ink over all glyphs
    ink_top = max(bbox(n)[3] for n in tt.getGlyphOrder() if bbox(n))
    ink_bottom = min(bbox(n)[1] for n in tt.getGlyphOrder() if bbox(n))
    assert tt["hhea"].ascent >= ink_top, f"hhea ascent {tt['hhea'].ascent} < ink top {ink_top}"
    assert tt["hhea"].descent <= ink_bottom, f"hhea descent {tt['hhea'].descent} > ink bottom {ink_bottom}"
    assert tt["OS/2"].sTypoAscender >= ink_top, f"typo ascender {tt['OS/2'].sTypoAscender} < ink top {ink_top}"
    assert tt["OS/2"].sTypoDescender <= ink_bottom, f"typo descender {tt['OS/2'].sTypoDescender} > ink bottom {ink_bottom}"
    assert tt["OS/2"].usWinAscent >= ink_top, f"WinAscent {tt['OS/2'].usWinAscent} < ink top {ink_top}"
    assert tt["OS/2"].usWinDescent >= abs(ink_bottom), f"WinDescent {tt['OS/2'].usWinDescent} < |ink bottom| {abs(ink_bottom)}"
    print(f"  metrics cover ink: top={ink_top} bottom={ink_bottom} "
          f"hhea={tt['hhea'].ascent}/{tt['hhea'].descent} "
          f"typo={tt['OS/2'].sTypoAscender}/{tt['OS/2'].sTypoDescender} "
          f"win={tt['OS/2'].usWinAscent}/{tt['OS/2'].usWinDescent}")

    # variant bottoms carry a normal advance (not zero like the tops)
    hmtx = tt["hmtx"]
    for n in ("l_cc", "r_cc", "w_cc", "y_cc", "s_cc",
              "z_dropR", "z_dropL", "z_shift", "z_dropBoth"):
        assert hmtx[n][0] > 0, f"{n} has zero advance"
    print("  cluster bounds/advance checks passed")


if __name__ == "__main__":
    out, join_examples = build()
    print("--- uharfbuzz shape check ---")
    verify(out)
    print("--- render test ---")
    render_test.check(out, [SPELLINGS[k][0] for k in SOUND_KEYS],
                      extra=join_examples,
                      update="--update-golden" in sys.argv[1:])
