import csv
import json
import math
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

KICAD_PYTHON_CANDIDATES = (
    r"C:\Program Files\KiCad\10.0\bin\python.exe",
    r"C:\Program Files\KiCad\9.0\bin\python.exe",
    r"C:\Program Files\KiCad\8.0\bin\python.exe",
    "/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3",
)

try:
    import pcbnew
except ModuleNotFoundError:
    kicad_py = next((p for p in KICAD_PYTHON_CANDIDATES if os.path.exists(p)), None)
    if kicad_py and os.path.abspath(sys.executable) != os.path.abspath(kicad_py):
        sys.exit(subprocess.call([kicad_py, *sys.argv]))
    raise

import segno
import yaml
from svgpathtools import Line, svg2paths

KICAD_CLI_CANDIDATES = (
    r"C:\Program Files\KiCad\10.0\bin\kicad-cli.exe",
    r"C:\Program Files\KiCad\9.0\bin\kicad-cli.exe",
    r"C:\Program Files\KiCad\8.0\bin\kicad-cli.exe",
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli",
)

KICAD_FOOTPRINT_DIRS = (
    r"C:\Program Files\KiCad\10.0\share\kicad\footprints",
    r"C:\Program Files\KiCad\9.0\share\kicad\footprints",
    r"C:\Program Files\KiCad\8.0\share\kicad\footprints",
    "/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints",
)

SVG_NS = "http://www." + "w3.org/2000/svg"
MASK_COLORS = {"black": "#141414", "green": "#008400", "blue": "#003399", "red": "#990000", "white": "#F0F0F0"}
COPPER_HEX = {"#840000", "#C83434", "#D00000"}
GOLD_HEX = "#E5C138"
CARD_BG_HEX = "#1A1A1A"

CIRCLE_SEGMENTS = 24
CURVE_SEGMENTS = 24
EDGE_WIDTH_MM = 0.15
TEXT_THICKNESS_RATIO = 0.16


def mm(val: float) -> int:
    return pcbnew.FromMM(float(val))


def find_kicad_cli() -> str:
    cli = shutil.which("kicad-cli") or next((p for p in KICAD_CLI_CANDIDATES if os.path.exists(p)), None)
    if not cli:
        raise FileNotFoundError("kicad-cli not found on PATH or standard install directories.")
    return cli


def find_footprint_dir() -> str:
    fp_dir = next((p for p in KICAD_FOOTPRINT_DIRS if os.path.isdir(p)), None)
    if not fp_dir:
        raise FileNotFoundError("KiCad footprints directory not found.")
    return fp_dir


def get_or_create_net(board: pcbnew.BOARD, net_name: str) -> pcbnew.NETINFO_ITEM:
    net = board.FindNet(net_name)
    if net is None:
        net = pcbnew.NETINFO_ITEM(board, net_name)
        board.Add(net)
    return net


def add_segment(board: pcbnew.BOARD, layer: int, p1: tuple[float, float], p2: tuple[float, float], width_mm: float) -> None:
    seg = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
    seg.SetLayer(layer)
    seg.SetWidth(mm(width_mm))
    seg.SetStart(pcbnew.VECTOR2I(mm(p1[0]), mm(p1[1])))
    seg.SetEnd(pcbnew.VECTOR2I(mm(p2[0]), mm(p2[1])))
    board.Add(seg)


def add_arc(
    board: pcbnew.BOARD,
    layer: int,
    center: tuple[float, float],
    start: tuple[float, float],
    end: tuple[float, float],
    width_mm: float,
) -> None:
    arc = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_ARC)
    arc.SetLayer(layer)
    arc.SetWidth(mm(width_mm))
    arc.SetCenter(pcbnew.VECTOR2I(mm(center[0]), mm(center[1])))
    arc.SetStart(pcbnew.VECTOR2I(mm(start[0]), mm(start[1])))
    arc.SetEnd(pcbnew.VECTOR2I(mm(end[0]), mm(end[1])))
    board.Add(arc)


def add_track(
    board: pcbnew.BOARD,
    net: pcbnew.NETINFO_ITEM,
    points: list[tuple[float, float]],
    layer: int = pcbnew.F_Cu,
    width_mm: float = 0.25,
) -> None:
    for p1, p2 in zip(points[:-1], points[1:]):
        if math.isclose(p1[0], p2[0], abs_tol=1e-4) and math.isclose(p1[1], p2[1], abs_tol=1e-4):
            continue
        track = pcbnew.PCB_TRACK(board)
        track.SetLayer(layer)
        track.SetNet(net)
        track.SetWidth(mm(width_mm))
        track.SetStart(pcbnew.VECTOR2I(mm(p1[0]), mm(p1[1])))
        track.SetEnd(pcbnew.VECTOR2I(mm(p2[0]), mm(p2[1])))
        board.Add(track)


def add_via(
    board: pcbnew.BOARD,
    net: pcbnew.NETINFO_ITEM,
    pos: tuple[float, float],
    diameter_mm: float = 0.6,
    drill_mm: float = 0.3,
) -> None:
    via = pcbnew.PCB_VIA(board)
    via.SetPosition(pcbnew.VECTOR2I(mm(pos[0]), mm(pos[1])))
    via.SetWidth(mm(diameter_mm))
    via.SetDrill(mm(drill_mm))
    via.SetNet(net)
    board.Add(via)


def add_board_outline(board: pcbnew.BOARD, width_mm: float, height_mm: float, radius_mm: float) -> None:
    r = min(radius_mm, width_mm / 2.0, height_mm / 2.0)
    layer = pcbnew.Edge_Cuts

    edges = [
        ((r, 0), (width_mm - r, 0)),
        ((width_mm, r), (width_mm, height_mm - r)),
        ((width_mm - r, height_mm), (r, height_mm)),
        ((0, height_mm - r), (0, r)),
    ]
    for p1, p2 in edges:
        add_segment(board, layer, p1, p2, EDGE_WIDTH_MM)

    if r > 0:
        corners = [
            ((width_mm - r, r), (width_mm - r, 0), (width_mm, r)),
            ((width_mm - r, height_mm - r), (width_mm, height_mm - r), (width_mm - r, height_mm)),
            ((r, height_mm - r), (r, height_mm), (0, height_mm - r)),
            ((r, r), (0, r), (r, 0)),
        ]
        for center, start, end in corners:
            add_arc(board, layer, center, start, end, EDGE_WIDTH_MM)


def add_polygon(
    board: pcbnew.BOARD,
    layer: int,
    outline: list[tuple[float, float]],
    holes: list[list[tuple[float, float]]] | None = None,
) -> None:
    poly_set = pcbnew.SHAPE_POLY_SET()
    poly_set.NewOutline()
    for x, y in outline:
        poly_set.Append(mm(x), mm(y))

    for hole in holes or []:
        hole_idx = poly_set.NewHole()
        for x, y in hole:
            poly_set.Append(mm(x), mm(y), -1, hole_idx)

    shape = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_POLY)
    shape.SetLayer(layer)
    shape.SetFilled(True)
    shape.SetWidth(0)
    shape.SetPolyShape(poly_set)
    board.Add(shape)


def add_exposed_rect_pad(
    fp: pcbnew.FOOTPRINT,
    pad_num: str,
    net: pcbnew.NETINFO_ITEM,
    center_mm: tuple[float, float],
    size_mm: tuple[float, float],
) -> None:
    pad = pcbnew.PAD(fp)
    pad.SetNumber(pad_num)
    pad.SetShape(pcbnew.PAD_SHAPE_RECT)
    pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
    lset = pcbnew.LSET()
    lset.AddLayer(pcbnew.F_Cu)
    lset.AddLayer(pcbnew.F_Mask)
    pad.SetLayerSet(lset)
    pad.SetLocalSolderMaskMargin(0)
    pad.SetSize(pcbnew.VECTOR2I(mm(size_mm[0]), mm(size_mm[1])))
    pad.SetPosition(pcbnew.VECTOR2I(mm(center_mm[0]), mm(center_mm[1])))
    pad.SetNet(net)
    fp.Add(pad)


def add_soot_sensor(board: pcbnew.BOARD, cfg: dict) -> tuple[tuple[float, float], tuple[float, float]]:
    cx, cy = map(float, cfg["position_mm"])
    w = float(cfg["width_mm"])
    h = float(cfg["height_mm"])
    fw = float(cfg.get("finger_width_mm", 0.35))
    gap = float(cfg.get("gap_mm", 0.35))
    bus_w = float(cfg.get("bus_width_mm", 1.2))

    left_net = get_or_create_net(board, cfg.get("left_net", "OSC_OUT"))
    right_net = get_or_create_net(board, cfg.get("right_net", "V_CAP"))

    fp = pcbnew.FOOTPRINT(board)
    fp.SetReference("SENSOR1")
    fp.SetValue("SOOT_PROBE")
    fp.SetPosition(pcbnew.VECTOR2I(mm(cx), mm(cy)))
    fp.Reference().SetVisible(False)
    fp.Value().SetVisible(False)

    x_left = cx - w / 2.0
    x_right = cx + w / 2.0
    y_top = cy - h / 2.0

    left_bus_x = x_left + bus_w / 2.0
    right_bus_x = x_right - bus_w / 2.0
    add_exposed_rect_pad(fp, "1", left_net, (left_bus_x, cy), (bus_w, h))
    add_exposed_rect_pad(fp, "2", right_net, (right_bus_x, cy), (bus_w, h))

    overlap = bus_w * 0.5
    finger_len = w - 2.0 * bus_w - gap + overlap
    pitch = fw + gap
    num_fingers = int((h - fw) // pitch) + 1
    y_start = cy - ((num_fingers - 1) * pitch) / 2.0

    pad_idx = 3
    for i in range(num_fingers):
        fy = y_start + i * pitch
        if i % 2 == 0:
            fx = x_left + bus_w - overlap + finger_len / 2.0
            add_exposed_rect_pad(fp, str(pad_idx), left_net, (fx, fy), (finger_len, fw))
        else:
            fx = x_right - bus_w + overlap - finger_len / 2.0
            add_exposed_rect_pad(fp, str(pad_idx), right_net, (fx, fy), (finger_len, fw))
        pad_idx += 1

    board.Add(fp)
    return (left_bus_x, y_top + 0.5), (right_bus_x, y_top + h - 0.5)


def add_text_label(
    board: pcbnew.BOARD,
    text: str,
    position_mm: tuple[float, float],
    size_mm: float,
    layer_name: str = "F.Cu",
    align: str = "center",
) -> None:
    justify_map = {
        "left": pcbnew.GR_TEXT_H_ALIGN_LEFT,
        "center": pcbnew.GR_TEXT_H_ALIGN_CENTER,
        "right": pcbnew.GR_TEXT_H_ALIGN_RIGHT,
    }
    justify = justify_map.get(align.lower(), pcbnew.GR_TEXT_H_ALIGN_CENTER)
    layers = (pcbnew.F_Cu, pcbnew.F_Mask) if layer_name == "F.Cu" else (pcbnew.F_SilkS,)

    for layer in layers:
        label = pcbnew.PCB_TEXT(board)
        label.SetText(text)
        label.SetLayer(layer)
        label.SetPosition(pcbnew.VECTOR2I(mm(position_mm[0]), mm(position_mm[1])))
        label.SetTextSize(pcbnew.VECTOR2I(mm(size_mm), mm(size_mm)))
        label.SetTextThickness(mm(size_mm * TEXT_THICKNESS_RATIO))
        label.SetHorizJustify(justify)
        label.SetVertJustify(pcbnew.GR_TEXT_V_ALIGN_CENTER)
        board.Add(label)


def circle_vertices(cx: float, cy: float, radius: float, segments: int = CIRCLE_SEGMENTS) -> list[tuple[float, float]]:
    return [
        (cx + radius * math.cos(2.0 * math.pi * i / segments), cy + radius * math.sin(2.0 * math.pi * i / segments))
        for i in range(segments)
    ]


def add_qr_code(board: pcbnew.BOARD, cfg: dict) -> None:
    cx, cy = map(float, cfg["position_mm"])
    size = float(cfg["size_mm"])
    ratio = float(cfg.get("circle_diameter_ratio", 0.84))
    matrix = segno.make(cfg["url"], error="M").matrix

    quiet_zone = 2
    pitch = size / (len(matrix) + 2 * quiet_zone)
    dot_radius = (pitch * ratio) / 2.0
    x0, y0 = cx - size / 2.0, cy - size / 2.0

    square = [(x0, y0), (x0 + size, y0), (x0 + size, y0 + size), (x0, y0 + size)]
    dots = [
        circle_vertices(x0 + (quiet_zone + c + 0.5) * pitch, y0 + (quiet_zone + r + 0.5) * pitch, dot_radius)
        for r, row in enumerate(matrix)
        for c, val in enumerate(row)
        if val
    ]

    if cfg.get("invert_gold", True):
        add_polygon(board, pcbnew.F_Cu, square, holes=dots)
        add_polygon(board, pcbnew.F_Mask, square)
    else:
        for dot in dots:
            add_polygon(board, pcbnew.F_Cu, dot)
            add_polygon(board, pcbnew.F_Mask, dot)

    if cfg.get("header"):
        header_size = max(1.8, size * 0.085)
        add_text_label(board, cfg["header"], (cx, y0 - header_size * 1.15), header_size, "F.Cu", "center")


def add_svg_logo(board: pcbnew.BOARD, cfg: dict) -> None:
    paths, _ = svg2paths(cfg["file"])
    rings: list[list[tuple[float, float]]] = []

    for path in paths:
        for subpath in path.continuous_subpaths():
            pts = []
            for seg in subpath:
                steps = 1 if isinstance(seg, Line) else CURVE_SEGMENTS
                pts.extend((seg.point(i / steps).real, seg.point(i / steps).imag) for i in range(steps))
            if len(pts) >= 3:
                rings.append(pts)

    if not rings:
        raise ValueError(f"No closed vector paths found in {cfg['file']}")

    xs = [x for ring in rings for x, _ in ring]
    ys = [y for ring in rings for _, y in ring]
    scale = float(cfg["width_mm"]) / (max(xs) - min(xs))
    src_cx, src_cy = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
    dst_cx, dst_cy = map(float, cfg["position_mm"])

    layers = (pcbnew.F_Cu, pcbnew.F_Mask) if cfg.get("layer", "F.Cu") == "F.Cu" else (pcbnew.F_SilkS,)
    for ring in rings:
        scaled = [(dst_cx + (x - src_cx) * scale, dst_cy + (y - src_cy) * scale) for x, y in ring]
        for layer in layers:
            add_polygon(board, layer, scaled)


def add_footprints(board: pcbnew.BOARD, footprints_cfg: list[dict]) -> dict[str, pcbnew.FOOTPRINT]:
    fp_map: dict[str, pcbnew.FOOTPRINT] = {}
    if not footprints_cfg:
        return fp_map
    base_dir = find_footprint_dir()
    for item in footprints_cfg:
        lib_path = os.path.join(base_dir, f"{item['library']}.pretty")
        fp = pcbnew.FootprintLoad(lib_path, item["footprint"])
        if fp is None:
            raise ValueError(f"Could not load footprint {item['library']}:{item['footprint']}")
        ref = item.get("ref", "REF**")
        fp.SetReference(ref)
        fp.SetValue(item.get("value", ""))
        x_mm, y_mm = map(float, item["position_mm"])
        fp.SetPosition(pcbnew.VECTOR2I(mm(x_mm), mm(y_mm)))

        rot = float(item.get("rotation_deg", 0.0))
        fp.SetOrientationDegrees(rot)

        ref_field = fp.Reference()
        val_field = fp.Value()
        val_field.SetLayer(pcbnew.F_SilkS)
        val_field.SetPosition(ref_field.GetPosition())
        val_field.SetTextAngle(ref_field.GetTextAngle())
        val_field.SetTextSize(ref_field.GetTextSize())
        val_field.SetTextThickness(ref_field.GetTextThickness())
        val_field.SetVisible(True)
        ref_field.SetVisible(False)

        for item_geom in list(fp.GraphicalItems()):
            if item_geom.GetLayer() == pcbnew.Edge_Cuts:
                fp.Remove(item_geom)

        pad_nets = item.get("pads", {})
        for pad in fp.Pads():
            num = pad.GetNumber()
            if num in pad_nets:
                pad.SetNet(get_or_create_net(board, pad_nets[num]))

        board.Add(fp)
        fp_map[ref] = fp
    return fp_map


def pad_xy(fp: pcbnew.FOOTPRINT, pad_num: str) -> tuple[float, float]:
    for pad in fp.Pads():
        if pad.GetNumber() == pad_num:
            pos = pad.GetPosition()
            return pcbnew.ToMM(pos.x), pcbnew.ToMM(pos.y)
    raise ValueError(f"Pad {pad_num} not found on {fp.GetReference()}")


def pads_by_net(fp: pcbnew.FOOTPRINT, net_name: str) -> list[tuple[float, float]]:
    seen = set()
    pts = []
    for pad in fp.Pads():
        if pad.GetNetname() == net_name:
            xy = (round(pcbnew.ToMM(pad.GetPosition().x), 4), round(pcbnew.ToMM(pad.GetPosition().y), 4))
            if xy not in seen:
                seen.add(xy)
                pts.append(xy)
    return pts


def route_oscillator(
    board: pcbnew.BOARD,
    fps: dict[str, pcbnew.FOOTPRINT],
    sensor_feeds: tuple[tuple[float, float], tuple[float, float]],
    width_mm: float,
    height_mm: float,
    radius_mm: float,
) -> None:
    net_5v = get_or_create_net(board, "5V")
    net_gnd = get_or_create_net(board, "GND")
    net_cc1 = get_or_create_net(board, "CC1")
    net_cc2 = get_or_create_net(board, "CC2")
    net_vref = get_or_create_net(board, "V_REF")
    net_vcap = get_or_create_net(board, "V_CAP")
    net_out = get_or_create_net(board, "OSC_OUT")
    net_tip = get_or_create_net(board, "AUDIO_TIP")
    net_agnd = get_or_create_net(board, "AUDIO_GND")

    # 1. USB-C CC1 & CC2 -> R4(1) & R5(1) on F.Cu
    cc1_p = pad_xy(fps["J1"], "A5")
    cc2_p = pad_xy(fps["J1"], "B5")
    r4_1 = pad_xy(fps["R4"], "1")
    r5_1 = pad_xy(fps["R5"], "1")
    add_track(board, net_cc1, [cc1_p, (9.4, cc1_p[1]), (9.4, r4_1[1]), r4_1], pcbnew.F_Cu, 0.25)
    add_track(board, net_cc2, [cc2_p, (9.4, cc2_p[1]), (9.4, r5_1[1]), r5_1], pcbnew.F_Cu, 0.25)

    # 2. USB-C VBUS (5V) -> Top Rail -> C1(1), U1(8), R1(1)
    vbus_pads = sorted(pads_by_net(fps["J1"], "5V"), key=lambda p: p[1])
    for vp in vbus_pads:
        add_track(board, net_5v, [vp, (8.6, vp[1])], pcbnew.F_Cu, 0.3)
        add_via(board, net_5v, (8.6, vp[1]))
    add_track(board, net_5v, [(8.6, vbus_pads[1][1]), (8.6, vbus_pads[0][1]), (8.6, 10.2), (15.5, 10.2)], pcbnew.B_Cu, 0.35)
    add_via(board, net_5v, (15.5, 10.2))

    c1_1 = pad_xy(fps["C1"], "1")
    u1_8 = pad_xy(fps["U1"], "8")
    r1_1 = pad_xy(fps["R1"], "1")
    add_track(board, net_5v, [(15.5, 10.2), c1_1], pcbnew.F_Cu, 0.3)
    add_track(board, net_5v, [(15.5, 10.2), (23.5, 10.2), u1_8], pcbnew.F_Cu, 0.3)
    add_track(board, net_5v, [(23.5, 10.2), (28.0, 10.2), r1_1], pcbnew.F_Cu, 0.3)

    # 3. U1 Pins 1, 2, 3 left unconnected (floating, matching cardboard prototype)

    # 4. V_REF (2.5V Divider + Hysteresis): R1(2) -> R2(1) -> B.Cu -> U1(5) & R3(1)
    r1_2 = pad_xy(fps["R1"], "2")
    r2_1 = pad_xy(fps["R2"], "1")
    r3_1 = pad_xy(fps["R3"], "1")
    u1_5 = pad_xy(fps["U1"], "5")

    add_track(board, net_vref, [r1_2, r2_1], pcbnew.F_Cu, 0.25)
    add_track(board, net_vref, [r2_1, (26.8, r2_1[1])], pcbnew.F_Cu, 0.25)
    add_via(board, net_vref, (26.8, r2_1[1]))

    # U1(5) drops to B.Cu at (22.975, 22.3) (above V_CAP's y=23.3 cross-under)
    add_via(board, net_vref, (22.975, 22.3))
    add_track(board, net_vref, [u1_5, (22.975, 22.3)], pcbnew.F_Cu, 0.25)

    # R3(1) drops to B.Cu at (24.375, 24.1) (below V_CAP's y=23.3 cross-under)
    add_via(board, net_vref, (24.375, 24.1))
    add_track(board, net_vref, [r3_1, (24.375, 24.1)], pcbnew.F_Cu, 0.25)

    # Connect V_REF vias on B.Cu
    add_track(board, net_vref, [(26.8, r2_1[1]), (26.8, 22.3), (22.975, 22.3), (22.975, 24.1), (24.375, 24.1)], pcbnew.B_Cu, 0.25)

    # 5. OSC_OUT: U1(7) -> R3(2) -> via -> B.Cu -> SENSOR1
    u1_7 = pad_xy(fps["U1"], "7")
    r3_2 = pad_xy(fps["R3"], "2")
    s_left_top, s_right_bot = sensor_feeds
    add_track(board, net_out, [u1_7, (r3_2[0], u1_7[1]), r3_2], pcbnew.F_Cu, 0.25)
    add_via(board, net_out, (29.8, r3_2[1]))
    add_track(board, net_out, [r3_2, (29.8, r3_2[1])], pcbnew.F_Cu, 0.25)
    add_track(board, net_out, [(29.8, r3_2[1]), (29.8, 8.5), (63.5, 8.5), (63.5, s_left_top[1])], pcbnew.B_Cu, 0.3)
    add_via(board, net_out, (63.5, s_left_top[1]))
    add_track(board, net_out, [(63.5, s_left_top[1]), s_left_top], pcbnew.F_Cu, 0.3)

    # 6. V_CAP: U1(6) -> C2(1) & C3(2) -> via -> B.Cu -> SENSOR1
    u1_6 = pad_xy(fps["U1"], "6")
    c2_1 = pad_xy(fps["C2"], "1")
    c3_2 = pad_xy(fps["C3"], "2")
    add_track(board, net_vcap, [u1_6, (24.5, u1_6[1]), (24.5, 23.3), (21.6, 23.3), (21.6, c2_1[1]), c2_1], pcbnew.F_Cu, 0.25)
    add_track(board, net_vcap, [(21.6, c2_1[1]), (21.6, c3_2[1]), c3_2], pcbnew.F_Cu, 0.25)
    add_via(board, net_vcap, (21.6, 39.5))
    add_track(board, net_vcap, [(21.6, c3_2[1]), (21.6, 39.5)], pcbnew.F_Cu, 0.25)
    add_track(board, net_vcap, [(21.6, 39.5), (64.5, 39.5), (64.5, 42.0), (s_right_bot[0], 42.0)], pcbnew.B_Cu, 0.3)
    add_via(board, net_vcap, (s_right_bot[0], 42.0))
    add_track(board, net_vcap, [(s_right_bot[0], 42.0), s_right_bot], pcbnew.F_Cu, 0.3)

    # 7. AC-Coupled Audio Out:
    c3_1 = pad_xy(fps["C3"], "1")
    c4_1 = pad_xy(fps["C4"], "1")
    j2_s = pad_xy(fps["J2"], "S")
    j2_t = pad_xy(fps["J2"], "T")
    j2_r = pad_xy(fps["J2"], "R")

    add_track(board, net_tip, [c3_1, (14.8, c3_1[1]), (14.8, j2_t[1]), j2_t], pcbnew.F_Cu, 0.35)
    add_track(board, net_tip, [(14.8, j2_t[1]), (14.8, j2_r[1]), j2_r], pcbnew.F_Cu, 0.35)

    add_track(board, net_agnd, [c4_1, (16.2, c4_1[1])], pcbnew.F_Cu, 0.35)
    add_via(board, net_agnd, (16.2, c4_1[1]))
    add_via(board, net_agnd, (j2_s[0], 31.8))
    add_track(board, net_agnd, [(16.2, c4_1[1]), (16.2, 31.8), (j2_s[0], 31.8)], pcbnew.B_Cu, 0.35)
    add_track(board, net_agnd, [(j2_s[0], 31.8), j2_s], pcbnew.F_Cu, 0.35)

    # 8. Ground Vias -> tucked neatly under U1(4) (x=19.5) and beside passive GND pads
    gnd_pads = [
        *pads_by_net(fps["J1"], "GND"),
        pad_xy(fps["R4"], "2"),
        pad_xy(fps["R5"], "2"),
        pad_xy(fps["C1"], "2"),
        pad_xy(fps["U1"], "4"),
        pad_xy(fps["R2"], "2"),
        pad_xy(fps["C2"], "2"),
        pad_xy(fps["C4"], "2"),
    ]
    u1_4_xy = pad_xy(fps["U1"], "4")
    for gx, gy in gnd_pads:
        if math.isclose(gx, u1_4_xy[0], abs_tol=1e-3) and math.isclose(gy, u1_4_xy[1], abs_tol=1e-3):
            vx = 19.5  # tucked cleanly under U1 body instead of sticking out on the left
        else:
            vx = gx + (1.1 if gx > 10.0 else 0.82)
        add_via(board, net_gnd, (vx, gy))
        add_track(board, net_gnd, [(gx, gy), (vx, gy)], pcbnew.F_Cu, 0.25)

    # Extra GND stitching vias kept well clear of the QR code (QR left edge is at x=32.45)
    for svx, svy in [(13.5, 25.0), (19.5, 39.5), (31.0, 25.0)]:
        add_via(board, net_gnd, (svx, svy))

    # 9. B.Cu Ground Pour with matching rounded corners
    zone = pcbnew.ZONE(board)
    zone.SetLayer(pcbnew.B_Cu)
    zone.SetNet(net_gnd)
    zone.SetMinThickness(mm(0.2))
    zone.SetLocalClearance(mm(0.2))
    zone.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
    outline = zone.Outline()
    outline.NewOutline()

    inset = 0.3
    zr = max(0.0, radius_mm - inset)
    arc_corners = [
        (width_mm - inset - zr, inset + zr, -math.pi / 2.0, 0.0),
        (width_mm - inset - zr, height_mm - inset - zr, 0.0, math.pi / 2.0),
        (inset + zr, height_mm - inset - zr, math.pi / 2.0, math.pi),
        (inset + zr, inset + zr, math.pi, 1.5 * math.pi),
    ]
    for cx, cy, a0, a1 in arc_corners:
        for step in range(9):
            a = a0 + (a1 - a0) * (step / 8.0)
            outline.Append(mm(cx + zr * math.cos(a)), mm(cy + zr * math.sin(a)))
    board.Add(zone)

    filler = pcbnew.ZONE_FILLER(board)
    filler.Fill(board.Zones())


def write_board_with_stackup(board: pcbnew.BOARD, pcb_path: Path, card_cfg: dict) -> None:
    thickness = float(card_cfg.get("thickness_mm", 1.6))
    ds = board.GetDesignSettings()
    ds.SetBoardThickness(mm(thickness))
    ds.m_TrackMinWidth = mm(0.15)
    ds.m_ViasMinSize = mm(0.5)
    ds.m_ViasMinDrill = mm(0.25)
    ds.m_HoleClearance = mm(0.15)
    ds.m_HoleToHoleMin = mm(0.25)

    pcbnew.SaveBoard(str(pcb_path), board)

    pro_path = pcb_path.with_suffix(".kicad_pro")
    pro_data = {
        "board": {
            "design_settings": {
                "rules": {
                    "min_clearance": 0.15,
                    "min_track_width": 0.15,
                    "min_via_diameter": 0.5,
                    "min_via_drill": 0.25,
                    "min_hole_clearance": 0.15,
                    "min_hole_to_hole": 0.25,
                }
            }
        }
    }
    pro_path.write_text(json.dumps(pro_data, indent=2), encoding="utf-8")

    dielectric = round(thickness - 0.07, 4)
    raw_mask = str(card_cfg.get("solder_mask", "black")).strip().lower()
    mask_color = MASK_COLORS.get(raw_mask, raw_mask)
    finish = card_cfg.get("surface_finish", "ENEPIG")

    pcb_text = pcb_path.read_text(encoding="utf-8")
    match = re.search(r"^([ \t]*)\(setup\b", pcb_text, flags=re.MULTILINE)
    if not match:
        raise ValueError("Could not find (setup block in generated .kicad_pcb file")

    indent = match.group(1)
    inner = indent + "\t"
    deep = indent + "\t\t"

    stackup_lines = [
        f"{inner}(stackup",
        f'{deep}(layer "F.Mask" (type "Top Solder Mask") (color "{mask_color}") (thickness 0.01))',
        f'{deep}(layer "F.Cu" (type "copper") (thickness 0.035))',
        f'{deep}(layer "dielectric 1" (type "core") (thickness {dielectric}) (material "FR4"))',
        f'{deep}(layer "B.Cu" (type "copper") (thickness 0.035))',
        f'{deep}(layer "B.Mask" (type "Bottom Solder Mask") (color "{mask_color}") (thickness 0.01))',
        f'{deep}(copper_finish "{finish}")',
        f"{inner})",
    ]
    stackup_block = "\n".join(stackup_lines)

    pcb_text = re.sub(r"\n[ \t]*\(stackup\b[\s\S]*?\n[ \t]*\)", "", pcb_text, count=1)
    pcb_text = re.sub(
        r"^([ \t]*\(setup\b[^\n]*\n)",
        rf"\1{stackup_block}\n",
        pcb_text,
        count=1,
        flags=re.MULTILINE,
    )
    pcb_path.write_text(pcb_text, encoding="utf-8")


def export_bom(footprints_cfg: list[dict], csv_path: Path) -> None:
    grouped: dict[tuple[str, str], list[str]] = {}
    for item in footprints_cfg:
        key = (str(item.get("value", "")), str(item.get("footprint", "")))
        grouped.setdefault(key, []).append(str(item.get("ref", "")))

    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Designator", "Value", "Footprint", "Quantity"])
        for (value, footprint), refs in grouped.items():
            writer.writerow([", ".join(refs), value, footprint, len(refs)])


def style_svg_dom(svg_path: Path, width_mm: float, height_mm: float, radius_mm: float) -> None:
    ET.register_namespace("", SVG_NS)
    tree = ET.parse(svg_path)
    root = tree.getroot()

    root.attrib.clear()
    root.set("width", f"{width_mm}mm")
    root.set("height", f"{height_mm}mm")
    root.set("viewBox", f"0 0 {width_mm} {height_mm}")

    for elem in root.iter():
        for attr in ("fill", "stroke"):
            val = elem.get(attr, "").upper()
            if val in COPPER_HEX:
                elem.set(attr, GOLD_HEX)
        style = elem.get("style", "")
        if style:
            for hex_code in COPPER_HEX:
                style = style.replace(hex_code, GOLD_HEX).replace(hex_code.lower(), GOLD_HEX)
            elem.set("style", style)

    bg = ET.Element(
        f"{{{SVG_NS}}}rect",
        {
            "width": str(width_mm),
            "height": str(height_mm),
            "rx": str(radius_mm),
            "ry": str(radius_mm),
            "fill": CARD_BG_HEX,
        },
    )
    root.insert(0, bg)
    tree.write(svg_path, encoding="utf-8", xml_declaration=True)


def verify_gerber_dimensions(gerber_dir: Path, name: str, expected_w: float, expected_h: float) -> None:
    job_file = gerber_dir / f"{name}-job.gbrjob"
    job = json.loads(job_file.read_text(encoding="utf-8"))
    size = job["GeneralSpecs"]["Size"]
    actual_w, actual_h = float(size["X"]), float(size["Y"])
    tol = EDGE_WIDTH_MM + 0.01
    if not (math.isclose(actual_w, expected_w, abs_tol=tol) and math.isclose(actual_h, expected_h, abs_tol=tol)):
        raise ValueError(f"Gerber size mismatch: expected {expected_w}x{expected_h} mm, got {actual_w}x{actual_h} mm")


def export_all(pcb_path: Path, name: str, width_mm: float, height_mm: float, radius_mm: float) -> None:
    cli = find_kicad_cli()

    print("Running DRC...")
    drc_report = Path(f"{name}-drc.json")
    subprocess.run(
        [cli, "pcb", "drc", "--format", "json", "--severity-error", "-o", str(drc_report), str(pcb_path)],
        check=False,
    )
    drc_data = json.loads(drc_report.read_text(encoding="utf-8"))
    violations = drc_data.get("violations", [])
    unconnected = drc_data.get("unconnected_items", [])
    print(f"DRC summary: {len(violations)} violation(s), {len(unconnected)} unconnected item(s)")

    gerber_dir = Path("gerbers")
    if gerber_dir.exists():
        shutil.rmtree(gerber_dir)
    gerber_dir.mkdir()

    print("Exporting Gerbers & drill...")
    subprocess.run(
        [
            cli, "pcb", "export", "gerbers",
            "-o", f"{gerber_dir}/",
            "--layers", "F.Cu,B.Cu,F.Mask,B.Mask,F.SilkS,B.SilkS,Edge.Cuts",
            str(pcb_path),
        ],
        check=True,
    )
    subprocess.run([cli, "pcb", "export", "drill", "-o", f"{gerber_dir}/", str(pcb_path)], check=True)

    verify_gerber_dimensions(gerber_dir, name, width_mm, height_mm)

    with zipfile.ZipFile(f"{name}.zip", "w", zipfile.ZIP_DEFLATED) as zf:
        for file in sorted(gerber_dir.iterdir()):
            zf.write(file, arcname=file.name)

    print("Exporting SVG...")
    svg_path = Path(f"{name}.svg")
    subprocess.run(
        [
            cli, "pcb", "export", "svg",
            "-o", str(svg_path),
            "--layers", "F.Cu,F.SilkS",
            "--exclude-drawing-sheet",
            "--page-size-mode", "0",
            str(pcb_path),
        ],
        check=True,
    )
    style_svg_dom(svg_path, width_mm, height_mm, radius_mm)

    print("Rendering 3D PNG...")
    subprocess.run(
        [
            cli, "pcb", "render",
            "-o", f"{name}.png",
            "-w", "1920", "-h", "1440",
            "--side", "top",
            "--background", "opaque",
            "--quality", "high",
            "--use-board-stackup-colors",
            "--floor", "--perspective",
            "--rotate", "320,0,25",
            str(pcb_path),
        ],
        check=True,
    )
    print("Done.")


def build(yaml_path: Path) -> None:
    cfg = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    card = cfg["card"]
    name = card.get("name", "quantum-fire")
    width_mm = float(card["width_mm"])
    height_mm = float(card["height_mm"])
    radius_mm = float(card.get("corner_radius_mm", 3.0))
    pcb_path = Path(card.get("output_pcb", f"{name}.kicad_pcb"))

    board = pcbnew.BOARD()
    add_board_outline(board, width_mm, height_mm, radius_mm)

    for qr in cfg.get("qr_codes", []):
        add_qr_code(board, qr)

    for logo in cfg.get("svg_logos", []):
        add_svg_logo(board, logo)

    for lbl in cfg.get("text_labels", []):
        add_text_label(
            board=board,
            text=lbl["text"],
            position_mm=tuple(lbl["position_mm"]),
            size_mm=float(lbl.get("size_mm", 1.8)),
            layer_name=lbl.get("layer", "F.Cu"),
            align=lbl.get("align", "center"),
        )

    fps = add_footprints(board, cfg.get("footprints", []))
    if "soot_sensor" in cfg:
        sensor_feeds = add_soot_sensor(board, cfg["soot_sensor"])
        route_oscillator(board, fps, sensor_feeds, width_mm, height_mm, radius_mm)

    export_bom(cfg.get("footprints", []), Path(f"{name}.csv"))
    write_board_with_stackup(board, pcb_path, card)
    export_all(pcb_path, name, width_mm, height_mm, radius_mm)


if __name__ == "__main__":
    build(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("quantum-fire.yaml"))
