#!/usr/bin/env python3
"""Geometry and mapping library for the Avatarian font.

Imported by build_full_set.py, which assembles the font (glyphs, GSUB,
metadata, compile). This module owns only the SVG -> filled-contour geometry
and the sound MAPPING.

Pipeline: SVG strokes -> shapely buffers (square caps / miter joins, matching
stroke-linecap="square" stroke-linejoin="miter") -> filled contours.

Mapping: MAPPING assigns each sound and mark an internal ASCII key, its IPA
spelling and its source file (names follow source/glyph_manifest.json). The
keys are not what the user types: build_full_set.py accepts X-SAMPA and IPA
spellings for the sounds and puts only the marks on their ASCII codepoints.

PUA: each key has a Private Use codepoint (U+E020+, MAPPING order). Sound
glyphs are reachable directly only there; marks are mapped to both.
build/pua_map.json records the key->PUA table written by build_full_set.py.

Design fidelity:
- Uniform scale for every glyph. The lattice is shared: the first five lattice
  rows sit at svg y=18..82 for BOTH the 100-unit letters and the 164-unit marks,
  so one linear transform aligns them.
- Baseline at the consonant ink bottom, so letters rest on the baseline.
- Proportional advance (= viewBox width * scale), like the site renderer.
"""
import io
import os
import re

import svgpathtools
from shapely.geometry import (LineString, Point, Polygon, MultiPolygon,
                              GeometryCollection)
from shapely.ops import unary_union

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "source")
OUT = os.path.join(HERE, "build")
os.makedirs(OUT, exist_ok=True)

# ---------------------------------------------------------------- metrics ---
UPM = 1000               # units per em
SCALE = 7.0              # font units per svg unit (uniform for all glyphs)
BASELINE_SVG_Y = 86.5    # svg y mapped to font y=0 (consonant ink bottom)
SIDE_BEARING = 0.0       # extra advance padding
# PUA base for the dual mapping, above U+E000/E001 (nulls). Assigned in
# MAPPING order from here.
PUA_BASE = 0xE020

# internal key -> (IPA, glyph file)
MAPPING = {
    # consonants: 18 direct (lower)
    "p": ("p", "p.svg"),    "b": ("b", "b.svg"),    "t": ("t", "t.svg"),
    "d": ("d", "d.svg"),    "k": ("k", "k.svg"),    "g": ("g", "g.svg"),
    "m": ("m", "m.svg"),    "n": ("n", "n.svg"),    "f": ("f", "f.svg"),
    "v": ("v", "v.svg"),    "s": ("s", "s.svg"),    "z": ("z", "z.svg"),
    "h": ("h", "h.svg"),    "w": ("w", "w.svg"),    "y": ("j", "y.svg"),
    "j": ("dʒ", "j_dz.svg"), "r": ("ɹ", "r.svg"),   "l": ("l", "l.svg"),
    # consonants: 6 via Shift (X-SAMPA-coincident)
    "C": ("tʃ", "ch.svg"),  "N": ("ŋ", "ng.svg"),   "T": ("θ", "th.svg"),
    "D": ("ð", "dh.svg"),   "S": ("ʃ", "sh.svg"),   "Z": ("ʒ", "zh.svg"),
    # vowels: 15
    "a": ("æ", "ae.svg"),   "A": ("ɑ", "ah.svg"),   "e": ("e", "ei.svg"),
    "E": ("ɛ", "eh.svg"),   "i": ("i", "i.svg"),     "I": ("ɪ", "ih.svg"),
    "u": ("u", "uu.svg"),   "U": ("ʊ", "oo.svg"),   "o": ("oʊ", "ow.svg"),
    "O": ("ɔ", "aw.svg"),   "V": ("ʌ", "uh.svg"),   "W": ("aʊ", "au.svg"),
    "Y": ("aɪ", "ai.svg"),  "Q": ("ɔɪ", "oi.svg"),  "@": ("ə", "schwa.svg"),
    # digits (mark_full)
    "0": ("0", "zero.svg"), "1": ("1", "one.svg"),  "2": ("2", "two.svg"),
    "3": ("3", "three.svg"), "4": ("4", "four.svg"), "5": ("5", "five.svg"),
    "6": ("6", "six.svg"),  "7": ("7", "seven.svg"), "8": ("8", "eight.svg"),
    "9": ("9", "nine.svg"),
    # punctuation (mark_full); '-' renders the hyphen glyph
    ".": (".", "period.svg"), ",": (",", "comma.svg"), "?": ("?", "question.svg"),
    "!": ("!", "exclamation.svg"), "-": ("--", "hyphen.svg"),
    ":": (":", "colon.svg"), "'": ("'", "possessive.svg"),
}

NAME_OVERRIDE = {
    "@": "at", "0": "zero", "1": "one", "2": "two", "3": "three", "4": "four",
    "5": "five", "6": "six", "7": "seven", "8": "eight", "9": "nine",
    ".": "period", ",": "comma", "?": "question", "!": "exclamation", "-": "hyphen",
    ":": "colon", "'": "possessive",
}


def glyph_name(key, cp):
    if isinstance(key, str) and key in NAME_OVERRIDE:
        return NAME_OVERRIDE[key]
    if isinstance(key, str) and re.fullmatch(r"[A-Za-z]", key):
        return key
    return "u%04X" % cp


# ------------------------------------------------------------- geometry -----
def sample_path(path):
    """Sample one svgpathtools Path (a single subpath) into (x, y) points."""
    pts = []
    for seg in path:
        if type(seg).__name__ == "Line":
            seg_pts = [seg.point(0.0), seg.point(1.0)]
        else:
            n = max(8, min(64, int(seg.length() * 1.5)))
            seg_pts = [seg.point(i / (n - 1)) for i in range(n)]
        if pts and seg_pts and abs(pts[-1] - seg_pts[0]) < 1e-9:
            seg_pts = seg_pts[1:]
        pts.extend(seg_pts)
    return [(p.real, p.imag) for p in pts]


# Display stroke weight, in svg units. The source SVGs carry 9, but the
# wiki's CSS masks render at 13; buffering at 13 matches the wiki's look
# (counters stay open). Dots are unaffected: they are filled discs.
STROKE_WIDTH = 13.0


def build_geometry(svg_text):
    """Union of buffered strokes + filled dots -> one shapely geometry."""
    paths, attrs, _svg = svgpathtools.svg2paths2(io.StringIO(svg_text))
    half = STROKE_WIDTH / 2.0
    pieces = []
    for path, a in zip(paths, attrs):
        # dots are <circle stroke="none">: svg2paths2 turns them into paths too,
        # and stroking those would fatten the dot by the root stroke-width.
        # They get their fill disc below; skip the stroke buffer.
        if (a or {}).get("stroke") == "none":
            continue
        pts = sample_path(path)
        if len(pts) >= 2:
            pieces.append(LineString(pts).buffer(half, cap_style="square",
                                                join_style="mitre"))
    for cm in re.finditer(r'<circle cx="([\d.]+)" cy="([\d.]+)" r="([\d.]+)"',
                          svg_text):
        cx, cy, r = float(cm.group(1)), float(cm.group(2)), float(cm.group(3))
        pieces.append(Point(cx, cy).buffer(r, resolution=48))
    if not pieces:
        return None
    return unary_union(pieces)


def geom_contours(geom):
    """Every ring (exterior + holes) as a list of (x, y)."""
    polys = []
    if isinstance(geom, Polygon):
        polys.append(geom)
    elif isinstance(geom, MultiPolygon):
        polys.extend(geom.geoms)
    elif isinstance(geom, GeometryCollection):
        polys.extend(g for g in geom.geoms if isinstance(g, Polygon))
    out = []
    for poly in polys:
        if poly.is_empty or poly.area <= 0:
            continue
        out.append(list(poly.exterior.coords))
        for interior in poly.interiors:
            out.append(list(interior.coords))
    return out


def to_font(xy):
    """svg (x,y) -> font (x,y): uniform scale, y-flip, baseline anchor."""
    return [(x * SCALE, (BASELINE_SVG_Y - y) * SCALE) for x, y in xy]


def dedupe_ring(ring):
    """Drop the duplicated closing point of a closed ring."""
    if len(ring) > 1 and ring[0] == ring[-1]:
        return ring[:-1]
    return ring


