#!/usr/bin/env python3
"""Regenerate joins.json from the wiki renderer. Run by hand; needs network.

A join is a stroke from one glyph of a block on into its partner. The rules
live in Module:Avatarian on avatar.fandom.com (by TechFilmer), so instead of
porting them this asks the wiki to render every pair of sounds and records the
strokes it draws. Each entry is "top bottom" (IPA) -> list of rectangles
[slot, x, y, width, height] in viewBox units of that slot's box (100 units =
one consonant box, x = left edge of the box).
"""
import json
import os
import re
import urllib.parse
import urllib.request

import build_font as bf

API = "https://avatar.fandom.com/api.php"
# sounds whose IPA symbol is a different sound in the template's readable codes
CODE = {"u": "oo", "j": "y", "e": "ey", "i": "ee", "ʌ": "u", "∅": "nul"}
MARKS = {"0", "1", "2", "3", "4", "5", "6", "7", "8", "9", ".", ",", "?", "!",
         "--", ":", "'"}
EM = 0.0125                   # one viewBox unit in the stylesheet's em
STROKE = 13


def render(pairs):
    """-> one block markup string per (top, bottom) pair."""
    text = "\n\n".join("<div>{{avatarian|%s %s}}</div>"
                       % tuple(CODE.get(s, s) for s in pair) for pair in pairs)
    data = urllib.parse.urlencode(dict(
        action="parse", text=text, contentmodel="wikitext", prop="text",
        format="json", formatversion=2, disablelimitreport=1)).encode()
    request = urllib.request.Request(API, data, {"User-Agent": "avatarian-font"})
    with urllib.request.urlopen(request, timeout=90) as reply:
        html = json.load(reply)["parse"]["text"]
    blocks = re.findall(r"<div>(.*?)</div>", html, re.S)
    assert len(blocks) == len(pairs), f"{len(blocks)} blocks for {len(pairs)} pairs"
    return blocks


def joins(block):
    out = []
    bottom = block.index("av-slot-bottom")
    for m in re.finditer(r'<span class="av-join([^"]*)" style="([^"]*)"', block):
        slot = "bottom" if m.start() > bottom else "top"
        style = {k: float(v) / EM for k, v in
                 re.findall(r"([a-z-]+):(-?[\d.]+)em", m.group(2))}
        column = re.search(r"av-jx-(\d+)", m.group(1))
        if column:                              # a vertical stem
            x = int(column.group(1)) - STROKE / 2
            w, h = STROKE, style["height"]
        else:                                   # the bar across a mouth
            x = 50 + style["margin-left"]
            w, h = style["width"], style["height"]
        out.append([slot, round(x, 2), round(style["top"], 2),
                    round(w, 2), round(h, 2)])
    return out


def main():
    sounds = [ipa for ipa, _ in bf.MAPPING.values() if ipa not in MARKS] + ["∅"]
    pairs = [(a, b) for a in sounds for b in sounds]
    table = {}
    for i in range(0, len(pairs), 80):
        chunk = pairs[i:i + 80]
        for pair, block in zip(chunk, render(chunk)):
            found = joins(block)
            if found:
                table[" ".join(pair)] = found
    path = os.path.join(bf.HERE, "joins.json")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("{\n" + ",\n".join(
            f"{json.dumps(k, ensure_ascii=False)}: {json.dumps(v)}"
            for k, v in table.items()) + "\n}\n")
    print(f"wrote {path}: {len(table)} of {len(pairs)} pairs have joins")


if __name__ == "__main__":
    main()
