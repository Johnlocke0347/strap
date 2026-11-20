#!/usr/bin/env python3
"""ifc_validate.py - STRAP IFC gate pre-checker.

Tier 0: pure Python (no deps) - works inside the agent sandbox.
Tier 1: ifcopenshell schema validation, only if importable.

  python ifc_validate.py model.ifc            # JSON report, exit 1 on errors
  python ifc_validate.py model.ifc --autofix out.ifc   # mechanical repairs, then re-check
"""
import json, re, sys, uuid, random
from collections import Counter

B64 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"
GUID_RE = re.compile(r"^[0-9A-Za-z_$]{22}$")
ROOT_TYPES = {"IFCPROJECT", "IFCSITE", "IFCBUILDING", "IFCBUILDINGSTOREY", "IFCSPACE",
              "IFCPROPERTYSET", "IFCBUILDINGELEMENTPROXY", "IFCWALL", "IFCSLAB", "IFCCOLUMN",
              "IFCBEAM", "IFCROOF", "IFCOPENINGELEMENT", "IFCGEOGRAPHICELEMENT", "IFCCIVILELEMENT"}


def new_guid():
    n = uuid.uuid4().int
    out = []
    for _ in range(22):
        out.append(B64[n % 64]); n //= 64
    return "".join(reversed(out))


def split_args(s):
    args, depth, cur, inq, i = [], 0, [], False, 0
    while i < len(s):
        c = s[i]
        if inq:
            cur.append(c)
            if c == "'":
                if i + 1 < len(s) and s[i + 1] == "'":
                    cur.append("'"); i += 1
                else:
                    inq = False
        elif c == "'":
            inq = True; cur.append(c)
        elif c == "(":
            depth += 1; cur.append(c)
        elif c == ")":
            depth -= 1; cur.append(c)
        elif c == "," and depth == 0:
            args.append("".join(cur).strip()); cur = []
        else:
            cur.append(c)
        i += 1
    args.append("".join(cur).strip())
    return args


def parse(text):
    data = text.split("DATA;", 1)[1] if "DATA;" in text else ""
    data = data.split("ENDSEC;", 1)[0]
    ents = {}
    for stmt in re.split(r";\s*\n", data):
        m = re.match(r"\s*#(\d+)\s*=\s*([A-Za-z0-9_]+)\s*\((.*)\)\s*;?\s*$", stmt.strip(), re.S)
        if m:
            ents[int(m.group(1))] = (m.group(2).upper(), m.group(3))
    return ents


def ref(a):
    m = re.fullmatch(r"#(\d+)", a.strip())
    return int(m.group(1)) if m else None


def check_tier0(text):
    errs, warns = [], []
    if not text.lstrip().startswith("ISO-10303-21;"):
        errs.append(("step:no_header", "missing ISO-10303-21 header"))
    if "END-ISO-10303-21;" not in text:
        errs.append(("step:no_footer", "missing END-ISO-10303-21"))
    ents = parse(text)
    if not ents:
        errs.append(("step:no_entities", "no entities parsed"))
        return errs, warns, ents

    # dangling references
    dangling = set()
    for n, (t, body) in ents.items():
        for r in re.findall(r"#(\d+)", re.sub(r"'[^']*'", "''", body)):
            if int(r) not in ents:
                dangling.add((n, int(r)))
    for n, r in sorted(dangling)[:10]:
        errs.append(("ref:dangling", f"#{n} references undefined #{r}"))

    # project + units  (the failure seen in the real run)
    projs = [(n, b) for n, (t, b) in ents.items() if t == "IFCPROJECT"]
    if len(projs) != 1:
        errs.append(("project:count", f"{len(projs)} IfcProject entities (need 1)"))
    for n, b in projs:
        a = split_args(b)
        u = ref(a[8]) if len(a) > 8 else None
        if u is None or u not in ents:
            errs.append(("units:no_unit_assignment", f"IfcProject #{n} UnitsInContext is {a[8] if len(a)>8 else 'missing'}"))
        elif ents[u][0] != "IFCUNITASSIGNMENT":
            errs.append(("units:not_unit_assignment",
                         f"IfcProject #{n} UnitsInContext -> #{u} is {ents[u][0]}, must be IFCUNITASSIGNMENT"))
        else:
            members = [ref(x) for x in re.findall(r"#\d+", ents[u][1])]
            kinds = []
            for m in members:
                if m in ents and ents[m][0] == "IFCSIUNIT":
                    kinds.append(split_args(ents[m][1])[1])
            if ".LENGTHUNIT." not in kinds:
                errs.append(("units:no_length_unit", f"IfcUnitAssignment #{u} has no LENGTHUNIT"))

    # GlobalIds
    seen = Counter()
    for n, (t, b) in ents.items():
        if t in ROOT_TYPES or t.startswith("IFCREL"):
            a = split_args(b)
            g = a[0].strip("'") if a else ""
            seen[g] += 1
            if not GUID_RE.match(g):
                errs.append(("guid:invalid", f"#{n} {t} GlobalId '{g}' is not 22 chars of [0-9A-Za-z_$]"))
    for g, c in seen.items():
        if c > 1 and GUID_RE.match(g):
            errs.append(("guid:duplicate", f"GlobalId '{g}' used {c} times"))
    # collapse repeated guid errors
    errs = collapse(errs)

    # integers where reals are required
    for n, (t, b) in ents.items():
        if t in ("IFCCARTESIANPOINTLIST2D", "IFCCARTESIANPOINTLIST3D", "IFCCARTESIANPOINT", "IFCDIRECTION"):
            toks = re.findall(r"(?<![\w.#])-?\d+(?![\w.])", b)
            if toks:
                warns.append(("step:integer_for_real", f"#{n} {t} has integer coordinates (use 1.0 not 1)"))
                break
    return errs, warns, ents


def collapse(errs):
    out, counts, order = [], Counter(), []
    for c, d in errs:
        counts[c] += 1
        if counts[c] <= 3:
            out.append((c, d))
    for c, k in counts.items():
        if k > 3:
            out.append((c, f"... {k - 3} more of this kind"))
    return out


def check_tier1(path):
    try:
        import ifcopenshell, ifcopenshell.validate as v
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


def autofix(text):
    ents = parse(text)
    log = []
    # units
    ua = [n for n, (t, _) in ents.items() if t == "IFCUNITASSIGNMENT"]
    for n, (t, b) in ents.items():
        if t == "IFCPROJECT" and ua:
            a = split_args(b)
            if len(a) > 8 and ref(a[8]) not in ua:
                text = text.replace(f"#{n}=IFCPROJECT(", f"#{n}=IFCPROJECT(", 1)
                new_a = a[:8] + [f"#{ua[0]}"] + a[9:]
                text = re.sub(rf"(#{n}\s*=\s*IFCPROJECT\().*?(\);)", lambda m: m.group(1) + ",".join(new_a) + m.group(2), text, count=1, flags=re.S)
                log.append(f"UnitsInContext -> #{ua[0]}")
    # guids
    used, n_fixed = set(), 0
    def fix_line(m):
        nonlocal n_fixed
        pre, typ, g, rest = m.group(1), m.group(2), m.group(3), m.group(4)
        if typ.upper() in ROOT_TYPES or typ.upper().startswith("IFCREL"):
            if not GUID_RE.match(g) or g in used:
                g = new_guid(); n_fixed += 1
            used.add(g)
        return f"{pre}{typ}('{g}'{rest}"
    text = re.sub(r"(#\d+\s*=\s*)([A-Za-z0-9_]+)\('([^']*)'(.*)", fix_line, text)
    if n_fixed:
        log.append(f"regenerated {n_fixed} GlobalIds")
    # integer coords in point lists
    def fl(m):
        return re.sub(r"(?<![\w.#'])(-?\d+)(?![\w.'])", r"\1.", m.group(0))
    new = re.sub(r"IFCCARTESIANPOINTLIST2D\(.*?\)\s*,?\s*\)\s*;|IFCCARTESIANPOINTLIST2D\(.*\);", fl, text)
    if new != text:
        log.append("integer coordinates -> reals"); text = new
    return text, log


def report(path):
    text = open(path, encoding="utf-8", errors="replace").read()
    errs, warns, ents = check_tier0(text)
    t1 = check_tier1(path)
    return {"file": path, "ok": not errs, "n_entities": len(ents),
            "errors": [{"code": c, "detail": d} for c, d in errs],
            "warnings": [{"code": c, "detail": d} for c, d in warns],
            "tier1_ifcopenshell": t1 if t1 is not None else "unavailable"}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    p = sys.argv[1]
    if "--autofix" in sys.argv:
        out = sys.argv[sys.argv.index("--autofix") + 1]
        fixed, log = autofix(open(p, encoding="utf-8", errors="replace").read())
        open(out, "w").write(fixed)
        print("autofix:", log)
        p = out
    r = report(p)
    print(json.dumps(r, indent=1))
    sys.exit(0 if r["ok"] else 1)
