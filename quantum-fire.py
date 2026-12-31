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

LAYER_MAP = {
    "F.Cu": pcbnew.F_Cu,
    "B.Cu": pcbnew.B_Cu,
    "F.Mask": pcbnew.F_Mask,
    "B.Mask": pcbnew.B_Mask,
    "F.SilkS": pcbnew.F_SilkS,
    "B.SilkS": pcbnew.B_SilkS,
    "F.Paste": pcbnew.F_Paste,
    "B.Paste": pcbnew.B_Paste,
    "Edge.Cuts": pcbnew.Edge_Cuts,
}

SVG_NS = "http://www.w3.org/2000/svg"
MASK_COLORS = {
    "black": "#141414",
    "green": "#008400",
    "blue": "#003399",
    "red": "#990000",
    "white": "#F0F0F0",
}
COPPER_HEX = {"#840000", "#C83434", "#D00000"}
GOLD_HEX = "#E5C138"
CARD_BG_HEX = "#1A1A1A"

CIRCLE_SEGMENTS = 16
CURVE_SEGMENTS = 24
EDGE_WIDTH_MM = 0.15
TEXT_THICKNESS_RATIO = 0.16


def to_kicad_units(val_mm: float) -> int:
    return pcbnew.FromMM(float(val_mm))


def resolve_layer(layer_name: str) -> int:
    if layer_name not in LAYER_MAP:
        raise ValueError(f"Unsupported layer name: {layer_name}")
    return LAYER_MAP[layer_name]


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


def create_initialized_board() -> pcbnew.BOARD:
    board = pcbnew.BOARD()
    board.SetCopperLayerCount(2)
    enabled = pcbnew.LSET()
    for layer_id in LAYER_MAP.values():
        enabled.AddLayer(layer_id)
    board.SetEnabledLayers(enabled)
    board.SetVisibleAlls()
    return board


def get_or_create_net(board: pcbnew.BOARD, net_name: str) -> pcbnew.NETINFO_ITEM:
    net = board.FindNet(net_name)
    if net is None:
        net = pcbnew.NETINFO_ITEM(board, net_name)
        board.Add(net)
    return net


def add_board_segment(
    board: pcbnew.BOARD,
    layer: int,
    start_mm: tuple[float, float],
    end_mm: tuple[float, float],
    width_mm: float,
) -> None:
    segment = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
    segment.SetLayer(layer)
    segment.SetWidth(to_kicad_units(width_mm))
    segment.SetStart(pcbnew.VECTOR2I(to_kicad_units(start_mm[0]), to_kicad_units(start_mm[1])))
    segment.SetEnd(pcbnew.VECTOR2I(to_kicad_units(end_mm[0]), to_kicad_units(end_mm[1])))
    board.Add(segment)


def add_board_arc(
    board: pcbnew.BOARD,
    layer: int,
    center_mm: tuple[float, float],
    start_mm: tuple[float, float],
    end_mm: tuple[float, float],
    width_mm: float,
) -> None:
    arc = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_ARC)
    arc.SetLayer(layer)
    arc.SetWidth(to_kicad_units(width_mm))
    arc.SetCenter(pcbnew.VECTOR2I(to_kicad_units(center_mm[0]), to_kicad_units(center_mm[1])))
    arc.SetStart(pcbnew.VECTOR2I(to_kicad_units(start_mm[0]), to_kicad_units(start_mm[1])))
    arc.SetEnd(pcbnew.VECTOR2I(to_kicad_units(end_mm[0]), to_kicad_units(end_mm[1])))
    board.Add(arc)


def add_board_outline(board: pcbnew.BOARD, width_mm: float, height_mm: float, radius_mm: float) -> None:
    radius = min(radius_mm, width_mm / 2.0, height_mm / 2.0)
    layer = pcbnew.Edge_Cuts

    straight_edges = [
        ((radius, 0.0), (width_mm - radius, 0.0)),
        ((width_mm, radius), (width_mm, height_mm - radius)),
        ((width_mm - radius, height_mm), (radius, height_mm)),
        ((0.0, height_mm - radius), (0.0, radius)),
    ]
    for start_pt, end_pt in straight_edges:
        add_board_segment(board, layer, start_pt, end_pt, EDGE_WIDTH_MM)

    if radius > 0.0:
        corner_arcs = [
            ((width_mm - radius, radius), (width_mm - radius, 0.0), (width_mm, radius)),
            ((width_mm - radius, height_mm - radius), (width_mm, height_mm - radius), (width_mm - radius, height_mm)),
            ((radius, height_mm - radius), (radius, height_mm), (0.0, height_mm - radius)),
            ((radius, radius), (0.0, radius), (radius, 0.0)),
        ]
        for center_pt, start_pt, end_pt in corner_arcs:
            add_board_arc(board, layer, center_pt, start_pt, end_pt, EDGE_WIDTH_MM)


def add_filled_polygon(
    board: pcbnew.BOARD,
    layer: int,
    outline: list[tuple[float, float]],
    holes: list[list[tuple[float, float]]] | None = None,
) -> None:
    poly_set = pcbnew.SHAPE_POLY_SET()
    poly_set.NewOutline()
    for x_mm, y_mm in outline:
        poly_set.Append(to_kicad_units(x_mm), to_kicad_units(y_mm))

    for hole in holes or []:
        hole_index = poly_set.NewHole()
        for x_mm, y_mm in hole:
            poly_set.Append(to_kicad_units(x_mm), to_kicad_units(y_mm), -1, hole_index)

    shape = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_POLY)
    shape.SetLayer(layer)
    shape.SetFilled(True)
    shape.SetWidth(0)
    shape.SetPolyShape(poly_set)
    board.Add(shape)


def add_exposed_smd_pad(
    footprint: pcbnew.FOOTPRINT,
    pad_number: str,
    net: pcbnew.NETINFO_ITEM,
    center_mm: tuple[float, float],
    size_mm: tuple[float, float],
) -> None:
    pad = pcbnew.PAD(footprint)
    pad.SetNumber(pad_number)
    pad.SetShape(pcbnew.PAD_SHAPE_RECT)
    pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
    layer_set = pcbnew.LSET()
    layer_set.AddLayer(pcbnew.F_Cu)
    layer_set.AddLayer(pcbnew.F_Mask)
    pad.SetLayerSet(layer_set)
    pad.SetLocalSolderMaskMargin(0)
    pad.SetSize(pcbnew.VECTOR2I(to_kicad_units(size_mm[0]), to_kicad_units(size_mm[1])))
    pad.SetPosition(pcbnew.VECTOR2I(to_kicad_units(center_mm[0]), to_kicad_units(center_mm[1])))
    pad.SetNet(net)
    footprint.Add(pad)


def add_interdigitated_sensors(board: pcbnew.BOARD, sensors_cfg: list[dict]) -> None:
    for cfg in sensors_cfg:
        center_x, center_y = map(float, cfg["position_mm"])
        width = float(cfg["width_mm"])
        height = float(cfg["height_mm"])
        finger_width = float(cfg.get("finger_width_mm", 0.35))
        gap = float(cfg.get("gap_mm", 0.35))
        bus_width = float(cfg.get("bus_width_mm", 1.2))

        left_net = get_or_create_net(board, cfg["left_net"])
        right_net = get_or_create_net(board, cfg["right_net"])

        footprint = pcbnew.FOOTPRINT(board)
        footprint.SetReference(cfg.get("ref", "SENSOR1"))
        footprint.SetValue(cfg.get("value", "SENSOR"))
        footprint.SetLayer(pcbnew.F_Cu)
        footprint.SetPosition(pcbnew.VECTOR2I(to_kicad_units(center_x), to_kicad_units(center_y)))
        footprint.SetExcludedFromPosFiles(True)
        footprint.SetExcludedFromBOM(True)
        footprint.Reference().SetVisible(False)
        footprint.Value().SetVisible(False)

        x_left = center_x - width / 2.0
        x_right = center_x + width / 2.0
        left_bus_x = x_left + bus_width / 2.0
        right_bus_x = x_right - bus_width / 2.0

        add_exposed_smd_pad(footprint, "1", left_net, (left_bus_x, center_y), (bus_width, height))
        add_exposed_smd_pad(footprint, "2", right_net, (right_bus_x, center_y), (bus_width, height))

        bus_overlap = bus_width * 0.5
        finger_length = width - 2.0 * bus_width - gap + bus_overlap
        pitch = finger_width + gap
        finger_count = int((height - finger_width) // pitch) + 1
        y_start = center_y - ((finger_count - 1) * pitch) / 2.0

        for idx in range(finger_count):
            finger_y = y_start + idx * pitch
            if idx % 2 == 0:
                finger_x = x_left + bus_width - bus_overlap + finger_length / 2.0
                add_exposed_smd_pad(footprint, str(idx + 3), left_net, (finger_x, finger_y), (finger_length, finger_width))
            else:
                finger_x = x_right - bus_width + bus_overlap - finger_length / 2.0
                add_exposed_smd_pad(footprint, str(idx + 3), right_net, (finger_x, finger_y), (finger_length, finger_width))

        board.Add(footprint)


def add_text_labels(board: pcbnew.BOARD, labels_cfg: list[dict]) -> None:
    justify_map = {
        "left": pcbnew.GR_TEXT_H_ALIGN_LEFT,
        "center": pcbnew.GR_TEXT_H_ALIGN_CENTER,
        "right": pcbnew.GR_TEXT_H_ALIGN_RIGHT,
    }
    for cfg in labels_cfg:
        pos_x, pos_y = map(float, cfg["position_mm"])
        size_mm = float(cfg.get("size_mm", 1.8))
        layer_name = cfg.get("layer", "F.Cu")
        justify = justify_map.get(cfg.get("align", "center").lower(), pcbnew.GR_TEXT_H_ALIGN_CENTER)

        if layer_name == "F.Cu":
            for layer in (pcbnew.F_Cu, pcbnew.F_Mask):
                text_item = pcbnew.PCB_TEXT(board)
                text_item.SetText(cfg["text"])
                text_item.SetLayer(layer)
                text_item.SetPosition(pcbnew.VECTOR2I(to_kicad_units(pos_x), to_kicad_units(pos_y)))
                text_item.SetTextSize(pcbnew.VECTOR2I(to_kicad_units(size_mm), to_kicad_units(size_mm)))
                text_item.SetTextThickness(to_kicad_units(size_mm * TEXT_THICKNESS_RATIO))
                text_item.SetHorizJustify(justify)
                text_item.SetVertJustify(pcbnew.GR_TEXT_V_ALIGN_CENTER)
                board.Add(text_item)
        else:
            text_item = pcbnew.PCB_TEXT(board)
            text_item.SetText(cfg["text"])
            text_item.SetLayer(resolve_layer(layer_name))
            text_item.SetPosition(pcbnew.VECTOR2I(to_kicad_units(pos_x), to_kicad_units(pos_y)))
            text_item.SetTextSize(pcbnew.VECTOR2I(to_kicad_units(size_mm), to_kicad_units(size_mm)))
            text_item.SetTextThickness(to_kicad_units(size_mm * TEXT_THICKNESS_RATIO))
            text_item.SetHorizJustify(justify)
            text_item.SetVertJustify(pcbnew.GR_TEXT_V_ALIGN_CENTER)
            board.Add(text_item)


def sample_circle(center_x: float, center_y: float, radius: float, segments: int = CIRCLE_SEGMENTS) -> list[tuple[float, float]]:
    return [
        (
            center_x + radius * math.cos(2.0 * math.pi * step / segments),
            center_y + radius * math.sin(2.0 * math.pi * step / segments),
        )
        for step in range(segments)
    ]


def add_qr_codes(board: pcbnew.BOARD, qr_codes_cfg: list[dict]) -> None:
    for cfg in qr_codes_cfg:
        center_x, center_y = map(float, cfg["position_mm"])
        size = float(cfg["size_mm"])
        ratio = float(cfg.get("circle_diameter_ratio", 0.84))
        matrix = segno.make(cfg["url"], error="M").matrix

        quiet_zone = 2
        pitch = size / (len(matrix) + 2 * quiet_zone)
        dot_radius = (pitch * ratio) / 2.0
        origin_x = center_x - size / 2.0
        origin_y = center_y - size / 2.0

        bounds = [(origin_x, origin_y), (origin_x + size, origin_y), (origin_x + size, origin_y + size), (origin_x, origin_y + size)]
        dots = [
            sample_circle(origin_x + (quiet_zone + col + 0.5) * pitch, origin_y + (quiet_zone + row + 0.5) * pitch, dot_radius)
            for row, row_vals in enumerate(matrix)
            for col, active in enumerate(row_vals)
            if active
        ]

        if cfg.get("invert_gold", True):
            add_filled_polygon(board, pcbnew.F_Cu, bounds, holes=dots)
            add_filled_polygon(board, pcbnew.F_Mask, bounds)
        else:
            for dot in dots:
                add_filled_polygon(board, pcbnew.F_Cu, dot)
                add_filled_polygon(board, pcbnew.F_Mask, dot)

        if cfg.get("header"):
            header_size = max(1.8, size * 0.085)
            add_text_labels(
                board,
                [{"text": cfg["header"], "position_mm": [center_x, origin_y - header_size * 1.15], "size_mm": header_size, "layer": "F.Cu"}],
            )


def _point_in_polygon(pt: tuple[float, float], poly: list[tuple[float, float]]) -> bool:
    x, y = pt
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if ((y1 > y) != (y2 > y)) and (x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-12) + x1):
            inside = not inside
    return inside


def _signed_area(poly: list[tuple[float, float]]) -> float:
    area = 0.0
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    return area * 0.5


def _clean_polygon(poly: list[tuple[float, float]], min_dist: float = 0.04) -> list[tuple[float, float]]:
    cleaned: list[tuple[float, float]] = []
    for pt in poly:
        if not cleaned or math.hypot(pt[0] - cleaned[-1][0], pt[1] - cleaned[-1][1]) >= min_dist:
            cleaned.append(pt)
    if len(cleaned) > 1 and math.hypot(cleaned[0][0] - cleaned[-1][0], cleaned[0][1] - cleaned[-1][1]) < min_dist:
        cleaned.pop()
    return cleaned


def add_svg_logos(board: pcbnew.BOARD, logos_cfg: list[dict]) -> None:
    for cfg in logos_cfg:
        paths, _ = svg2paths(cfg["file"])
        polygons: list[list[tuple[float, float]]] = []

        for path in paths:
            for subpath in path.continuous_subpaths():
                points = []
                for segment in subpath:
                    steps = 1 if isinstance(segment, Line) else CURVE_SEGMENTS
                    points.extend((segment.point(i / steps).real, segment.point(i / steps).imag) for i in range(steps))
                if len(points) >= 3:
                    polygons.append(points)

        if not polygons:
            raise ValueError(f"No closed vector paths found in {cfg['file']}")

        x_coords = [pt[0] for poly in polygons for pt in poly]
        y_coords = [pt[1] for poly in polygons for pt in poly]
        scale = float(cfg["width_mm"]) / (max(x_coords) - min(x_coords))
        src_center_x = (min(x_coords) + max(x_coords)) / 2.0
        src_center_y = (min(y_coords) + max(y_coords)) / 2.0
        dst_center_x, dst_center_y = map(float, cfg["position_mm"])
        layer_name = cfg.get("layer", "F.Cu")
        mirror_x = -1.0 if layer_name in ("B.Cu", "B.SilkS", "B.Mask", "B.Paste") else 1.0

        transformed_polys: list[list[tuple[float, float]]] = []
        for poly in polygons:
            pts = [
                (dst_center_x + mirror_x * (x_val - src_center_x) * scale, dst_center_y + (y_val - src_center_y) * scale)
                for x_val, y_val in poly
            ]
            pts = _clean_polygon(pts, min_dist=0.04)
            if len(pts) >= 3 and abs(_signed_area(pts)) > 1e-4:
                transformed_polys.append(pts)

        transformed_polys.sort(key=lambda p: abs(_signed_area(p)), reverse=True)
        parents: list[int | None] = []
        depths: list[int] = []
        for idx, poly in enumerate(transformed_polys):
            sample_pt = poly[0]
            parent_idx = None
            for prev_idx in range(idx - 1, -1, -1):
                if _point_in_polygon(sample_pt, transformed_polys[prev_idx]):
                    parent_idx = prev_idx
                    break
            parents.append(parent_idx)
            depths.append(0 if parent_idx is None else depths[parent_idx] + 1)

        target_layers = (pcbnew.F_Cu, pcbnew.F_Mask) if layer_name == "F.Cu" else (resolve_layer(layer_name),)
        for idx, poly in enumerate(transformed_polys):
            if depths[idx] % 2 == 0:
                outer = list(reversed(poly)) if _signed_area(poly) < 0 else poly
                child_holes = []
                for c, p in enumerate(parents):
                    if p == idx:
                        h = transformed_polys[c]
                        h_cw = list(reversed(h)) if _signed_area(h) > 0 else h
                        child_holes.append(h_cw)
                for layer in target_layers:
                    if layer == pcbnew.F_Mask and layer_name == "F.Cu":
                        add_filled_polygon(board, layer, outer)
                    else:
                        add_filled_polygon(board, layer, outer, holes=child_holes)


def add_footprints(board: pcbnew.BOARD, footprints_cfg: list[dict]) -> None:
    if not footprints_cfg:
        return
    footprint_dir = find_footprint_dir()
    for cfg in footprints_cfg:
        lib_path = os.path.join(footprint_dir, f"{cfg['library']}.pretty")
        footprint = pcbnew.FootprintLoad(lib_path, cfg["footprint"])
        if footprint is None:
            raise ValueError(f"Failed to load footprint {cfg['library']}:{cfg['footprint']}")

        footprint.SetReference(cfg.get("ref", "REF**"))
        footprint.SetValue(cfg.get("value", ""))
        footprint.SetLayer(pcbnew.F_Cu)
        pos_x, pos_y = map(float, cfg["position_mm"])
        footprint.SetPosition(pcbnew.VECTOR2I(to_kicad_units(pos_x), to_kicad_units(pos_y)))
        footprint.SetOrientationDegrees(float(cfg.get("rotation_deg", 0.0)))

        if cfg.get("exclude_from_bom") or cfg.get("library") == "TestPoint":
            footprint.SetExcludedFromBOM(True)
        if cfg.get("exclude_from_pos") or cfg.get("library") == "TestPoint":
            footprint.SetExcludedFromPosFiles(True)

        ref_field = footprint.Reference()
        val_field = footprint.Value()
        val_field.SetLayer(pcbnew.F_SilkS)

        if "label_size_mm" in cfg:
            sz = float(cfg["label_size_mm"])
            val_field.SetTextSize(pcbnew.VECTOR2I(to_kicad_units(sz), to_kicad_units(sz)))
            val_field.SetTextThickness(to_kicad_units(sz * TEXT_THICKNESS_RATIO))
        else:
            val_field.SetTextSize(ref_field.GetTextSize())
            val_field.SetTextThickness(ref_field.GetTextThickness())

        if "label_offset_mm" in cfg:
            dx, dy = map(float, cfg["label_offset_mm"])
            val_field.SetPosition(pcbnew.VECTOR2I(to_kicad_units(pos_x + dx), to_kicad_units(pos_y + dy)))
        else:
            val_field.SetPosition(ref_field.GetPosition())

        if "label_rotation_deg" in cfg:
            val_field.SetTextAngle(pcbnew.EDA_ANGLE(float(cfg["label_rotation_deg"]), pcbnew.DEGREES_T))
        else:
            val_field.SetTextAngle(ref_field.GetTextAngle())

        val_field.SetVisible(True)
        ref_field.SetVisible(False)

        for graphic in list(footprint.GraphicalItems()):
            if graphic.GetLayer() == pcbnew.Edge_Cuts:
                footprint.Remove(graphic)

        pad_nets = cfg.get("pads", {})
        for pad in footprint.Pads():
            pad_num = pad.GetNumber()
            if pad_num in pad_nets:
                pad.SetNet(get_or_create_net(board, pad_nets[pad_num]))

        board.Add(footprint)


def add_routes(board: pcbnew.BOARD, routes_cfg: list[dict]) -> None:
    for route in routes_cfg:
        net = get_or_create_net(board, route["net"])
        layer = resolve_layer(route.get("layer", "F.Cu"))
        width_mm = float(route.get("width_mm", 0.25))
        points = [(float(pt[0]), float(pt[1])) for pt in route["points"]]

        for start_pt, end_pt in zip(points[:-1], points[1:]):
            if math.isclose(start_pt[0], end_pt[0], abs_tol=1e-4) and math.isclose(start_pt[1], end_pt[1], abs_tol=1e-4):
                continue
            track = pcbnew.PCB_TRACK(board)
            track.SetLayer(layer)
            track.SetNet(net)
            track.SetWidth(to_kicad_units(width_mm))
            track.SetStart(pcbnew.VECTOR2I(to_kicad_units(start_pt[0]), to_kicad_units(start_pt[1])))
            track.SetEnd(pcbnew.VECTOR2I(to_kicad_units(end_pt[0]), to_kicad_units(end_pt[1])))
            board.Add(track)


def add_vias(board: pcbnew.BOARD, vias_cfg: list[dict]) -> None:
    for via_cfg in vias_cfg:
        via = pcbnew.PCB_VIA(board)
        pos_x, pos_y = map(float, via_cfg["pos_mm"])
        via.SetPosition(pcbnew.VECTOR2I(to_kicad_units(pos_x), to_kicad_units(pos_y)))
        via.SetWidth(to_kicad_units(float(via_cfg.get("diameter_mm", 0.6))))
        via.SetDrill(to_kicad_units(float(via_cfg.get("drill_mm", 0.3))))
        via.SetNet(get_or_create_net(board, via_cfg["net"]))
        board.Add(via)


def add_copper_zones(board: pcbnew.BOARD, zones_cfg: list[dict], width_mm: float, height_mm: float, radius_mm: float) -> None:
    if not zones_cfg:
        return
    for zone_cfg in zones_cfg:
        zone = pcbnew.ZONE(board)
        zone.SetLayer(resolve_layer(zone_cfg.get("layer", "B.Cu")))
        zone.SetNet(get_or_create_net(board, zone_cfg["net"]))
        zone.SetMinThickness(to_kicad_units(float(zone_cfg.get("min_thickness_mm", 0.2))))
        zone.SetLocalClearance(to_kicad_units(float(zone_cfg.get("clearance_mm", 0.25))))
        conn = pcbnew.ZONE_CONNECTION_THERMAL if zone_cfg.get("thermal_relief", True) else pcbnew.ZONE_CONNECTION_FULL
        zone.SetPadConnection(conn)

        outline = zone.Outline()
        outline.NewOutline()
        inset = float(zone_cfg.get("inset_mm", 0.3))
        zone_radius = max(0.0, radius_mm - inset)

        arc_corners = [
            (width_mm - inset - zone_radius, inset + zone_radius, -math.pi / 2.0, 0.0),
            (width_mm - inset - zone_radius, height_mm - inset - zone_radius, 0.0, math.pi / 2.0),
            (inset + zone_radius, height_mm - inset - zone_radius, math.pi / 2.0, math.pi),
            (inset + zone_radius, inset + zone_radius, math.pi, 1.5 * math.pi),
        ]
        for center_x, center_y, start_angle, end_angle in arc_corners:
            for step in range(9):
                angle = start_angle + (end_angle - start_angle) * (step / 8.0)
                outline.Append(
                    to_kicad_units(center_x + zone_radius * math.cos(angle)),
                    to_kicad_units(center_y + zone_radius * math.sin(angle)),
                )
        board.Add(zone)

    filler = pcbnew.ZONE_FILLER(board)
    filler.Fill(board.Zones())


def apply_design_rules_and_save(board: pcbnew.BOARD, pcb_path: Path, card_cfg: dict, rules_cfg: dict) -> None:
    thickness = float(card_cfg.get("thickness_mm", 1.6))
    settings = board.GetDesignSettings()
    settings.SetBoardThickness(to_kicad_units(thickness))
    settings.m_TrackMinWidth = to_kicad_units(float(rules_cfg.get("min_track_width_mm", 0.15)))
    settings.m_ViasMinSize = to_kicad_units(float(rules_cfg.get("min_via_diameter_mm", 0.5)))
    settings.m_ViasMinDrill = to_kicad_units(float(rules_cfg.get("min_via_drill_mm", 0.25)))
    settings.m_HoleClearance = to_kicad_units(float(rules_cfg.get("min_hole_clearance_mm", 0.15)))
    settings.m_HoleToHoleMin = to_kicad_units(float(rules_cfg.get("min_hole_to_hole_mm", 0.25)))

    pcbnew.SaveBoard(str(pcb_path), board)

    project_path = pcb_path.with_suffix(".kicad_pro")
    project_data = {
        "board": {
            "design_settings": {
                "rules": {
                    "min_clearance": 0.15,
                    "min_track_width": float(rules_cfg.get("min_track_width_mm", 0.15)),
                    "min_via_diameter": float(rules_cfg.get("min_via_diameter_mm", 0.5)),
                    "min_via_drill": float(rules_cfg.get("min_via_drill_mm", 0.25)),
                    "min_hole_clearance": float(rules_cfg.get("min_hole_clearance_mm", 0.15)),
                    "min_hole_to_hole": float(rules_cfg.get("min_hole_to_hole_mm", 0.25)),
                }
            }
        },
        "meta": {"filename": project_path.name, "version": 1},
    }
    project_path.write_text(json.dumps(project_data, indent=2), encoding="utf-8")


def create_render_board_copy(pcb_path: Path, card_cfg: dict) -> Path:
    thickness = float(card_cfg.get("thickness_mm", 1.6))
    dielectric = round(thickness - 0.07, 4)
    raw_mask = str(card_cfg.get("solder_mask", "black")).strip().lower()
    mask_color = MASK_COLORS.get(raw_mask, raw_mask)
    finish = card_cfg.get("surface_finish", "ENIG")

    pcb_text = pcb_path.read_text(encoding="utf-8")
    match = re.search(r"^([ \t]*)\(setup\b", pcb_text, flags=re.MULTILINE)
    if not match:
        return pcb_path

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
    render_pcb_path = pcb_path.with_name(f"{pcb_path.stem}-render.kicad_pcb")
    render_pcb_path.write_text(pcb_text, encoding="utf-8")
    return render_pcb_path


def is_assembled_part(item: dict) -> bool:
    if item.get("exclude_from_bom") or item.get("exclude_from_pos"):
        return False
    if item.get("library") == "TestPoint":
        return False
    return bool(item.get("mpn") or item.get("lcsc") or item.get("digikey"))


def export_bom(footprints_cfg: list[dict], csv_path: Path) -> None:
    grouped: dict[tuple[str, str, str, str, str], list[str]] = {}
    for item in footprints_cfg:
        if not is_assembled_part(item):
            continue
        key = (
            str(item.get("value", "")),
            str(item.get("footprint", "")),
            str(item.get("mpn", "")),
            str(item.get("lcsc", "")),
            str(item.get("digikey", "")),
        )
        grouped.setdefault(key, []).append(str(item.get("ref", "")))

    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Designator", "Value", "Footprint", "MPN", "LCSC", "DigiKey", "Quantity"])
        for (value, footprint, mpn, lcsc, digikey), refs in grouped.items():
            writer.writerow([", ".join(refs), value, footprint, mpn, lcsc, digikey, len(refs)])


def export_cpl(footprints_cfg: list[dict], height_mm: float, csv_path: Path) -> None:
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        for item in footprints_cfg:
            if not is_assembled_part(item):
                continue
            pos_x, pos_y = map(float, item["position_mm"])
            mid_x = round(pos_x, 4)
            mid_y = round(height_mm - pos_y, 4)
            rot = round(float(item.get("rotation_deg", 0.0)) % 360.0, 2)
            layer = "Bottom" if item.get("side", "top").lower() == "bottom" else "Top"
            writer.writerow([item["ref"], f"{mid_x}mm", f"{mid_y}mm", layer, rot])


def style_svg_output(svg_path: Path, width_mm: float, height_mm: float, radius_mm: float) -> None:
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

    background = ET.Element(
        f"{{{SVG_NS}}}rect",
        {
            "width": str(width_mm),
            "height": str(height_mm),
            "rx": str(radius_mm),
            "ry": str(radius_mm),
            "fill": CARD_BG_HEX,
        },
    )
    root.insert(0, background)
    tree.write(svg_path, encoding="utf-8", xml_declaration=True)


def verify_gerber_outputs(gerber_dir: Path, name: str, expected_w: float, expected_h: float) -> None:
    job_file = gerber_dir / f"{name}-job.gbrjob"
    job_data = json.loads(job_file.read_text(encoding="utf-8"))
    size = job_data["GeneralSpecs"]["Size"]
    actual_w, actual_h = float(size["X"]), float(size["Y"])
    tolerance = EDGE_WIDTH_MM + 0.01
    if not (math.isclose(actual_w, expected_w, abs_tol=tolerance) and math.isclose(actual_h, expected_h, abs_tol=tolerance)):
        raise ValueError(f"Gerber size mismatch: expected {expected_w}x{expected_h} mm, got {actual_w}x{actual_h} mm")

    f_cu = next(gerber_dir.glob("*F_Cu*"), None)
    f_mask = next(gerber_dir.glob("*F_Mask*"), None)
    if not f_cu or f_cu.stat().st_size < 1000:
        raise RuntimeError(f"Top copper Gerber ({f_cu}) is missing or empty! Manufacturing aborted.")
    if not f_mask or f_mask.stat().st_size < 500:
        raise RuntimeError(f"Top solder mask Gerber ({f_mask}) is missing or empty! Manufacturing aborted.")


def rename_gerbers_to_protel(gerber_dir: Path, name: str) -> None:
    """Rename KiCad Gerber files to classic Protel extensions (.gtl, .gbl, etc.) so PCB manufacturer previewers parse every layer reliably."""
    ext_map = {
        "-F_Cu.gbr": ".gtl",
        "-B_Cu.gbr": ".gbl",
        "-F_Mask.gbr": ".gts",
        "-B_Mask.gbr": ".gbs",
        "-F_Silkscreen.gbr": ".gto",
        "-F_SilkS.gbr": ".gto",
        "-B_Silkscreen.gbr": ".gbo",
        "-B_SilkS.gbr": ".gbo",
        "-F_Paste.gbr": ".gtp",
        "-B_Paste.gbr": ".gbp",
        "-Edge_Cuts.gbr": ".gm1",
        "-PTH.drl": "-PTH.drl",
        "-NPTH.drl": "-NPTH.drl",
    }
    for file_path in list(gerber_dir.iterdir()):
        if file_path.suffix == ".gbrjob" or "drl_map" in file_path.name:
            file_path.unlink()
            continue
        for suffix, protel_ext in ext_map.items():
            if file_path.name.endswith(suffix):
                target = gerber_dir / f"{name}{protel_ext}"
                if target != file_path:
                    file_path.replace(target)
                break


def export_manufacturing_outputs(
    pcb_path: Path,
    card_cfg: dict,
    name: str,
    width_mm: float,
    height_mm: float,
    radius_mm: float,
) -> None:
    cli = find_kicad_cli()

    print("Running DRC...")
    drc_report = Path(f"{name}-drc.json")
    subprocess.run(
        [cli, "pcb", "drc", "--format", "json", "--severity-error", "--exit-code-violations", "-o", str(drc_report), str(pcb_path)],
        check=True,
    )
    drc_data = json.loads(drc_report.read_text(encoding="utf-8"))
    violations = drc_data.get("violations", [])
    unconnected = drc_data.get("unconnected_items", [])
    print(f"DRC passed: {len(violations)} violation(s), {len(unconnected)} unconnected item(s)")

    gerber_dir = Path("gerbers")
    if gerber_dir.exists():
        shutil.rmtree(gerber_dir)
    gerber_dir.mkdir()

    print("Exporting Gerbers and Excellon drill files (Protel format for PCB manufacturer)...")
    subprocess.run(
        [
            cli, "pcb", "export", "gerbers",
            "-o", f"{gerber_dir}/",
            "--layers", "F.Cu,B.Cu,F.Mask,B.Mask,F.SilkS,B.SilkS,F.Paste,B.Paste,Edge.Cuts",
            "--subtract-soldermask",
            "--disable-aperture-macros",
            str(pcb_path),
        ],
        check=True,
    )
    subprocess.run(
        [
            cli, "pcb", "export", "drill",
            "-o", f"{gerber_dir}/",
            "--format", "excellon",
            "--excellon-units", "mm",
            str(pcb_path),
        ],
        check=True,
    )

    verify_gerber_outputs(gerber_dir, name, width_mm, height_mm)
    rename_gerbers_to_protel(gerber_dir, name)

    with zipfile.ZipFile(f"{name}.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for file_path in sorted(gerber_dir.iterdir()):
            archive.write(file_path, arcname=file_path.name)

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
    style_svg_output(svg_path, width_mm, height_mm, radius_mm)

    print("Rendering 3D PNG with black solder mask and gold finish...")
    render_pcb_path = create_render_board_copy(pcb_path, card_cfg)
    try:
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
                str(render_pcb_path),
            ],
            check=True,
        )
    finally:
        if render_pcb_path != pcb_path and render_pcb_path.exists():
            render_pcb_path.unlink()

    print(f"Build complete. Ready for PCB manufacturer upload: {name}.zip")


def build(yaml_path: Path) -> None:
    config = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    card = config["card"]
    name = card.get("name", "quantum-fire")
    width_mm = float(card["width_mm"])
    height_mm = float(card["height_mm"])
    radius_mm = float(card.get("corner_radius_mm", 3.0))
    pcb_path = Path(card.get("output_pcb", f"{name}.kicad_pcb"))

    board = create_initialized_board()
    add_board_outline(board, width_mm, height_mm, radius_mm)
    add_qr_codes(board, config.get("qr_codes", []))
    add_svg_logos(board, config.get("svg_logos", []))
    add_text_labels(board, config.get("text_labels", []))
    add_footprints(board, config.get("footprints", []))
    add_interdigitated_sensors(board, config.get("interdigitated_sensors", []))
    add_routes(board, config.get("routes", []))
    add_vias(board, config.get("vias", []))
    add_copper_zones(board, config.get("copper_zones", []), width_mm, height_mm, radius_mm)

    export_bom(config.get("footprints", []), Path(f"{name}-bom.csv"))
    export_cpl(config.get("footprints", []), height_mm, Path(f"{name}-cpl.csv"))
    apply_design_rules_and_save(board, pcb_path, card, config.get("design_rules", {}))
    export_manufacturing_outputs(pcb_path, card, name, width_mm, height_mm, radius_mm)


if __name__ == "__main__":
    build(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("quantum-fire.yaml"))
