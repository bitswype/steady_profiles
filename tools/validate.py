#!/usr/bin/env python3
"""Validate Steady machine profiles. Stdlib only. Same checks in CI.

Profiles are data, never code: closed vocabulary, standard opcodes,
sane ranges, short text, no serials, no URLs, no rider data.
"""
import json, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KNOWN_VERSIONS = {1}
QUIRKS = {"extraByteAfterFlags","fieldScale","fieldOffset","endianness",
          "unflaggedTrailingField","fieldNeverReports","zeroMeansAbsent",
          "fieldAtOffset","flagsUnreliable"}
FIELDS = {"heartRateBpm","stepsPerMin","avgStepsPerMin","strideCount","watts",
          "avgWatts","cadenceRpm","speedKmh","distanceM","resistance",
          "inclinePct","mets","energyKcal","elapsedS","remainingS","elevationGainM"}
# Standard FTMS control point opcodes, per control. Nothing else, ever.
OPCODES = {"resistance":{"0x04"}, "incline":{"0x03"}, "power":{"0x05"},
           "heartRate":{"0x06"}, "speed":{"0x02"}}
ENCODINGS = {"sint16le","uint16le","sint16be","uint16be","uint8","sint8"}
MACHINE_TYPES = {"elliptical","bike","rower"}
STANDARDS = {"ftms-cross-trainer","ftms-indoor-bike","ftms-rower"}
CONFIDENCE = {"verified","community","guessed"}
MAX_BYTES = 16384
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,63}$")
# Serial-shaped: long alnum runs mixing letters and many digits, UUIDs,
# MAC addresses, Johnson style CTM plus digits. Model names survive.
SERIAL_RES = [
    re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"),
    re.compile(r"\b(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}\b"),
    re.compile(r"\b[A-Za-z]{2,4}\d{6,}[A-Za-z0-9]*\b"),
    re.compile(r"\b(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{12,}\b"),
    re.compile(r"\b\d{9,}\b"),
]
URL_RE = re.compile(r"https?://|www\.", re.I)
errors = []

def err(f, msg): errors.append(f"{f}: {msg}")

def check_text(f, path, v, limit=200):
    if not isinstance(v, str): err(f, f"{path} must be text"); return
    if len(v) > limit: err(f, f"{path} is {len(v)} chars, limit {limit}")
    if URL_RE.search(v): err(f, f"{path} contains a URL")

def walk_strings(x, path=""):
    if isinstance(x, str): yield path, x
    elif isinstance(x, dict):
        for k, v in x.items(): yield from walk_strings(v, f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x): yield from walk_strings(v, f"{path}[{i}]")

def num(f, path, v, lo, hi):
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        err(f, f"{path} must be a number"); return None
    if not (lo <= v <= hi): err(f, f"{path}={v} outside {lo} to {hi}")
    return v

def validate(path):
    f = path.name
    raw = path.read_bytes()
    if len(raw) > MAX_BYTES: err(f, f"{len(raw)} bytes, limit {MAX_BYTES}")
    try: p = json.loads(raw)
    except Exception as e: err(f, f"invalid JSON: {e}"); return None
    if not isinstance(p, dict): err(f, "top level must be an object"); return None

    v = p.get("schemaVersion")
    if v not in KNOWN_VERSIONS:
        err(f, f"schemaVersion {v!r} unknown here (known: {sorted(KNOWN_VERSIONS)}). "
               "A newer Steady or validator may know it; refusing cleanly.")
        return None
    for k in ["id","name","machineType","manufacturer","model","match",
              "data","ranges","control","provenance"]:
        if k not in p: err(f, f"missing {k}")
    if errors and "missing" in errors[-1]: pass

    pid = p.get("id","")
    if not isinstance(pid,str) or not ID_RE.match(pid): err(f, f"id {pid!r} not kebab-case")
    if path.stem != pid: err(f, f"filename must be {pid}.json")
    if p.get("machineType") not in MACHINE_TYPES: err(f, "machineType unknown")
    for k, lim in [("name",80),("manufacturer",48),("model",48),("console",48)]:
        if p.get(k) is not None: check_text(f, k, p[k], lim)

    # Privacy: every string in the file, no exceptions.
    for spath, s in walk_strings(p):
        if URL_RE.search(s): err(f, f"{spath} contains a URL")
        for rx in SERIAL_RES:
            m = rx.search(s)
            if m: err(f, f"{spath} looks like a serial or UUID: {m.group(0)!r}. Model, never unit."); break

    m = p.get("match",{})
    if isinstance(m, dict):
        for pre in m.get("advertisedNamePrefixes",[]) or []:
            check_text(f,"match.advertisedNamePrefixes",pre,12)
            if len(str(pre)) > 8: err(f, "name prefixes stay short, they are not serials")
        for k in ["serial","serialNumber","uuid","peripheralUUID"]:
            if k in m: err(f, f"match.{k} is forbidden")

    d = p.get("data",{})
    if isinstance(d, dict):
        if d.get("standard") not in STANDARDS: err(f, "data.standard unknown")
        quirks = d.get("quirks",[])
        if not isinstance(quirks,list) or len(quirks) > 32: err(f, "quirks must be a list of at most 32"); quirks=[]
        for i,q in enumerate(quirks):
            if not isinstance(q,dict): err(f,f"quirks[{i}] must be an object"); continue
            if q.get("type") not in QUIRKS: err(f, f"quirks[{i}].type {q.get('type')!r} not in closed vocabulary")
            if "field" in q and q["field"] not in FIELDS: err(f, f"quirks[{i}].field unknown")
            if "scale" in q: num(f,f"quirks[{i}].scale",q["scale"],0.0001,1000)
            if "offset" in q: num(f,f"quirks[{i}].offset",q["offset"],-10000,10000)
            if "note" in q: check_text(f,f"quirks[{i}].note",q["note"],200)

    r = p.get("ranges",{})
    if isinstance(r, dict):
        bounds = {"resistance":(0,100),"incline":(-20,200),"speed":(0,60),
                  "power":(0,2000),"heartRate":(30,230)}
        for k,(lo,hi) in bounds.items():
            x = r.get(k)
            if x is None: continue
            if not isinstance(x,dict): err(f,f"ranges.{k} must be object or null"); continue
            a=num(f,f"ranges.{k}.min",x.get("min"),lo,hi); b=num(f,f"ranges.{k}.max",x.get("max"),lo,hi)
            if a is not None and b is not None and a >= b: err(f,f"ranges.{k} min must be under max")
            if "step" in x: num(f,f"ranges.{k}.step",x["step"],0.01,50)

    c = p.get("control",{})
    if isinstance(c, dict):
        for k, allowed in OPCODES.items():
            x = c.get(k)
            if x is None: continue
            if not isinstance(x,dict): err(f,f"control.{k} must be object or null"); continue
            if x.get("opcode") not in allowed:
                err(f, f"control.{k}.opcode {x.get('opcode')!r} not in allowlist {sorted(allowed)}")
            if x.get("encoding") not in ENCODINGS: err(f, f"control.{k}.encoding unknown")
            if "scale" in x: num(f,f"control.{k}.scale",x["scale"],0.0001,1000)
            if not isinstance(x.get("verified"), bool): err(f, f"control.{k}.verified must be true or false")
            if "note" in x: check_text(f,f"control.{k}.note",x["note"],200)

    pr = p.get("provenance",{})
    if isinstance(pr, dict):
        if pr.get("confidence") not in CONFIDENCE: err(f, "provenance.confidence unknown")
        for k,lim in [("mappedBy",48),("firmware",64),("notes",300),("date",10)]:
            if pr.get(k) is not None: check_text(f,f"provenance.{k}",pr[k],lim)
        if pr.get("date") and not re.match(r"^\d{4}-\d{2}-\d{2}$", str(pr["date"])):
            err(f, "provenance.date must be YYYY-MM-DD")
    return p

def build_index(profiles):
    return {
        "schemaVersion": 1,
        "profileSchemaVersions": sorted({p["schemaVersion"] for p in profiles}),
        "profiles": [{
            "id": p["id"], "name": p["name"], "machineType": p["machineType"],
            "manufacturer": p["manufacturer"], "model": p["model"],
            "console": p.get("console"), "schemaVersion": p["schemaVersion"],
            "confidence": p.get("provenance",{}).get("confidence"),
            "match": p.get("match",{}), "path": f"profiles/{p['id']}.json",
        } for p in sorted(profiles, key=lambda x: x["id"])],
    }

def main():
    files = sorted((ROOT/"profiles").glob("*.json"))
    if not files: print("No profiles found."); return 1
    profiles, ids = [], set()
    for path in files:
        p = validate(path)
        if p:
            if p["id"] in ids: err(path.name, "duplicate id")
            ids.add(p["id"]); profiles.append(p)
    if "--write-index" in sys.argv and not errors:
        (ROOT/"index.json").write_text(json.dumps(build_index(profiles), indent=2) + "\n")
        print(f"Wrote index.json with {len(profiles)} profile(s).")
    if "--check-index" in sys.argv and not errors:
        idx = ROOT/"index.json"
        if not idx.exists(): err("index.json","missing, run --write-index")
        elif json.loads(idx.read_text()) != build_index(profiles):
            err("index.json","stale, run python3 tools/validate.py --write-index")
    if errors:
        print("Validation failed:\n" + "\n".join("  " + e for e in errors)); return 1
    print(f"OK: {len(profiles)} profile(s) valid."); return 0

if __name__ == "__main__":
    sys.exit(main())
