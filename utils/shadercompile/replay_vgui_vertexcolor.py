#!/usr/bin/env python3
"""Replay the known VGUI vertex-color/material stage and render a comparison PNG.

This is a CPU-side model, not an OpenGL/Mali emulator. It reads real static
combo signatures from a game VCS file, applies the engine's index split, and
illustrates the shader equation: sampled texture multiplied by the selected
vertex/modulation color. Requires Pillow for image output.
"""
import argparse
import struct
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from inspect_vcs_combos import decompress_vcs_combo, d3d9_vertex_input_usages


def load_vcs(source: Path, member: str | None = None):
    if zipfile.is_zipfile(source):
        with zipfile.ZipFile(source) as archive:
            if member is None:
                member = "unlitgeneric_vs20.vcs"
            raw = archive.read(member)
    else:
        raw = source.read_bytes()
    version, total, dynamic, _flags, _centroid, count, _crc = struct.unpack_from("<7I", raw)
    recs = [struct.unpack_from("<2I", raw, 28 + i * 8) for i in range(count)]
    signatures = {}
    for i in range(count - 1):
        combo_id, start = recs[i]
        code = decompress_vcs_combo(raw, start, recs[i + 1][1])
        signatures[combo_id] = d3d9_vertex_input_usages(code)
    return version, total, dynamic, signatures


def rgb_hex(rgba):
    return "#%02x%02x%02x" % rgba[:3]


def shader_sample(texture_rgba, modulation_rgba, vertex_rgba, consumes_color):
    """Model pixel = texture * interpolated color from unlitgeneric_ps2x.fxc."""
    vertex = vertex_rgba if consumes_color else (1.0, 1.0, 1.0, 1.0)
    out = tuple(texture_rgba[i] * modulation_rgba[i] * vertex[i] for i in range(4))
    return tuple(max(0, min(255, round(component * 255))) for component in out)


def render_png(destination: Path, source: Path, member: str | None):
    version, total, dynamic, signatures = load_vcs(source, member)
    runtime_id = 8 // dynamic
    intended = next((combo for combo, usages in signatures.items() if "COLOR0" in usages), None)
    consumes_runtime_color = "COLOR0" in signatures.get(runtime_id, set())
    print(f"VCS v{version}, total={total}, dynamic={dynamic}; index 8 selects static ID {runtime_id}")
    print(f"static ID {runtime_id} has COLOR0={consumes_runtime_color}; COLOR0 variant={intended}")

    texture_white = (1.0, 1.0, 1.0, 1.0)
    modulation_white = (1.0, 1.0, 1.0, 1.0)
    vertex_tint = (83 / 255.0, 107 / 255.0, 143 / 255.0, 1.0)
    correct_fill = shader_sample(texture_white, modulation_white, vertex_tint, True)
    cache_fill = shader_sample(texture_white, modulation_white, vertex_tint, consumes_runtime_color)
    glyph_mask = (1.0, 1.0, 1.0, 0.55)
    glyph_correct = shader_sample(glyph_mask, modulation_white, (1.0, 1.0, 1.0, 1.0), True)
    glyph_cache = shader_sample(glyph_mask, modulation_white, (1.0, 1.0, 1.0, 1.0), consumes_runtime_color)
    assert glyph_correct == glyph_cache  # a white glyph tint does not vanish when COLOR0 is omitted
    print(f"sample white-texture vertex tint: expected={correct_fill}, cache-selected={cache_fill}")
    print(f"sample white glyph with 55% atlas alpha: correct={glyph_correct}, cache-selected={glyph_cache}")

    W, H = 1400, 760
    img = Image.new("RGB", (W, H), "#090b10")
    d = ImageDraw.Draw(img)
    regular = ImageFont.load_default(size=17)
    small = ImageFont.load_default(size=14)
    bold = ImageFont.load_default(size=21)
    title = ImageFont.load_default(size=30)
    d.text((40, 28), "VGUI vertex-color replay: what this mismatch can explain", font=title, fill="#f3f5fa")
    d.text((40, 67), "CPU model using the supplied game VCS payload and texture x interpolated-color shader path", font=regular, fill="#b9c1d0")

    x_positions = [40, 380, 720, 1060]
    headings = ["Correct COLOR0 variant", "Runtime split in supplied cache", "Missing texture/material", "Fragments dropped / hidden"]
    subtitles = [f"VCS static ID {intended}: COLOR0 present", f"index 8 / dynamic {dynamic} -> static ID {runtime_id}", "A real content lookup failure", "zero alpha, clip, or bad target"]
    for x, head, sub in zip(x_positions, headings, subtitles):
        d.rounded_rectangle((x, 125, x + 320, 570), radius=14, fill="#151923", outline="#3c4352", width=2)
        d.text((x + 18, 145), head, font=bold, fill="#f3f5fa")
        d.text((x + 18, 176), sub, font=small, fill="#aeb7c7")

    # Case 1: vertex color is consumed; texture and tint both contribute.
    x = x_positions[0]
    d.rounded_rectangle((x + 35, 245, x + 285, 355), radius=8, fill=rgb_hex(correct_fill), outline="#d5dae3", width=2)
    d.rounded_rectangle((x + 48, 260, x + 76, 288), radius=4, fill="#f8d54a")
    d.text((x + 91, 258), "PLAY", font=title, fill="#ffffff")
    d.text((x + 40, 385), "Vertex tint applied", font=regular, fill="#e3e8f0")
    d.text((x + 40, 418), "Glyph texture alpha preserved", font=small, fill="#9ca7b9")

    # Case 2: absent COLOR0 input removes vertex tint, but not the draw itself.
    x = x_positions[1]
    d.rounded_rectangle((x + 35, 245, x + 285, 355), radius=8, fill=rgb_hex(cache_fill), outline="#d5dae3", width=2)
    d.rounded_rectangle((x + 48, 260, x + 76, 288), radius=4, fill="#f8d54a")
    d.text((x + 91, 258), "PLAY", font=title, fill="#ffffff")
    d.text((x + 40, 385), "Tint ignored; quad still draws", font=regular, fill="#e3e8f0")
    d.text((x + 40, 418), "White label blends into white fill", font=small, fill="#9ca7b9")

    # Case 3: missing material produces the familiar checkerboard.
    x = x_positions[2]
    d.rounded_rectangle((x + 35, 235, x + 285, 365), radius=6, fill="#291b37", outline="#d5dae3", width=2)
    for row in range(6):
        for col in range(12):
            color = "#ff00d4" if (row + col) % 2 == 0 else "#311c48"
            d.rectangle((x + 41 + col * 20, 241 + row * 20, x + 60 + col * 20, 260 + row * 20), fill=color)
    d.text((x + 40, 385), "Matches the missing icons", font=regular, fill="#e3e8f0")
    d.text((x + 40, 418), "Doesn't explain the blank modal", font=small, fill="#9ca7b9")

    # Case 4: later pipeline failure can eliminate every fragment.
    x = x_positions[3]
    d.rectangle((x + 35, 235, x + 285, 365), fill="#000000", outline="#303642", width=2)
    d.text((x + 40, 385), "Can produce an all-black region", font=regular, fill="#e3e8f0")
    d.text((x + 40, 418), "Later than vertex-tint selection", font=small, fill="#9ca7b9")

    d.line((40, 610, 1360, 610), fill="#343b48", width=2)
    d.text((40, 635), "Key result: the wrong COLOR0 combo loses per-vertex tint/alpha; texture alpha remains and white modulation still draws it.", font=regular, fill="#dce4ef")
    d.text((40, 665), "So this mismatch alone does not reproduce the completely black menu/dialog; inspect the shared VGUI shader and GL output state next.", font=regular, fill="#dce4ef")
    d.text((40, 710), "Schematic CPU render, not an Android GPU capture. The shared VGUI shader's own VCS is not in this two-file zip.", font=small, fill="#9ca7b9")
    destination.parent.mkdir(parents=True, exist_ok=True)
    img.save(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vcs_or_zip", type=Path)
    parser.add_argument("output_png", type=Path)
    parser.add_argument("--member", default="unlitgeneric_vs20.vcs", help="VCS member name when input is a zip")
    args = parser.parse_args()
    render_png(args.output_png, args.vcs_or_zip, args.member)


if __name__ == "__main__":
    main()
