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
ROOT_TYPES = {
    "IFCPROJECT",
    "IFCSITE",
    "IFCBUILDING",
    "IFCBUILDINGSTOREY",
    "IFCSPACE",
    "IFCPROPERTYSET",
    "IFCBUILDINGELEMENTPROXY",
    "IFCWALL",
    "IFCSLAB",
    "IFCCOLUMN",
    "IFCBEAM",
    "IFCROOF",
    "IFCOPENINGELEMENT",
    "IFCGEOGRAPHICELEMENT",
    "IFCCIVILELEMENT",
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


def check_tier0(
    text: str,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]], dict[int, tuple[str, str]]]:
    """Runs dependency-free STEP, reference, UnitsInContext, GlobalId, and real checks."""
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
    return errs, warns, ents


def check_tier1(path: str) -> dict[str, Any] | None:
    """Runs IfcOpenShell schema open + validate if `ifcopenshell` is importable."""
    try:
        import ifcopenshell  # type: ignore[import-not-found]
        import ifcopenshell.validate as v  # type: ignore[import-not-found]
    except Exception:
        return None
    try:
        m = ifcopenshell.open(path)
    except Exception as e:
        return {"opens": False, "detail": str(e)[:200], "issues": None}
    lg = v.json_logger()
    try:
        v.validate(m, lg)
    except Exception as e:
        return {"opens": True, "detail": "validate crashed: " + str(e)[:150], "issues": None}
    kinds = Counter((s.get("message") or "").split("\n")[0][:60] for s in lg.statements)
    return {"opens": True, "issues": len(lg.statements), "top": kinds.most_common(5)}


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


def report(path: str, display_path: str | None = None) -> dict[str, Any]:
    """Validates an IFC file and returns the structured JSON-serializable report."""
    text = pathlib.Path(path).read_text(encoding="utf-8", errors="replace")
    errs, warns, ents = check_tier0(text)
    t1 = check_tier1(path)
    if isinstance(t1, dict) and t1.get("opens") is False:
        errs.append(("tier1:open_failed", str(t1.get("detail") or "ifcopenshell.open failed")))
    return {
        "file": display_path or path,
        "ok": not errs,
        "n_entities": len(ents),
        "errors": [{"code": c, "detail": d} for c, d in errs],
        "warnings": [{"code": c, "detail": d} for c, d in warns],
        "tier1_ifcopenshell": t1 if t1 is not None else "unavailable",
    }


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("Usage: python -m harness.ifc_validate <model.ifc> [--autofix out.ifc]")
    target = sys.argv[1]
    if "--autofix" in sys.argv:
        out_path = sys.argv[sys.argv.index("--autofix") + 1]
        fixed_text, fix_log = autofix(
            pathlib.Path(target).read_text(encoding="utf-8", errors="replace")
        )
        pathlib.Path(out_path).write_text(fixed_text, encoding="utf-8")
        print("autofix:", fix_log)
        target = out_path
    rep = report(target)
    print(json.dumps(rep, indent=1))
    sys.exit(0 if rep["ok"] else 1)
