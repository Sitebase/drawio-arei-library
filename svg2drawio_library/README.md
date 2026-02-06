# SVG → diagrams.net / draw.io Custom Library (with Editable Text)

This repository contains a Python script that recursively converts a folder of `.svg` files into a **diagrams.net / draw.io custom library** (`.xml` / `<mxlibrary>`).  
SVGs that contain text are imported as **groups** where text becomes **editable draw.io labels** (not baked into the image).

## What it does

- Recursively scans an input directory for `**/*.svg`
- Generates a draw.io / diagrams.net **custom shape library** in the official `<mxlibrary>…</mxlibrary>` JSON format
- For SVGs **without text**: creates a library entry as an `mxGraphModel` containing a single image cell
- For SVGs **with text**:
  - Removes `<text>` nodes from the background SVG
  - Embeds the remaining SVG as an image
  - Creates editable `mxCell` text labels on top (based on the SVG text bounding rectangles)
  - Preserves approximate font size, alignment, and position
- Supports many Visio-style exported SVGs where text styling is defined via CSS classes in `<style>`

## Key features

### ✅ Editable text
If an SVG contains `<text>`, the output library shape uses:
- a **background SVG image** (text stripped)
- separate **editable text labels** (double‑click to edit)

### ✅ CSS class support (`<style>`)
Many SVG exports use styles like:
```css
.st3 { font-size:0.416656em; fill:#000; }
```
The script resolves these class rules and applies them when building draw.io labels.

### ✅ Correct SVG transform handling (including vertical labels)
SVG transforms are applied in the correct order.  
Vertical text is detected (±90° rotations) and rendered as vertical text in draw.io.

### ✅ Reliable sizing
The library entries are produced using `xml` (compressed `mxGraphModel`) for **all** shapes, so the inserted size follows the explicit `mxGeometry (w/h)`.

## Requirements

- Python 3.9+ (no external dependencies)

## Usage

### Basic
```bash
python svg2drawio_library.py /path/to/svg-folder out_library.xml
```

### Control default inserted size
Scale shapes so the **largest side** becomes `80` (default):
```bash
python svg2drawio_library.py ./icons library.xml --size 80 --scale-mode fit
```

Only scale down (never enlarge smaller icons):
```bash
python svg2drawio_library.py ./icons library.xml --size 80 --scale-mode cap
```

Disable scaling (keep SVG viewBox units):
```bash
python svg2drawio_library.py ./icons library.xml --size 0 --scale-mode none
```

### Naming entries
Use relative path as the title (default):
```bash
python svg2drawio_library.py ./icons library.xml --title-mode relpath
```

Use filename only:
```bash
python svg2drawio_library.py ./icons library.xml --title-mode name
```

### Debug extracted label boxes
```bash
python svg2drawio_library.py ./icons library.xml --debug
```

## Importing into diagrams.net / draw.io

1. Open diagrams.net (draw.io)
2. **File → Open Library from → Device…**
3. Select the generated `out_library.xml`
4. The library appears in the left sidebar

## Notes / limitations

- The script targets typical icon/symbol SVGs and Visio-like exports.
- Editable text positioning is based on the SVG structure (commonly a sibling invisible `<rect>` defining the text box).  
  If an SVG uses very complex text layout (text-on-path, `foreignObject`, heavy baseline rules), results may vary.
- Embedded SVG is stored as an **image cell**; text is editable and sits on top as separate labels.

## Typical workflows

- Convert a large icon set into a reusable draw.io library
- Export symbols from Visio (or similar) as SVG and turn them into draw.io shapes
- Maintain a source-of-truth folder of SVGs and regenerate the library as part of CI/release

## License

MIT.
