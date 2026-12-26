#!/usr/bin/env python3
"""Validate Steady machine profiles. Stdlib only. Same checks in CI.

Profiles are data, never code: closed vocabulary, standard opcodes,
sane ranges, short text, no serials, no URLs, no rider data.
"""
import hashlib, json, re, sys, struct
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
# Standard FTMS status (0x2ADA) opcodes, per field. Announcements only;
# a profile cannot invent one, and speed or power status is not modeled.
STATUS_OPCODES = {"incline":{"0x06"}, "resistance":{"0x07"}}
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
        if spath.endswith("evidenceSha256"): continue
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
            if "additiveOffset" in q:
                if q.get("type") != "fieldAtOffset": err(f, f"quirks[{i}].additiveOffset is fieldAtOffset only")
                num(f,f"quirks[{i}].additiveOffset",q["additiveOffset"],-1000,1000)
            if q.get("type") == "fieldAtOffset" and "width" in q:
                if q["width"] not in (1,2,3,4): err(f, f"quirks[{i}].width must be 1 to 4")
                if q.get("encoding") not in {"uint8","sint8","uint16le","sint16le","uint16be","sint16be","uint24le","sint24le","uint24be","sint24be","uint32le","sint32le","uint32be","sint32be"}:
                    err(f, f"quirks[{i}].encoding unknown")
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

    st = p.get("status")
    if st is not None:
        if not isinstance(st, dict): err(f, "status must be an object")
        else:
            if str(st.get("characteristic","2ADA")).upper() != "2ADA":
                err(f, "status.characteristic must be the standard 2ADA")
            for k, allowed in STATUS_OPCODES.items():
                x = st.get(k)
                if x is None: continue
                if not isinstance(x,dict): err(f,f"status.{k} must be object or null"); continue
                if x.get("opcode") not in allowed:
                    err(f, f"status.{k}.opcode {x.get('opcode')!r} not in allowlist {sorted(allowed)}")
                if x.get("encoding") not in ENCODINGS: err(f, f"status.{k}.encoding unknown")
                if "scale" in x: num(f,f"status.{k}.scale",x["scale"],0.0001,1000)
                if not isinstance(x.get("verified"), bool): err(f, f"status.{k}.verified must be true or false")
                if "note" in x: check_text(f,f"status.{k}.note",x["note"],200)

    pr = p.get("provenance",{})
    if isinstance(pr, dict):
        if pr.get("confidence") not in CONFIDENCE: err(f, "provenance.confidence unknown")
        for k,lim in [("mappedBy",48),("firmware",64),("notes",300),("date",10)]:
            if pr.get(k) is not None: check_text(f,f"provenance.{k}",pr[k],lim)
        if pr.get("date") and not re.match(r"^\d{4}-\d{2}-\d{2}$", str(pr["date"])):
            err(f, "provenance.date must be YYYY-MM-DD")
    return p

def decode_cross_trainer(b, quirks):
    """FTMS 0x2ACE decode under a profile's quirks. Returns dict or raises."""
    types = {q.get("type") for q in quirks if isinstance(q, dict)}
    scales = {q["field"]: q["scale"] for q in quirks if q.get("type")=="fieldScale" and "field" in q}
    if len(b) < 2: raise ValueError("packet too short")
    flags = struct.unpack_from("<H", b, 0)[0]; pos = 2
    if "extraByteAfterFlags" in types and len(b) > 2 and b[2] == 0: pos += 1
    out = {}
    def take(fmt):
        nonlocal pos
        n = struct.calcsize(fmt)
        if pos + n > len(b): raise ValueError("packet truncated")
        v = struct.unpack_from(fmt, b, pos)[0]; pos += n; return v
    has = lambda bit: bool(flags & (1 << bit))
    if not has(0): out["speedKmh"] = take("<H")/100
    if has(1): out["avgSpeedKmh"] = take("<H")/100
    if has(2): out["distanceM"] = int.from_bytes(b[pos:pos+3],"little"); pos += 3
    if has(3): out["stepsPerMin"] = take("<H") * scales.get("stepsPerMin", 0.1)
    if has(4): out["avgStepsPerMin"] = take("<H") * scales.get("avgStepsPerMin", 0.1)
    if has(5): out["strideCount"] = take("<H") * scales.get("strideCount", 1)
    if has(6): take("<h"); take("<h")
    if has(7): out["inclinePct"] = take("<h")/10; take("<h")
    if has(8): out["resistance"] = take("<h")/10
    if has(9): out["watts"] = take("<h")
    if has(10): out["avgWatts"] = take("<h")
    if has(11): out["energyKcal"] = take("<H"); take("<H"); take("<B")
    if has(12):
        hr = take("<B"); out["heartRateBpm"] = None if hr == 0 else hr
    if has(13): out["mets"] = take("<B")/10
    if has(14): out["elapsedS"] = take("<H")
    if has(15) or ("unflaggedTrailingField" in types and len(b)-pos >= 2):
        out["remainingS"] = take("<H")
    return out

def decode_status(b, spec):
    # Raw divided by scale, same semantics as control. None when the
    # opcode is not this field's or the packet is too short.
    if not spec or len(b) < 2: return None
    if b[0] != int(spec.get("opcode","0x0"), 16): return None
    enc = spec.get("encoding")
    if enc in {"sint16le","uint16le","sint16be","uint16be"}:
        if len(b) < 3: return None
        fmt = ("<" if enc.endswith("le") else ">") + ("h" if enc.startswith("sint") else "H")
        raw = struct.unpack_from(fmt, b, 1)[0]
    elif enc == "uint8": raw = b[1]
    elif enc == "sint8": raw = struct.unpack_from("<b", b, 1)[0]
    else: return None
    return raw / spec.get("scale", 1)

SANITY = {"heartRateBpm":(30,230),"stepsPerMin":(0,240),"watts":(0,1500),
          "speedKmh":(0,40),"resistance":(0,100),"mets":(0,30)}

def validate_evidence(p):
    f = p["id"] + " evidence"
    pr = p.get("provenance", {})
    if pr.get("method") not in {"auto","calibrated","manual"}:
        err(f, "provenance.method must be auto, calibrated, or manual")
    rel = pr.get("evidence")
    if not rel: err(f, "evidence is required: JSON claims need logs behind them"); return
    path = ROOT / rel
    if not str(path.resolve()).startswith(str((ROOT/"packets").resolve())) or not path.exists():
        err(f, f"evidence file missing or outside packets/: {rel}"); return
    raw = path.read_bytes()
    if len(raw) > 262144: err(f, "evidence over 256 KB")
    if hashlib.sha256(raw).hexdigest() != pr.get("evidenceSha256"):
        err(f, "evidenceSha256 does not match the evidence file. Profile and evidence are bound; regenerate both.")
    try: ev = json.loads(raw)
    except Exception as e: err(f, f"invalid evidence JSON: {e}"); return
    if ev.get("profileId") != p["id"]: err(f, "evidence profileId mismatch")
    if ev.get("evidenceVersion") not in {1}: err(f, "unknown evidenceVersion")
    for spath, s in walk_strings(ev):
        if URL_RE.search(s): err(f, f"{spath} contains a URL")
        for rx in SERIAL_RES:
            m = rx.search(s)
            if m and "Sha256" not in spath:
                err(f, f"{spath} looks like a serial or UUID: {m.group(0)!r}"); break
    def keys(x):
        if isinstance(x,dict):
            for k,v in x.items(): yield k; yield from keys(v)
        elif isinstance(x,list):
            for v in x: yield from keys(v)
    for key in {"serial","serialNumber","uuid","peripheralUUID","location","weightKg","ageYears","riderName"} & set(keys(ev)):
        err(f, f"forbidden evidence field {key}")
    packets = ev.get("dataPackets", [])
    for i, pk in enumerate(packets):
        t = pk.get("tSeconds")
        if not isinstance(t,(int,float)) or t < 0 or t > 86400:
            err(f, f"dataPackets[{i}].tSeconds must be relative seconds")
        hexs = str(pk.get("hex","")).replace(" ","")
        try: b = bytes.fromhex(hexs)
        except Exception: err(f, f"dataPackets[{i}] hex invalid"); continue
        if p.get("data",{}).get("standard") == "ftms-cross-trainer":
            try: vals = decode_cross_trainer(b, p["data"].get("quirks",[]))
            except Exception as e: err(f, f"dataPackets[{i}] does not decode: {e}"); continue
            for k,(lo,hi) in SANITY.items():
                v = vals.get(k)
                if v is not None and not (lo <= v <= hi):
                    err(f, f"dataPackets[{i}] {k}={v} fails sanity {lo} to {hi}")
            for k, want in (pk.get("expect") or {}).items():
                if vals.get(k) is None or abs(vals[k]-want) > 0.51:
                    err(f, f"dataPackets[{i}] {k} decoded {vals.get(k)}, evidence claims {want}")
    for i, t in enumerate(ev.get("controlTests", [])):
        sent = str(t.get("sent","")).split()
        if sent:
            op = "0x" + sent[0].lower().zfill(2)
            if op not in {"0x00","0x02","0x03","0x04","0x05","0x06","0x07","0x08"}:
                err(f, f"controlTests[{i}] opcode {op} not standard FTMS")
    # Status claims replay too: a profile that says status announces
    # incline must decode its own evidence transcripts to the targets
    # the rider confirmed.
    for i, t in enumerate(ev.get("controlTests", [])):
        status_hex = t.get("status")
        action = t.get("action")
        spec = (p.get("status") or {}).get(action) if action in STATUS_OPCODES else None
        if not status_hex or not spec: continue
        try: b = bytes.fromhex(str(status_hex).replace(" ",""))
        except Exception: err(f, f"controlTests[{i}] status hex invalid"); continue
        value = decode_status(b, spec)
        want = t.get("targetPercentTravel", t.get("target"))
        if value is None:
            err(f, f"controlTests[{i}] status does not decode under the profile")
        elif isinstance(want,(int,float)) and abs(value-want) > 0.51:
            err(f, f"controlTests[{i}] status decoded {value}, evidence claims {want}")
    if not packets and not ev.get("decodedExamples"):
        err(f, "evidence needs raw dataPackets or, for legacy manual mapping, decodedExamples")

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
            ids.add(p["id"]); profiles.append(p); validate_evidence(p)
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
