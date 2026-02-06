#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
svg2drawio_library.py

Version 3

Recursively converts SVG files into a diagrams.net / draw.io custom library (.xml).

Fixes vs v2:
- Correct SVG transform order (SVG transform lists are applied right-to-left -> matrix multiply on the RIGHT).
- Fix label drift by overriding mxText default spacing (default spacing=2) via spacing=0 + spacingTop/Left/...=0.
- Detect 90° rotated text and render it as vertical text using horizontal=0 (mxText vertical text), keeping it editable.
  For +90° cases we additionally set rotation=180 (because mxText verticalTextRotation is -90 by default).

This is tuned for Visio-like SVG exports where each <text> has a sibling invisible <rect> describing the text box.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import re
import sys
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote
import xml.etree.ElementTree as ET


def local_name(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def parse_style(style: Optional[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not style:
        return out
    for part in style.split(";"):
        part = part.strip()
        if not part or ":" not in part:
            continue
        k, v = part.split(":", 1)
        out[k.strip()] = v.strip()
    return out


def extract_css_class_styles(svg_root: ET.Element) -> Dict[str, Dict[str, str]]:
    css = ""
    for el in svg_root.iter():
        if local_name(el.tag) == "style" and el.text:
            css += "\n" + el.text

    css = css.replace("<![CDATA[", "").replace("]]>", "")
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)

    class_styles: Dict[str, Dict[str, str]] = {}
    for m in re.finditer(r"\.([A-Za-z0-9_-]+)\s*\{([^}]*)\}", css):
        cls = m.group(1)
        body = m.group(2)
        class_styles[cls] = parse_style(body)
    return class_styles


def classes_of(el: ET.Element) -> List[str]:
    cls = el.attrib.get("class", "")
    return [c for c in re.split(r"\s+", cls.strip()) if c]


def resolved_props(el: ET.Element, class_styles: Dict[str, Dict[str, str]]) -> Dict[str, str]:
    props: Dict[str, str] = {}
    for c in classes_of(el):
        props.update(class_styles.get(c, {}))
    props.update(parse_style(el.attrib.get("style")))
    for k, v in el.attrib.items():
        if k in ("fill", "stroke", "font-size", "font-family", "text-anchor", "writing-mode"):
            props[k] = v
    return props


def parse_length(val: Optional[str], *, base_font: Optional[float] = None, percent_ref: Optional[float] = None) -> Optional[float]:
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None

    if s.endswith("%"):
        if percent_ref is None:
            return None
        try:
            return float(s[:-1]) * percent_ref / 100.0
        except ValueError:
            return None

    m = re.match(r"^([+-]?\d*\.?\d+(?:[eE][+-]?\d+)?)([a-zA-Z]*)$", s)
    if not m:
        return None

    num = float(m.group(1))
    unit = m.group(2).lower()

    if unit in ("", "px"):
        return num
    if unit == "pt":
        return num * 96.0 / 72.0
    if unit == "pc":
        return num * 96.0 / 6.0
    if unit == "mm":
        return num * 96.0 / 25.4
    if unit == "cm":
        return num * 96.0 / 2.54
    if unit == "in":
        return num * 96.0
    if unit in ("em", "rem"):
        base = base_font if base_font is not None else 12.0
        return num * base

    return num


def get_viewbox(svg_root: ET.Element) -> Tuple[float, float, float, float]:
    vb = svg_root.attrib.get("viewBox") or svg_root.attrib.get("viewbox")
    if vb:
        parts = [p for p in re.split(r"[,\s]+", vb.strip()) if p]
        if len(parts) == 4:
            try:
                minx, miny, w, h = map(float, parts)
                if w > 0 and h > 0:
                    return minx, miny, w, h
            except ValueError:
                pass

    w = parse_length(svg_root.attrib.get("width"))
    h = parse_length(svg_root.attrib.get("height"))
    if w and h and w > 0 and h > 0:
        return 0.0, 0.0, float(w), float(h)

    return 0.0, 0.0, 100.0, 100.0


def build_parent_map(root: ET.Element) -> Dict[ET.Element, ET.Element]:
    pm: Dict[ET.Element, ET.Element] = {}
    for p in root.iter():
        for c in list(p):
            pm[c] = p
    return pm


Matrix = Tuple[float, float, float, float, float, float]


def mat_identity() -> Matrix:
    return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mat_mul(m1: Matrix, m2: Matrix) -> Matrix:
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    a = a1 * a2 + c1 * b2
    b = b1 * a2 + d1 * b2
    c = a1 * c2 + c1 * d2
    d = b1 * c2 + d1 * d2
    e = a1 * e2 + c1 * f2 + e1
    f = b1 * e2 + d1 * f2 + f1
    return (a, b, c, d, e, f)


def mat_apply(m: Matrix, x: float, y: float) -> Tuple[float, float]:
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


def mat_scale_factor(m: Matrix) -> float:
    a, b, c, d, _, _ = m
    sx = math.hypot(a, b)
    sy = math.hypot(c, d)
    return (sx + sy) / 2.0


def mat_rotation_deg(m: Matrix) -> float:
    a, b, _, _, _, _ = m
    if abs(a) < 1e-12 and abs(b) < 1e-12:
        return 0.0
    ang = math.degrees(math.atan2(b, a))
    while ang <= -180:
        ang += 360
    while ang > 180:
        ang -= 360
    return ang


def parse_transform(transform: Optional[str]) -> Matrix:
    """Parse SVG transform attribute.

    IMPORTANT: SVG transform lists are applied right-to-left.
    The simplest correct way is to multiply matrices on the RIGHT while scanning left-to-right.
    """
    if not transform:
        return mat_identity()

    funcs = re.findall(r"([a-zA-Z]+)\s*\(([^)]*)\)", transform)
    if not funcs:
        return mat_identity()

    M = mat_identity()
    for name, argstr in funcs:
        name = name.strip().lower()
        nums = [float(x) for x in re.split(r"[,\s]+", argstr.strip()) if x]

        Ti = mat_identity()
        if name == "matrix" and len(nums) == 6:
            Ti = (nums[0], nums[1], nums[2], nums[3], nums[4], nums[5])
        elif name == "translate" and len(nums) >= 1:
            tx = nums[0]
            ty = nums[1] if len(nums) >= 2 else 0.0
            Ti = (1.0, 0.0, 0.0, 1.0, tx, ty)
        elif name == "scale" and len(nums) >= 1:
            sx = nums[0]
            sy = nums[1] if len(nums) >= 2 else sx
            Ti = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif name == "rotate" and len(nums) >= 1:
            ang = math.radians(nums[0])
            c = math.cos(ang)
            s = math.sin(ang)
            R = (c, s, -s, c, 0.0, 0.0)
            if len(nums) >= 3:
                cx, cy = nums[1], nums[2]
                T1 = (1.0, 0.0, 0.0, 1.0, cx, cy)
                T2 = (1.0, 0.0, 0.0, 1.0, -cx, -cy)
                Ti = mat_mul(T1, mat_mul(R, T2))
            else:
                Ti = R

        # SVG order: multiply on the RIGHT
        M = mat_mul(M, Ti)

    return M


def cumulative_transform(el: ET.Element, parent_map: Dict[ET.Element, ET.Element]) -> Matrix:
    chain: List[ET.Element] = []
    cur = el
    while True:
        chain.append(cur)
        if cur not in parent_map:
            break
        cur = parent_map[cur]
    chain.reverse()

    M = mat_identity()
    for node in chain:
        M = mat_mul(M, parse_transform(node.attrib.get("transform")))
    return M


def extract_text_value(text_el: ET.Element) -> str:
    tspans = [t for t in text_el if local_name(t.tag) == "tspan"]
    if tspans:
        lines: List[str] = []
        for t in tspans:
            s = "".join(t.itertext()).strip()
            if s:
                lines.append(s)
        if lines:
            return "\n".join(lines)

    raw = "".join(text_el.itertext())
    raw = re.sub(r"\s+", " ", raw).strip()
    return raw


def has_text(svg_root: ET.Element) -> bool:
    for el in svg_root.iter():
        if local_name(el.tag) == "text" and "".join(el.itertext()).strip():
            return True
    return False


def remove_all_text(svg_root: ET.Element) -> None:
    pm = build_parent_map(svg_root)
    texts = [el for el in svg_root.iter() if local_name(el.tag) == "text"]
    for t in texts:
        parent = pm.get(t)
        if parent is not None:
            parent.remove(t)


def clean_svg_for_data_uri(svg_bytes: bytes) -> str:
    txt = svg_bytes.decode("utf-8", errors="replace")
    txt = re.sub(r"^\s*<\?xml[^>]*\?>\s*", "", txt)
    txt = re.sub(r"<!DOCTYPE[^>]*>\s*", "", txt)
    return txt.strip()


def svg_to_data_uri(svg_bytes: bytes) -> str:
    txt = clean_svg_for_data_uri(svg_bytes)
    encoded = quote(txt, safe="-_.!~*'()")
    return "data:image/svg+xml," + encoded


def drawio_compress_xml(xml: str) -> str:
    encoded = quote(xml, safe="-_.!~*'()")
    comp = zlib.compressobj(level=9, wbits=-15)  # raw DEFLATE
    data = comp.compress(encoded.encode("utf-8")) + comp.flush()
    return base64.b64encode(data).decode("ascii")


def escape_html(s: str) -> str:
    return (
        s.replace("&", "&amp;")
         .replace("<", "&lt;")
         .replace(">", "&gt;")
         .replace('"', "&quot;")
         .replace("'", "&#39;")
    )


def fmt(x: float) -> str:
    if abs(x - round(x)) < 1e-6:
        return str(int(round(x)))
    return f"{x:.3f}".rstrip("0").rstrip(".")


def base_model_el() -> ET.Element:
    return ET.Element("mxGraphModel")


def build_mx_model_image(image_data_uri: str, w: float, h: float) -> str:
    model = base_model_el()
    root = ET.SubElement(model, "root")
    ET.SubElement(root, "mxCell", {"id": "0"})
    ET.SubElement(root, "mxCell", {"id": "1", "parent": "0"})

    style = f"shape=image;aspect=fixed;image={image_data_uri};"
    cell = ET.SubElement(root, "mxCell", {"id": "2", "value": "", "style": style, "vertex": "1", "parent": "1"})
    ET.SubElement(cell, "mxGeometry", {"width": fmt(w), "height": fmt(h), "as": "geometry"})

    return ET.tostring(model, encoding="utf-8", method="xml").decode("utf-8")


@dataclass
class Label:
    value: str
    x: float
    y: float
    w: float
    h: float
    font_size: float
    align: str
    font_color: Optional[str]
    font_family: Optional[str]
    vertical: bool
    rotation: float
    spacing_left: float
    spacing_right: float


def normalize_color(val: Optional[str]) -> Optional[str]:
    if not val:
        return None
    s = val.strip()
    if s.lower() in ("none", "transparent"):
        return None
    return s


def find_bbox_rect_for_text(text_el: ET.Element, parent_map: Dict[ET.Element, ET.Element]) -> Optional[ET.Element]:
    parent = parent_map.get(text_el)
    if parent is None:
        return None

    rects = [c for c in list(parent) if local_name(c.tag) == "rect"]
    if not rects:
        return None

    def score(r: ET.Element) -> int:
        fill = (r.attrib.get("fill") or "")
        stroke = (r.attrib.get("stroke") or "")
        st = parse_style(r.attrib.get("style"))
        fill = (st.get("fill", fill) or "").strip().lower()
        stroke = (st.get("stroke", stroke) or "").strip().lower()
        return int(fill == "none") + int(stroke == "none")

    rects_sorted = sorted(rects, key=score, reverse=True)
    return rects_sorted[0]


def extract_labels(svg_root: ET.Element, class_styles: Dict[str, Dict[str, str]], viewbox: Tuple[float, float, float, float], scale: float) -> List[Label]:
    pm = build_parent_map(svg_root)
    minx, miny, vbw, vbh = viewbox

    root_props = resolved_props(svg_root, class_styles)
    base_fs = parse_length(root_props.get("font-size"), base_font=12.0) or 12.0

    labels: List[Label] = []
    for t in svg_root.iter():
        if local_name(t.tag) != "text":
            continue

        value = "".join(t.itertext()).strip()
        value = value if value else extract_text_value(t)
        if not value:
            continue

        props = resolved_props(t, class_styles)
        fs_val = props.get("font-size")
        fs = parse_length(fs_val, base_font=base_fs) if fs_val else base_fs
        if fs is None:
            fs = base_fs

        Mt = cumulative_transform(t, pm)
        sf = mat_scale_factor(Mt)
        fs = fs * sf * scale

        ang = mat_rotation_deg(Mt)
        is_vertical = abs(abs(ang) - 90.0) < 1.0

        # mxText vertical is -90 by default -> if SVG is +90, rotate cell 180 to compensate
        cell_rotation = 0.0
        if is_vertical and ang > 0:
            cell_rotation = 180.0

        anchor = (props.get("text-anchor") or "start").strip().lower()
        if is_vertical:
            align = "center"
        else:
            if anchor == "middle":
                align = "center"
            elif anchor == "end":
                align = "right"
            else:
                align = "left"

        ff = props.get("font-family")
        ff = ff.strip() if ff else None
        fill = normalize_color(props.get("fill"))

        bx = parse_length(t.attrib.get("x"), percent_ref=vbw) or 0.0
        by = parse_length(t.attrib.get("y"), percent_ref=vbh) or 0.0
        bxt, _byt = mat_apply(Mt, bx, by)

        rect = find_bbox_rect_for_text(t, pm)

        spacing_left = 0.0
        spacing_right = 0.0

        if rect is not None:
            rx = parse_length(rect.attrib.get("x"), percent_ref=vbw) or 0.0
            ry = parse_length(rect.attrib.get("y"), percent_ref=vbh) or 0.0
            rw = parse_length(rect.attrib.get("width"), percent_ref=vbw) or 1.0
            rh = parse_length(rect.attrib.get("height"), percent_ref=vbh) or 1.0

            Mr = cumulative_transform(rect, pm)
            corners = [
                mat_apply(Mr, rx, ry),
                mat_apply(Mr, rx + rw, ry),
                mat_apply(Mr, rx, ry + rh),
                mat_apply(Mr, rx + rw, ry + rh),
            ]
            xs = [c[0] for c in corners]
            ys = [c[1] for c in corners]
            minrx, maxrx = min(xs), max(xs)
            minry, maxry = min(ys), max(ys)

            if not is_vertical:
                if align == "left":
                    spacing_left = max(0.0, (bxt - minrx) * scale)
                elif align == "right":
                    spacing_right = max(0.0, (maxrx - bxt) * scale)

        else:
            # fallback: approximate box
            minrx, minry = bxt, 0.0
            maxrx, maxry = bxt + max(1.0, len(value) * fs * 0.6 / max(scale, 1e-9)), fs * 1.2 / max(scale, 1e-9)

        x = (minrx - minx) * scale
        y = (minry - miny) * scale
        w = (maxrx - minrx) * scale
        h = (maxry - minry) * scale

        labels.append(
            Label(
                value=value,
                x=x, y=y, w=w, h=h,
                font_size=fs,
                align=align,
                font_color=fill,
                font_family=ff,
                vertical=is_vertical,
                rotation=cell_rotation,
                spacing_left=spacing_left,
                spacing_right=spacing_right,
            )
        )

    return labels


def build_mx_model_group(bg_data_uri: str, w: float, h: float, labels: List[Label]) -> str:
    model = base_model_el()
    root = ET.SubElement(model, "root")
    ET.SubElement(root, "mxCell", {"id": "0"})
    ET.SubElement(root, "mxCell", {"id": "1", "parent": "0"})

    grp = ET.SubElement(root, "mxCell", {"id": "2", "value": "", "style": "group;", "vertex": "1", "parent": "1"})
    ET.SubElement(grp, "mxGeometry", {"width": fmt(w), "height": fmt(h), "as": "geometry"})

    img_style = f"shape=image;aspect=fixed;image={bg_data_uri};"
    img = ET.SubElement(root, "mxCell", {"id": "3", "value": "", "style": img_style, "vertex": "1", "parent": "2"})
    ET.SubElement(img, "mxGeometry", {"x": "0", "y": "0", "width": fmt(w), "height": fmt(h), "as": "geometry"})

    next_id = 4
    for lab in labels:
        value_html = "<br>".join(escape_html(x) for x in lab.value.split("\n"))

        style_parts = [
            "text",
            "html=1",
            "strokeColor=none",
            "fillColor=none",
            f"fontSize={fmt(lab.font_size)}",
            f"align={lab.align}",
            "verticalAlign=middle",
            "whiteSpace=wrap",
            "resizable=0",
            "rotatable=0",
            "connectable=0",
            # mxText default spacing is 2 -> MUST override, otherwise text drifts
            "spacing=0",
            "spacingTop=0",
            "spacingBottom=0",
            "spacingLeft=0",
            "spacingRight=0",
        ]
        if lab.font_color:
            style_parts.append(f"fontColor={lab.font_color}")
        if lab.font_family:
            style_parts.append(f"fontFamily={lab.font_family}")

        if lab.vertical:
            style_parts.append("horizontal=0")
            if abs(lab.rotation) > 1e-6:
                style_parts.append(f"rotation={fmt(lab.rotation)}")
        else:
            if lab.spacing_left > 0:
                style_parts.append(f"spacingLeft={fmt(lab.spacing_left)}")
            if lab.spacing_right > 0:
                style_parts.append(f"spacingRight={fmt(lab.spacing_right)}")

        style = ";".join(style_parts) + ";"

        cell = ET.SubElement(
            root,
            "mxCell",
            {
                "id": str(next_id),
                "value": value_html,
                "style": style,
                "vertex": "1",
                "parent": "2",
                "connectable": "0",
            },
        )
        ET.SubElement(cell, "mxGeometry", {"x": fmt(lab.x), "y": fmt(lab.y), "width": fmt(lab.w), "height": fmt(lab.h), "as": "geometry"})
        next_id += 1

    return ET.tostring(model, encoding="utf-8", method="xml").decode("utf-8")


def compute_scale(viewbox: Tuple[float, float, float, float], size: float, mode: str) -> float:
    _, _, w, h = viewbox
    m = max(w, h)
    if size <= 0 or m <= 0:
        return 1.0
    if mode == "fit":
        return size / m
    if mode == "cap":
        return min(1.0, size / m)
    return 1.0


def svg_to_entry(svg_path: Path, root_dir: Path, size: float, scale_mode: str, title_mode: str) -> Optional[dict]:
    try:
        raw = svg_path.read_bytes()
    except Exception as e:
        print(f"[WARN] Cannot read {svg_path}: {e}", file=sys.stderr)
        return None

    try:
        ET.register_namespace("", "http://www.w3.org/2000/svg")
        svg_root = ET.fromstring(raw)
    except Exception as e:
        print(f"[WARN] Cannot parse SVG {svg_path}: {e}", file=sys.stderr)
        return None

    class_styles = extract_css_class_styles(svg_root)
    vb = get_viewbox(svg_root)
    scale = compute_scale(vb, size, scale_mode)
    _, _, vbw, vbh = vb
    out_w = vbw * scale
    out_h = vbh * scale

    if title_mode == "name":
        title = svg_path.stem
    else:
        title = str(svg_path.relative_to(root_dir)).replace("\\", "/")
        if title.lower().endswith(".svg"):
            title = title[:-4]

    if has_text(svg_root):
        labels = extract_labels(svg_root, class_styles, vb, scale)

        bg_root = ET.fromstring(raw)
        remove_all_text(bg_root)
        bg_bytes = ET.tostring(bg_root, encoding="utf-8", method="xml")
        bg_uri = svg_to_data_uri(bg_bytes)

        mx = build_mx_model_group(bg_uri, out_w, out_h, labels)
        return {"xml": drawio_compress_xml(mx), "w": round(out_w, 3), "h": round(out_h, 3), "title": title, "aspect": "fixed"}

    img_uri = svg_to_data_uri(raw)
    mx = build_mx_model_image(img_uri, out_w, out_h)
    return {"xml": drawio_compress_xml(mx), "w": round(out_w, 3), "h": round(out_h, 3), "title": title, "aspect": "fixed"}


def main() -> int:
    ap = argparse.ArgumentParser(description="Recursively convert SVGs into a diagrams.net/draw.io custom library (.xml).")

    ap.add_argument("input_dir", type=str, help="Folder to scan recursively for *.svg")
    ap.add_argument("output_file", type=str, help="Output library file, e.g. symbols.xml")

    ap.add_argument("--size", type=float, default=80.0, help="Target max dimension for inserted shapes (default: 80). Use 0 to keep original viewBox units.")
    ap.add_argument("--scale-mode", choices=["fit", "cap", "none"], default="fit", help="fit: scale up/down to exactly --size; cap: only scale down; none: no scaling")
    ap.add_argument("--title-mode", choices=["relpath", "name"], default="relpath", help="relpath: titles are relative paths; name: titles are filenames only")

    args = ap.parse_args()

    root_dir = Path(args.input_dir).expanduser().resolve()
    out_file = Path(args.output_file).expanduser().resolve()

    if not root_dir.exists() or not root_dir.is_dir():
        print(f"[ERR] input_dir not found or not a directory: {root_dir}", file=sys.stderr)
        return 2

    svg_files = sorted(root_dir.rglob("*.svg"))
    if not svg_files:
        print("[WARN] No SVG files found.", file=sys.stderr)

    entries: List[dict] = []
    for p in svg_files:
        entry = svg_to_entry(p, root_dir, args.size, args.scale_mode, args.title_mode)
        if entry:
            entries.append(entry)

    payload = json.dumps(entries, ensure_ascii=False, indent=2)
    out_text = f"<mxlibrary>\n{payload}\n</mxlibrary>\n"
    out_file.write_text(out_text, encoding="utf-8")

    print(f"[OK] Wrote {len(entries)} entries -> {out_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
