"""Harness-side IFC gate validator (Tier 0 pure Python + Tier 1 ifcopenshell)."""

from __future__ import annotations

import json
import pathlib
import re
import sys
import uuid
from collections import Counter
from typing import Any

B64 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"
GUID_RE = re.compile(r"^[0-9A-Za-z_$]{22}$")
MIN_SOLID_VOLUME = 1e-6
SCALE_SANITY = 5.0
MIN_SCENE_EXTENT_M = 1.0
MAX_SCENE_EXTENT_M = 5000.0
MIN_BUILDING_DIM_M = 0.1
MAX_BUILDING_DIM_M = 2000.0
MAX_EXTRUSION_DEPTH_M = 500.0

ROOT_TYPES = {
    "IFCPROJECT",
    "IFCSITE",
    "IFCBUILDING",
    "IFCBUILDINGSTOREY",
    "IFCSPACE",
    "IFCPROPERTYSET",
    "IFCBUILDINGELEMENTPROXY",
    "IFCWALL",
    "IFCWALLSTANDARDCASE",
    "IFCSLAB",
    "IFCCOLUMN",
    "IFCBEAM",
    "IFCROOF",
    "IFCOPENINGELEMENT",
    "IFCGEOGRAPHICELEMENT",
    "IFCCIVILELEMENT",
}

GEOMETRIC_ELEMENT_TYPES = {
    "IFCBUILDINGELEMENTPROXY",
    "IFCWALL",
    "IFCWALLSTANDARDCASE",
    "IFCSLAB",
    "IFCCOLUMN",
    "IFCBEAM",
    "IFCROOF",
    "IFCDOOR",
    "IFCWINDOW",
    "IFCSTAIR",
    "IFCRAMP",
    "IFCRAILING",
    "IFCCOVERING",
    "IFCMEMBER",
    "IFCPLATE",
    "IFCFOOTING",
    "IFCPILE",
    "IFCFLOWSEGMENT",
    "IFCFLOWFITTING",
    "IFCFLOWTERMINAL",
    "IFCFLOWCONTROLLER",
    "IFCFLOWMOVINGDEVICE",
    "IFCFLOWSTORAGEENTITY",
    "IFCFLOWTREATMENTDEVICE",
    "IFCENERGYCONVERSIONDEVICE",
    "IFCDISTRIBUTIONELEMENT",
    "IFCDISTRIBUTIONCONTROLELEMENT",
    "IFCDISTRIBUTIONFLOWELEMENT",
    "IFCPIPESEGMENT",
    "IFCPIPEFITTING",
    "IFCDUCTSEGMENT",
    "IFCDUCTFITTING",
    "IFCCABLECARRIERSEGMENT",
    "IFCCABLECARRIERFITTING",
    "IFCCABLESEGMENT",
    "IFCCABLEFITTING",
    "IFCFURNISHINGELEMENT",
    "IFCCIVILELEMENT",
    "IFCGEOGRAPHICELEMENT",
    "IFCPROXY",
}


def new_guid() -> str:
    """Generates a valid 22-character IFC Base64 GlobalId."""
    n = uuid.uuid4().int
    out = []
    for _ in range(22):
        out.append(B64[n % 64])
        n //= 64
    return "".join(reversed(out))


def split_args(s: str) -> list[str]:
    """Splits a top-level STEP entity parameter list while respecting strings and nesting."""
    args: list[str] = []
    depth = 0
    cur: list[str] = []
    inq = False
    i = 0
    while i < len(s):
        c = s[i]
        if inq:
            cur.append(c)
            if c == "'":
                if i + 1 < len(s) and s[i + 1] == "'":
                    cur.append("'")
                    i += 1
                else:
                    inq = False
        elif c == "'":
            inq = True
            cur.append(c)
        elif c == "(":
            depth += 1
            cur.append(c)
        elif c == ")":
            depth -= 1
            cur.append(c)
        elif c == "," and depth == 0:
            args.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    args.append("".join(cur).strip())
    return args


def parse(text: str) -> dict[int, tuple[str, str]]:
    """Parses STEP DATA entities into `{id: (UPPER_TYPE, body)}`."""
    data = text.split("DATA;", 1)[1] if "DATA;" in text else ""
    data = data.split("ENDSEC;", 1)[0]
    ents: dict[int, tuple[str, str]] = {}
    for stmt in re.split(r";\s*\n", data):
        m = re.match(
            r"\s*#(\d+)\s*=\s*([A-Za-z0-9_]+)\s*\((.*)\)\s*;?\s*$",
            stmt.strip(),
            re.S,
        )
        if m:
            ents[int(m.group(1))] = (m.group(2).upper(), m.group(3))
    return ents


def ref(a: str) -> int | None:
    """Extracts numeric `#id` reference or returns None."""
    m = re.fullmatch(r"#(\d+)", a.strip())
    return int(m.group(1)) if m else None


def ref_list(a: str) -> list[int]:
    """Extracts all `#id` integers from a STEP list/parameter fragment."""
    return [int(x) for x in re.findall(r"#(\d+)", a)]


def collapse(errs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Caps repeated error codes at 3 examples plus a summary count."""
    out: list[tuple[str, str]] = []
    counts: Counter[str] = Counter()
    for c, d in errs:
        counts[c] += 1
        if counts[c] <= 3:
            out.append((c, d))
    for c, k in counts.items():
        if k > 3:
            out.append((c, f"... {k - 3} more of this kind"))
    return out


def _find_populated_spatial(ents: dict[int, tuple[str, str]]) -> set[int]:
    """Finds spatial entities (buildings/storeys) that contain physical geometric elements."""
    populated: set[int] = set()
    for _, (typ, body) in ents.items():
        if typ == "IFCRELCONTAINEDINSPATIALSTRUCTURE":
            args = split_args(body)
            children: list[int] = []
            container: int | None = None
            for arg in args[3:]:
                if arg.startswith("("):
                    children = ref_list(arg)
                else:
                    r = ref(arg)
                    if r is not None:
                        container = r
            if container is not None and any(
                c in ents and ents[c][0] in GEOMETRIC_ELEMENT_TYPES for c in children
            ):
                populated.add(container)

    agg_parents: list[tuple[int, list[int]]] = []
    for _, (typ, body) in ents.items():
        if typ == "IFCRELAGGREGATES":
            args = split_args(body)
            parent: int | None = None
            children = []
            for arg in args[3:]:
                if arg.startswith("("):
                    children = ref_list(arg)
                else:
                    r = ref(arg)
                    if r is not None:
                        parent = r
            if parent is not None and children:
                agg_parents.append((parent, children))

    changed = True
    while changed:
        changed = False
        for parent, children in agg_parents:
            if parent not in populated and any(c in populated for c in children):
                populated.add(parent)
                changed = True
    return populated


def _has_axis_placement(ents: dict[int, tuple[str, str]], item_id: int) -> bool:
    """Checks whether a geometry item carries or references an Axis2Placement."""
    if item_id not in ents:
        return False
    _, body = ents[item_id]
    for sub in ref_list(body):
        if sub in ents and ents[sub][0] in ("IFCAXIS2PLACEMENT3D", "IFCAXIS2PLACEMENT2D"):
            return True
    return False


def _inspect_representation(
    ents: dict[int, tuple[str, str]], rep_id: int | None
) -> tuple[bool, bool, bool]:
    """Returns `(has_valid_body, has_bbox_rep, has_item_placement)` for a representation."""
    if rep_id is None or rep_id not in ents or ents[rep_id][0] != "IFCPRODUCTDEFINITIONSHAPE":
        return False, False, False
    pds_args = split_args(ents[rep_id][1])
    rep_ids = ref_list(pds_args[2]) if len(pds_args) > 2 else []
    has_valid_body = False
    has_bbox_rep = False
    has_item_placement = False
    for rid in rep_ids:
        if rid not in ents or ents[rid][0] != "IFCSHAPEREPRESENTATION":
            continue
        rargs = split_args(ents[rid][1])
        ident = rargs[1].strip("'").strip().lower() if len(rargs) > 1 else ""
        rtype = rargs[2].strip("'").strip().upper() if len(rargs) > 2 else ""
        items = [i for i in ref_list(rargs[3]) if i in ents] if len(rargs) > 3 else []
        if rtype == "BOUNDINGBOX":
            has_bbox_rep = True
        if ident == "body" and rtype != "BOUNDINGBOX" and items:
            has_valid_body = True
            if any(_has_axis_placement(ents, iid) for iid in items):
                has_item_placement = True
    return has_valid_body, has_bbox_rep, has_item_placement



_TUPLE_RE = re.compile(
    r"\(([+-]?[0-9.eE+-]+\s*,\s*[+-]?[0-9.eE+-]+(?:\s*,\s*[+-]?[0-9.eE+-]+)?)\)"
)


def _parse_float(tok: str) -> float | None:
    try:
        return float(tok.strip())
    except (ValueError, TypeError):
        return None


def _parse_point_coords(
    ents: dict[int, tuple[str, str]], pt_id: int | None
) -> tuple[float, float, float] | None:
    if pt_id is None or pt_id not in ents or ents[pt_id][0] != "IFCCARTESIANPOINT":
        return None
    m = re.search(r"\(([^()]*)\)", ents[pt_id][1])
    if not m:
        return None
    raw_vals = (_parse_float(x) for x in m.group(1).split(",") if x.strip())
    nums = [v for v in raw_vals if v is not None]
    if len(nums) < 2:
        return None
    return (nums[0], nums[1], nums[2] if len(nums) >= 3 else 0.0)


def _axis2_translation(
    ents: dict[int, tuple[str, str]], axis_id: int | None
) -> tuple[float, float, float]:
    if axis_id is None or axis_id not in ents:
        return (0.0, 0.0, 0.0)
    t, body = ents[axis_id]
    if t not in ("IFCAXIS2PLACEMENT3D", "IFCAXIS2PLACEMENT2D"):
        return (0.0, 0.0, 0.0)
    args = split_args(body)
    pt = _parse_point_coords(ents, ref(args[0]) if args else None)
    return pt if pt is not None else (0.0, 0.0, 0.0)


def _placement_translation(
    ents: dict[int, tuple[str, str]],
    place_id: int | None,
    *,
    max_depth: int = 16,
) -> tuple[float, float, float]:
    tx = ty = tz = 0.0
    cur = place_id
    seen: set[int] = set()
    for _ in range(max_depth):
        if cur is None or cur in seen or cur not in ents:
            break
        seen.add(cur)
        t, body = ents[cur]
        if t != "IFCLOCALPLACEMENT":
            break
        args = split_args(body)
        rel_p = ref(args[1]) if len(args) > 1 else None
        dx, dy, dz = _axis2_translation(ents, rel_p)
        tx += dx
        ty += dy
        tz += dz
        cur = ref(args[0]) if args else None
    return (tx, ty, tz)


def _extract_profile_xy(
    ents: dict[int, tuple[str, str]],
    prof_id: int | None,
) -> list[tuple[float, float]]:
    if prof_id is None or prof_id not in ents:
        return []
    t, body = ents[prof_id]
    args = split_args(body)
    if t in ("IFCARBITRARYCLOSEDPROFILEDEF", "IFCARBITRARYPROFILEDEFWITHVOIDS"):
        curve_id = ref(args[2]) if len(args) > 2 else None
        if curve_id is None or curve_id not in ents:
            return []
        ct, cbody = ents[curve_id]
        cargs = split_args(cbody)
        if ct == "IFCPOLYLINE":
            pts: list[tuple[float, float]] = []
            for pid in ref_list(cargs[0] if cargs else ""):
                c = _parse_point_coords(ents, pid)
                if c is not None:
                    pts.append((c[0], c[1]))
            return pts
        if ct == "IFCINDEXEDPOLYCURVE":
            plist_id = ref(cargs[0]) if cargs else None
            if plist_id is not None and plist_id in ents:
                pt_type, pt_body = ents[plist_id]
                if pt_type in ("IFCCARTESIANPOINTLIST2D", "IFCCARTESIANPOINTLIST3D"):
                    pts = []
                    for tup in _TUPLE_RE.findall(pt_body):
                        vals = [_parse_float(x) for x in tup.split(",")]
                        if len(vals) >= 2 and vals[0] is not None and vals[1] is not None:
                            pts.append((vals[0], vals[1]))
                    return pts
        return []
    if t == "IFCRECTANGLEPROFILEDEF":
        ox, oy, _ = _axis2_translation(ents, ref(args[2]) if len(args) > 2 else None)
        xdim = _parse_float(args[3]) if len(args) > 3 else None
        ydim = _parse_float(args[4]) if len(args) > 4 else None
        if xdim is not None and ydim is not None:
            hx, hy = abs(xdim) / 2.0, abs(ydim) / 2.0
            return [(ox - hx, oy - hy), (ox + hx, oy + hy)]
    if t == "IFCCIRCLEPROFILEDEF":
        ox, oy, _ = _axis2_translation(ents, ref(args[2]) if len(args) > 2 else None)
        rad = _parse_float(args[3]) if len(args) > 3 else None
        if rad is not None:
            r = abs(rad)
            return [(ox - r, oy - r), (ox + r, oy + r)]
    return []


def _extract_rep_xy_and_depths(
    ents: dict[int, tuple[str, str]],
    rep_id: int | None,
    origin_xy: tuple[float, float],
    *,
    allow_any_id: bool = False,
) -> tuple[list[tuple[float, float]], list[float]]:
    xy: list[tuple[float, float]] = []
    depths: list[float] = []
    if rep_id is None or rep_id not in ents or ents[rep_id][0] != "IFCPRODUCTDEFINITIONSHAPE":
        return xy, depths
    rargs = split_args(ents[rep_id][1])
    if len(rargs) < 3:
        return xy, depths
    ox, oy = origin_xy
    for sr_id in ref_list(rargs[2]):
        if sr_id not in ents or ents[sr_id][0] != "IFCSHAPEREPRESENTATION":
            continue
        sa = split_args(ents[sr_id][1])
        rep_ident = sa[1].strip("'") if len(sa) > 1 and sa[1] != "$" else ""
        if not allow_any_id and rep_ident.lower() != "body":
            continue
        for iid in ref_list(sa[3]) if len(sa) > 3 else []:
            if iid not in ents:
                continue
            it, ibody = ents[iid]
            ia = split_args(ibody)
            if it == "IFCEXTRUDEDAREASOLID":
                prof_pts = _extract_profile_xy(ents, ref(ia[0]) if ia else None)
                px, py, _ = _axis2_translation(ents, ref(ia[1]) if len(ia) > 1 else None)
                for x, y in prof_pts:
                    xy.append((ox + px + x, oy + py + y))
                depth = _parse_float(ia[3]) if len(ia) > 3 else None
                if depth is not None:
                    depths.append(depth)
            elif it in ("IFCFACETEDBREP", "IFCPOLYGONALFACESET"):
                for pt_id in re.findall(r"#(\d+)", ibody):
                    c = _parse_point_coords(ents, int(pt_id))
                    if c is not None:
                        xy.append((ox + c[0], oy + c[1]))
                if it == "IFCPOLYGONALFACESET":
                    coord_id = ref(ia[0]) if ia else None
                    if coord_id is not None and coord_id in ents:
                        for tup in _TUPLE_RE.findall(ents[coord_id][1]):
                            vals = [_parse_float(x) for x in tup.split(",")]
                            if len(vals) >= 2 and vals[0] is not None and vals[1] is not None:
                                xy.append((ox + vals[0], oy + vals[1]))
    return xy, depths


def _xy_extent(pts: list[tuple[float, float]]) -> float | None:
    if len(pts) < 2:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return max(max(xs) - min(xs), max(ys) - min(ys))


def _check_scale_tier0(
    ents: dict[int, tuple[str, str]],
    products: list[tuple[int, str, str]],
    *,
    ref_extent: float | None = None,
) -> list[tuple[str, str]]:
    """Checks generic geometric scale plausibility in declared metres (Tier 0)."""
    errs: list[tuple[str, str]] = []
    all_xy: list[tuple[float, float]] = []
    for n, t, body in products:
        args = split_args(body)
        raw_name = args[2].strip("'") if len(args) > 2 and args[2] != "$" else ""
        label = f"#{n} {t} '{raw_name or n}'"
        tx, ty, _ = _placement_translation(ents, ref(args[5]) if len(args) > 5 else None)
        pts, depths = _extract_rep_xy_and_depths(
            ents, ref(args[6]) if len(args) > 6 else None, (tx, ty)
        )
        all_xy.extend(pts)
        b_ext = _xy_extent(pts)
        if b_ext is not None and (b_ext < MIN_BUILDING_DIM_M or b_ext > MAX_BUILDING_DIM_M):
            errs.append(
                (
                    "scale:scale_implausible",
                    f"{label} XY extent {b_ext:.3g} m outside "
                    f"[{MIN_BUILDING_DIM_M}, {MAX_BUILDING_DIM_M}] m",
                )
            )
        for d in depths:
            if d <= 0.0 or d > MAX_EXTRUSION_DEPTH_M:
                errs.append(
                    (
                        "scale:scale_implausible",
                        f"{label} extrusion depth {d:.3g} m outside "
                        f"(0, {MAX_EXTRUSION_DEPTH_M}] m",
                    )
                )

    scene_ext = _xy_extent(all_xy)
    if scene_ext is not None:
        if scene_ext < MIN_SCENE_EXTENT_M or scene_ext > MAX_SCENE_EXTENT_M:
            errs.append(
                (
                    "scale:scale_implausible",
                    f"scene XY extent {scene_ext:.3g} m outside "
                    f"[{MIN_SCENE_EXTENT_M}, {MAX_SCENE_EXTENT_M}] m",
                )
            )
        site_ext = ref_extent
        if site_ext is None:
            site_pts: list[tuple[float, float]] = []
            for _, (st, sbody) in ents.items():
                if st == "IFCSITE":
                    sa = split_args(sbody)
                    stx, sty, _ = _placement_translation(
                        ents, ref(sa[5]) if len(sa) > 5 else None
                    )
                    spts, _ = _extract_rep_xy_and_depths(
                        ents,
                        ref(sa[6]) if len(sa) > 6 else None,
                        (stx, sty),
                        allow_any_id=True,
                    )
                    site_pts.extend(spts)
            site_ext = _xy_extent(site_pts)
        if site_ext is not None and site_ext > 0:
            if not (site_ext / SCALE_SANITY <= scene_ext <= site_ext * SCALE_SANITY):
                errs.append(
                    (
                        "scale:scale_implausible",
                        f"scene extent {scene_ext:.3g} m vs reference site extent {site_ext:.3g} m "
                        f"(ratio outside [1/{SCALE_SANITY}, {SCALE_SANITY}])",
                    )
                )
    return errs


def _check_geometry_tier0(
    ents: dict[int, tuple[str, str]],
    *,
    ref_extent: float | None = None,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Checks generic product/building Body representation and placement parity."""
    errs: list[tuple[str, str]] = []
    warns: list[tuple[str, str]] = []

    populated_spatial = _find_populated_spatial(ents)
    buildings = [(n, t, b) for n, (t, b) in ents.items() if t == "IFCBUILDING"]
    elements = [(n, t, b) for n, (t, b) in ents.items() if t in GEOMETRIC_ELEMENT_TYPES]
    if not buildings and not elements:
        errs.append(("geometry:no_buildings", "no IfcBuilding or geometric product entities found"))
        return errs, warns

    products = [(n, t, b) for n, t, b in buildings if n not in populated_spatial] + elements
    for n, t, body in products:
        args = split_args(body)
        raw_name = args[2].strip("'") if len(args) > 2 and args[2] != "$" else ""
        label = f"#{n} {t} '{raw_name or n}'"

        place_arg = args[5].strip() if len(args) > 5 else "$"
        place_id = ref(place_arg)
        if place_arg != "$":
            if (
                place_id is None
                or place_id not in ents
                or ents[place_id][0] not in ("IFCLOCALPLACEMENT", "IFCGRIDPLACEMENT")
            ):
                errs.append(
                    (
                        "placement:invalid",
                        f"{label} ObjectPlacement {place_arg} must resolve to Local/GridPlacement",
                    )
                )
            elif ents[place_id][0] == "IFCLOCALPLACEMENT":
                pa = split_args(ents[place_id][1])
                rel_p = ref(pa[1]) if len(pa) > 1 else None
                if (
                    rel_p is None
                    or rel_p not in ents
                    or ents[rel_p][0] not in ("IFCAXIS2PLACEMENT3D", "IFCAXIS2PLACEMENT2D")
                ):
                    errs.append(
                        (
                            "placement:invalid",
                            f"{label} LocalPlacement #{place_id} missing Axis2Placement",
                        )
                    )

        rep_arg = args[6].strip() if len(args) > 6 else "$"
        has_body, has_bbox, has_item_place = _inspect_representation(ents, ref(rep_arg))
        if not has_body:
            if has_bbox:
                errs.append(
                    (
                        "geometry:bbox_representation",
                        f"{label} uses BoundingBox representation instead of solid Body",
                    )
                )
            else:
                errs.append(
                    (
                        "geometry:no_body",
                        f"{label} has no non-empty Body representation",
                    )
                )
            if place_arg == "$":
                errs.append(
                    (
                        "placement:missing",
                        f"{label} has no ObjectPlacement and no placed Body geometry",
                    )
                )
        elif place_arg == "$":
            code = "placement:implicit_origin" if has_item_place else "placement:missing"
            detail = (
                f"{label} uses solid Position placement with ObjectPlacement=$"
                if has_item_place
                else f"{label} has Body geometry with ObjectPlacement=$ and no Axis2Placement"
            )
            warns.append((code, detail))

    errs.extend(_check_scale_tier0(ents, products, ref_extent=ref_extent))
    return errs, warns


def check_tier0(
    text: str,
    *,
    collapse_errs: bool = True,
    ref_extent: float | None = None,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]], dict[int, tuple[str, str]]]:
    """Runs dependency-free STEP, units, GlobalId, geometry Body, and placement checks."""
    errs: list[tuple[str, str]] = []
    warns: list[tuple[str, str]] = []
    if not text.lstrip().startswith("ISO-10303-21;"):
        errs.append(("step:no_header", "missing ISO-10303-21 header"))
    if "END-ISO-10303-21;" not in text:
        errs.append(("step:no_footer", "missing END-ISO-10303-21"))
    ents = parse(text)
    if not ents:
        errs.append(("step:no_entities", "no entities parsed"))
        return errs, warns, ents

    dangling: set[tuple[int, int]] = set()
    for n, (_, body) in ents.items():
        for r in re.findall(r"#(\d+)", re.sub(r"'[^']*'", "''", body)):
            if int(r) not in ents:
                dangling.add((n, int(r)))
    for n, r in sorted(dangling)[:10]:
        errs.append(("ref:dangling", f"#{n} references undefined #{r}"))

    projs = [(n, b) for n, (t, b) in ents.items() if t == "IFCPROJECT"]
    if len(projs) != 1:
        errs.append(("project:count", f"{len(projs)} IfcProject entities (need 1)"))
    for n, b in projs:
        a = split_args(b)
        u = ref(a[8]) if len(a) > 8 else None
        if u is None or u not in ents:
            val = a[8] if len(a) > 8 else "missing"
            errs.append(("units:no_unit_assignment", f"IfcProject #{n} UnitsInContext is {val}"))
        elif ents[u][0] != "IFCUNITASSIGNMENT":
            errs.append(
                (
                    "units:not_unit_assignment",
                    f"IfcProject #{n} UnitsInContext -> #{u} is {ents[u][0]}, "
                    "must be IFCUNITASSIGNMENT",
                )
            )
        else:
            members = [ref(x) for x in re.findall(r"#\d+", ents[u][1])]
            kinds: list[str] = []
            for m in members:
                if m in ents and ents[m][0] == "IFCSIUNIT":
                    kinds.append(split_args(ents[m][1])[1])
            if ".LENGTHUNIT." not in kinds:
                errs.append(("units:no_length_unit", f"IfcUnitAssignment #{u} has no LENGTHUNIT"))

    seen: Counter[str] = Counter()
    for n, (t, b) in ents.items():
        if t in ROOT_TYPES or t.startswith("IFCREL"):
            a = split_args(b)
            g = a[0].strip("'") if a else ""
            seen[g] += 1
            if not GUID_RE.match(g):
                errs.append(
                    (
                        "guid:invalid",
                        f"#{n} {t} GlobalId '{g}' is not 22 chars of [0-9A-Za-z_$]",
                    )
                )
    for g, c in seen.items():
        if c > 1 and GUID_RE.match(g):
            errs.append(("guid:duplicate", f"GlobalId '{g}' used {c} times"))

    geom_errs, geom_warns = _check_geometry_tier0(ents, ref_extent=ref_extent)
    errs.extend(geom_errs)
    warns.extend(geom_warns)
    if collapse_errs:
        errs = collapse(errs)

    for n, (t, b) in ents.items():
        if t in (
            "IFCCARTESIANPOINTLIST2D",
            "IFCCARTESIANPOINTLIST3D",
            "IFCCARTESIANPOINT",
            "IFCDIRECTION",
        ):
            toks = re.findall(r"(?<![\w.#])-?\d+(?![\w.])", b)
            if toks:
                warns.append(
                    (
                        "step:integer_for_real",
                        f"#{n} {t} has integer coordinates (use 1.0 not 1)",
                    )
                )
                break
    return errs, (collapse(warns) if collapse_errs else warns), ents


def _mesh_volume(verts: Any, faces: Any) -> float:
    """Computes unsigned triangle-mesh volume without requiring numpy."""
    total = 0.0
    for idx in range(0, len(faces), 3):
        i0, i1, i2 = int(faces[idx]) * 3, int(faces[idx + 1]) * 3, int(faces[idx + 2]) * 3
        ax, ay, az = float(verts[i0]), float(verts[i0 + 1]), float(verts[i0 + 2])
        bx, by, bz = float(verts[i1]), float(verts[i1 + 1]), float(verts[i1 + 2])
        cx, cy, cz = float(verts[i2]), float(verts[i2 + 1]), float(verts[i2 + 2])
        cx_p = by * cz - bz * cy
        cy_p = bz * cx - bx * cz
        cz_p = bx * cy - by * cx
        total += ax * cx_p + ay * cy_p + az * cz_p
    return abs(total) / 6.0


def _building_has_elements(building: Any, element_util: Any) -> bool:
    """Returns True if an IfcBuilding decomposes into any physical IfcElement."""
    try:
        children = element_util.get_decomposition(building)
        return any(child.is_a("IfcElement") for child in children)
    except Exception:
        return False


def check_tier1(path: str) -> dict[str, Any] | None:
    """Runs IfcOpenShell schema validate, unit resolution, and Body tessellation parity."""
    try:
        import ifcopenshell  # type: ignore[import-not-found]
        import ifcopenshell.validate as v  # type: ignore[import-not-found]
    except Exception:
        return None
    try:
        m = ifcopenshell.open(path)
    except Exception as e:
        return {
            "opens": False,
            "detail": str(e)[:200],
            "issues": None,
            "extraction_errors": [("tier1:open_failed", str(e)[:200])],
        }

    lg = v.json_logger()
    try:
        v.validate(m, lg)
    except Exception as e:
        return {
            "opens": True,
            "detail": "validate crashed: " + str(e)[:150],
            "issues": None,
            "extraction_errors": [("tier1:validate_crashed", str(e)[:150])],
        }
    kinds = Counter((s.get("message") or "").split("\n")[0][:60] for s in lg.statements)

    extraction_errors: list[tuple[str, str]] = []
    unit_scale_m: float | None = None
    try:
        import ifcopenshell.util.unit as unit_util  # type: ignore[import-not-found]

        unit_scale_m = float(unit_util.calculate_unit_scale(m))
    except Exception as e:
        extraction_errors.append(
            ("units:no_length_unit", f"unit resolution failed: {str(e)[:140]}")
        )

    if not extraction_errors:
        try:
            import ifcopenshell.geom as geom  # type: ignore[import-not-found]
            import ifcopenshell.util.element as el_util  # type: ignore[import-not-found]

            settings = geom.settings()
            settings.set("use-world-coords", True)
            buildings = list(m.by_type("IfcBuilding"))
            elements = [e for e in m.by_type("IfcElement")][:100]
            targets = [b for b in buildings if not _building_has_elements(b, el_util)] + elements
            if not buildings and not elements:
                extraction_errors.append(
                    ("geometry:no_buildings", "no IfcBuilding or IfcElement entities")
                )
            for prod in targets:
                name = getattr(prod, "Name", None) or getattr(prod, "GlobalId", None) or str(prod)
                try:
                    shape = geom.create_shape(settings, prod)
                    verts = shape.geometry.verts
                    faces = shape.geometry.faces
                    if not faces or _mesh_volume(verts, faces) < MIN_SOLID_VOLUME:
                        extraction_errors.append(
                            ("geometry:zero_volume", f"{prod.is_a()} '{name}' solid volume ~ 0")
                        )
                except Exception as e:
                    extraction_errors.append(
                        (
                            "geometry:no_body",
                            f"{prod.is_a()} '{name}' no tessellatable Body: {str(e)[:140]}",
                        )
                    )
        except ImportError:
            pass

    return {
        "opens": True,
        "issues": len(lg.statements),
        "top": kinds.most_common(5),
        "unit_scale_m": unit_scale_m,
        "extraction_errors": extraction_errors,
    }


def autofix(text: str) -> tuple[str, list[str]]:
    """Applies mechanical Tier-0 repairs (UnitsInContext, GlobalIds, point-list reals)."""
    ents = parse(text)
    log: list[str] = []
    ua = [n for n, (t, _) in ents.items() if t == "IFCUNITASSIGNMENT"]
    for n, (t, b) in ents.items():
        if t == "IFCPROJECT" and ua:
            a = split_args(b)
            if len(a) > 8 and ref(a[8]) not in ua:
                new_a = ",".join(a[:8] + [f"#{ua[0]}"] + a[9:])

                def _replace_proj(m: re.Match[str], joined: str = new_a) -> str:
                    return m.group(1) + joined + m.group(2)

                text = re.sub(
                    rf"(#{n}\s*=\s*IFCPROJECT\().*?(\);)",
                    _replace_proj,
                    text,
                    count=1,
                    flags=re.S,
                )
                log.append(f"UnitsInContext -> #{ua[0]}")

    used: set[str] = set()
    n_fixed = 0

    def fix_line(m: re.Match[str]) -> str:
        nonlocal n_fixed
        pre, typ, g, rest = m.group(1), m.group(2), m.group(3), m.group(4)
        if typ.upper() in ROOT_TYPES or typ.upper().startswith("IFCREL"):
            if not GUID_RE.match(g) or g in used:
                g = new_guid()
                n_fixed += 1
            used.add(g)
        return f"{pre}{typ}('{g}'{rest}"

    text = re.sub(r"(#\d+\s*=\s*)([A-Za-z0-9_]+)\('([^']*)'(.*)", fix_line, text)
    if n_fixed:
        log.append(f"regenerated {n_fixed} GlobalIds")

    def fl(m: re.Match[str]) -> str:
        return re.sub(r"(?<![\w.#'])(-?\d+)(?![\w.'])", r"\1.", m.group(0))

    new = re.sub(
        r"IFCCARTESIANPOINTLIST2D\(.*?\)\s*,?\s*\)\s*;|IFCCARTESIANPOINTLIST2D\(.*\);",
        fl,
        text,
    )
    if new != text:
        log.append("integer coordinates -> reals")
        text = new
    return text, log


def report(
    path: str,
    display_path: str | None = None,
    *,
    tier0_only: bool = False,
    ref_extent: float | None = None,
) -> dict[str, Any]:
    """Validates an IFC file and returns the structured JSON-serializable report."""
    text = pathlib.Path(path).read_text(encoding="utf-8", errors="replace")
    errs, warns, ents = check_tier0(text, collapse_errs=False, ref_extent=ref_extent)
    t1 = None if tier0_only else check_tier1(path)
    if isinstance(t1, dict):
        if t1.get("opens") is False and not any(c == "tier1:open_failed" for c, _ in errs):
            errs.append(("tier1:open_failed", str(t1.get("detail") or "ifcopenshell.open failed")))
        t1_extract = t1.pop("extraction_errors", []) or []
        seen_pairs = set(errs)
        seen_codes = {c for c, _ in errs}
        for code, detail in t1_extract:
            if code in ("geometry:no_body", "units:no_length_unit") and code in seen_codes:
                continue
            if (code, detail) not in seen_pairs:
                errs.append((code, detail))
                seen_pairs.add((code, detail))
                seen_codes.add(code)
    errs = collapse(errs)
    warns = collapse(warns)
    return {
        "file": display_path or path,
        "ok": not errs,
        "n_entities": len(ents),
        "errors": [{"code": c, "detail": d} for c, d in errs],
        "warnings": [{"code": c, "detail": d} for c, d in warns],
        "tier1_ifcopenshell": t1 if t1 is not None else "unavailable",
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting `--autofix out.ifc` and `--tier0-only`."""
    args = list(sys.argv[1:] if argv is None else argv)
    tier0_only = "--tier0-only" in args
    args = [a for a in args if a != "--tier0-only"]
    ref_extent: float | None = None
    if "--ref-extent" in args:
        idx = args.index("--ref-extent")
        if idx + 1 >= len(args):
            sys.exit("Missing metres value after --ref-extent")
        ref_extent = float(args[idx + 1])
        del args[idx : idx + 2]
    autofix_out: str | None = None
    if "--autofix" in args:
        idx = args.index("--autofix")
        if idx + 1 >= len(args):
            sys.exit("Missing output path after --autofix")
        autofix_out = args[idx + 1]
        del args[idx : idx + 2]
    if len(args) != 1:
        sys.exit(
            "Usage: python -m harness.ifc_validate <file.ifc> [--tier0-only] "
            "[--ref-extent M] [--autofix out.ifc]"
        )
    target = args[0]
    if autofix_out is not None:
        fixed_text, fix_log = autofix(
            pathlib.Path(target).read_text(encoding="utf-8", errors="replace")
        )
        pathlib.Path(autofix_out).write_text(fixed_text, encoding="utf-8")
        print("autofix:", fix_log)
        target = autofix_out
    rep = report(target, tier0_only=tier0_only, ref_extent=ref_extent)
    print(json.dumps(rep, indent=1))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
