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


def _check_geometry_tier0(
    ents: dict[int, tuple[str, str]],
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

    return errs, warns


def check_tier0(
    text: str,
    *,
    collapse_errs: bool = True,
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

    geom_errs, geom_warns = _check_geometry_tier0(ents)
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
) -> dict[str, Any]:
    """Validates an IFC file and returns the structured JSON-serializable report."""
    text = pathlib.Path(path).read_text(encoding="utf-8", errors="replace")
    errs, warns, ents = check_tier0(text, collapse_errs=False)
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
    autofix_out: str | None = None
    if "--autofix" in args:
        idx = args.index("--autofix")
        if idx + 1 >= len(args):
            sys.exit("Missing output path after --autofix")
        autofix_out = args[idx + 1]
        del args[idx : idx + 2]
    if len(args) != 1:
        sys.exit(
            "Usage: python -m harness.ifc_validate <file.ifc> [--tier0-only] [--autofix out.ifc]"
        )
    target = args[0]
    if autofix_out is not None:
        fixed_text, fix_log = autofix(
            pathlib.Path(target).read_text(encoding="utf-8", errors="replace")
        )
        pathlib.Path(autofix_out).write_text(fixed_text, encoding="utf-8")
        print("autofix:", fix_log)
        target = autofix_out
    rep = report(target, tier0_only=tier0_only)
    print(json.dumps(rep, indent=1))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
