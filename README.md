# Avatarian

An unofficial fan font for the script seen in *Avatar Aang: The Last Airbender* and *Avatar: Seven Havens*. Type sounds in X-SAMPA or IPA, and the font arranges them into stacked blocks.

![Sample words set in Avatarian](docs/sample.png)

- **Try it:** [Open the live demo](https://phygon.github.io/avatarian-font/)
- **Download it:** [Get the latest release](https://github.com/Phygon/avatarian-font/releases) — includes `Avatarian.otf` for desktop use and `Avatarian.woff2` for websites.

## Quick start

Type how a word *sounds*, not how it is spelled: “Tom” is `tAm`. Each sound has a keyboard spelling (X-SAMPA, a way to write phonetic symbols in plain characters) and a phonetic symbol (IPA); both work. See the [spelling chart](#spelling).

### On your system

Download `Avatarian.otf` from the [releases page](https://github.com/Phygon/avatarian-font/releases) and install it.

- **Linux:** `mkdir -p ~/.local/share/fonts && cp Avatarian.otf ~/.local/share/fonts/ && fc-cache -f`
- **macOS or Windows:** Double-click `Avatarian.otf` to install it.

Then select “Avatarian” as the font in your app (restart the app if it is not listed) and type `k@tAr\@` — six sounds arranged in three stacked blocks, spelling “Katara.”

### On a web page

Put `Avatarian.woff2` next to your web page, then add:

```css
@font-face {
    font-family: "Avatarian";
    src: url("Avatarian.woff2") format("woff2");
}

.avatarian {
    font-family: "Avatarian";
}
```

Then wrap the spelling in an element with that class:

```html
<p>Her name is <span class="avatarian">k@tAr\@</span>.</p>
```

To show single glyphs instead of blocks, add one line to the rule:

```css
.avatarian {
    font-family: "Avatarian";
    font-feature-settings: "liga" 0, "flat" 1;
}
```

## Spelling

Type a sound in either X-SAMPA or IPA. The longest matching spelling wins, so `tS` is one sound, not `t` plus `S`.

![All 39 sounds with their spellings and example words](docs/sounds.png)

Where the two spellings differ:

| X-SAMPA | `dZ` | `r\` | `tS` | `N` | `T` | `D` | `S` | `Z` |
|---|---|---|---|---|---|---|---|---|
| IPA | `dʒ` | `ɹ` | `tʃ` | `ŋ` | `θ` | `ð` | `ʃ` | `ʒ` |

| X-SAMPA | `{` | `A` | `E` | `I` | `U` | `oU` | `O` | `V` | `aU` | `aI` | `OI` | `@` |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| IPA | `æ` | `ɑ` | `ɛ` | `ɪ` | `ʊ` | `oʊ` | `ɔ` | `ʌ` | `aʊ` | `aɪ` | `ɔɪ` | `ə` |

`∅` or `~` is the empty sound. A word with an odd number of sounds is completed with it automatically. Digits, common punctuation and the possessive apostrophe have their own glyphs; stress and length marks are not displayed.

In web pages, type `T` instead of `θ`: browsers treat `θ` as Greek text, so it does not pair into a block.

## How it works

Sounds are placed in pairs, one in the top half of a block and one in the bottom. Shapes adjust to their partner where needed. You type ordinary text; the font handles the layout. See [the font model](docs/FONT.md) (for developers) for details.

## For contributors

### What’s in this repository?

- `source/` – original glyph artwork and its license files
- `build_font.py`, `build_full_set.py` – build and test the font
- `joins.json` – strokes that run from one glyph into its partner
- `fetch_joins.py` – regenerates `joins.json` from the wiki renderer
- `render_test.py`, `tests/golden.png` – golden-image render test
- `docs/` – live demo, its template, and [the font model](docs/FONT.md)
- `build/` – generated files; the fonts are published as release downloads

### Building the font

Requires Python 3.11.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python build_full_set.py
```

The build creates `build/Avatarian.otf` and `build/Avatarian.woff2`, updates the demo page, and runs checks on the font’s shapes and rendering.

The render test compares the glyphs with `tests/golden.png` and writes `build/render_diff.png` when they differ. If the change is intended, run `.venv/bin/python build_full_set.py --update-golden`, look at the new image, and commit it.

## Licenses

The build scripts, workflows, and demo template use the MIT License; see `LICENSE`. Parts derived from TechFilmer’s toolkit are credited in [`THIRD-PARTY-NOTICES.md`](THIRD-PARTY-NOTICES.md). The generated font is licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/): credit “Avatarian font by Thomas Gritzan, based on the Avatarian toolkit by TechFilmer (https://avatarian.techfilmer.com)”. The original artwork and its data have separate license files in `source/`.

This project is not affiliated with or endorsed by the rights holders. Neither license grants rights to the Avatar franchise or its trademarks; check franchise rights before commercial use.
