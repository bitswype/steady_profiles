#!/usr/bin/env python3
"""Validate Steady machine profiles. Stdlib only. Same checks in CI.

Profiles are data, never code: closed vocabulary, standard opcodes,
sane ranges, short text, no serials, no URLs, no rider data.
"""
import hashlib, json, math, re, sys, struct
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if "--root" in sys.argv:  # trusted validator, untrusted data tree
    ROOT = Path(sys.argv[sys.argv.index("--root") + 1]).resolve()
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
ID_RE = re.compile(r"^(?!self-check)[a-z0-9]+(?:-[a-z0-9]+)*$")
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

def strict_json(raw, f):
    """Duplicate keys, NaN, Infinity, deep nesting, and non-UTF8 are
    refusals, not interpretations. json.loads accepts all of them by
    default, and a validator that guesses is not a validator."""
    def no_dupes(pairs):
        out = {}
        for k, v in pairs:
            if k in out: raise ValueError(f"duplicate key {k!r}")
            out[k] = v
        return out
    def no_constants(x): raise ValueError(f"non-finite constant {x}")
    text = raw.decode("utf-8")  # raises on bad bytes
    if text.count("{") + text.count("[") > 2000: raise ValueError("absurd nesting or size")
    data = json.loads(text, object_pairs_hook=no_dupes, parse_constant=no_constants)
    def walk(x, d=0):
        if d > 20: raise ValueError("nested too deep")
        if isinstance(x, float) and not math.isfinite(x): raise ValueError("non-finite number")
        if isinstance(x, dict):
            if len(x) > 64: raise ValueError("object too wide")
            for v in x.values(): walk(v, d+1)
        elif isinstance(x, list):
            if len(x) > 512: raise ValueError("list too long")
            for v in x: walk(v, d+1)
        elif isinstance(x, str) and len(x) > 2000: raise ValueError("string too long")
    walk(data)
    return data

def closed(f, path, x, allowed, required=()):
    if not isinstance(x, dict): err(f, f"{path} must be an object"); return False
    for k in sorted(set(x) - set(allowed)): err(f, f"{path}.{k} is not in the closed schema")
    for k in required:
        if k not in x: err(f, f"{path}.{k} is required")
    return True

def is_num(x): return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
def is_int(x): return isinstance(x, int) and not isinstance(x, bool)

FORBIDDEN_KEY_PARTS = ("serial","peripheral","uuid","deviceid","email","password",
    "token","address","phone","location","gps","birth","weight","height","gender",
    "ridername","ageyears","ipaddress","macaddress")
def privacy_scan(f, x, path=""):
    """Keys and values, both. A serial under a creative key name and a
    forbidden key with an innocent value are both refused. Honest
    limits in the docs: this is shape matching, not a proof that free
    text is clean, which is why text is short and a human merges."""
    if isinstance(x, dict):
        for k, v in x.items():
            low = re.sub(r"[^a-z]", "", k.lower())
            if any(part in low for part in FORBIDDEN_KEY_PARTS):
                err(f, f"{path}.{k} is a forbidden field")
            privacy_scan(f, v, f"{path}.{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x): privacy_scan(f, v, f"{path}[{i}]")
    elif isinstance(x, str):
        if URL_RE.search(x): err(f, f"{path} contains a URL")
        if "@" in x: err(f, f"{path} looks like an email or handle with a domain")
        if re.search(r"(?:^|\s)/(?:Users|home|tmp|var)/", x): err(f, f"{path} carries a local file path")
        if path.endswith("evidenceSha256"): return
        for rx in SERIAL_RES:
            m = rx.search(x)
            if m: err(f, f"{path} looks like a serial or UUID. Model, never unit."); break


def validate(path):
    f = path.name
    raw = path.read_bytes()
    if len(raw) > MAX_BYTES: err(f, f"{len(raw)} bytes, limit {MAX_BYTES}")
    try: p = strict_json(raw, f)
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
    if not isinstance(pid,str) or not (3 <= len(pid) <= 64) or not ID_RE.match(pid): err(f, f"id {pid!r} not kebab-case")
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
    strict_profile(f, p)
    privacy_scan(f, p)
    return p

def strict_profile(f, p):
    closed(f, "profile", p, {"schemaVersion","id","name","machineType","manufacturer",
        "model","console","match","data","ranges","control","provenance","status"})
    if p.get("machineType") != "elliptical":
        err(f, "only ellipticals in schema v1 as shipped; bikes and rowers need their own reviewed slice")
    if not is_int(p.get("schemaVersion")): err(f, "schemaVersion must be an integer")
    m = p.get("match") if isinstance(p.get("match"), dict) else {}
    closed(f, "match", m, {"advertisedNamePrefixes","manufacturerName","modelNumber",
        "services","dataCharacteristic","featureBits"})
    prefixes = m.get("advertisedNamePrefixes") or []
    if not isinstance(prefixes, list) or len(prefixes) > 8 or not all(
            isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9]{2,8}", x) for x in prefixes):
        err(f, "match.advertisedNamePrefixes must be at most 8 ASCII prefixes, 2 to 8 chars")
    services = m.get("services") or []
    if not isinstance(services, list) or len(services) > 16 or not all(
            isinstance(x, str) and re.fullmatch(r"[0-9A-Fa-f]{4}", x) for x in services):
        err(f, "match.services must be 16-bit UUIDs")
    if m.get("dataCharacteristic") is not None and not re.fullmatch(
            r"[0-9A-Fa-f]{4}", str(m["dataCharacteristic"])):
        err(f, "match.dataCharacteristic must be a 16-bit UUID")
    if not m.get("modelNumber") and not m.get("featureBits"):
        err(f, "match needs something model-specific: modelNumber or featureBits. A prefix alone hijacks a family")
    bits = m.get("featureBits")
    if bits is not None:
        closed(f, "match.featureBits", bits, {"machine","target"}, {"machine","target"})
        for k in ("machine","target"):
            if isinstance(bits, dict) and not re.fullmatch(r"0x[0-9A-Fa-f]{1,8}", str(bits.get(k,""))):
                err(f, f"match.featureBits.{k} must be 32-bit hex")
    d = p.get("data") if isinstance(p.get("data"), dict) else {}
    closed(f, "data", d, {"standard","quirks"}, {"standard"})
    if d.get("standard") != "ftms-cross-trainer": err(f, "data.standard must be ftms-cross-trainer in v1")
    for i, q in enumerate(d.get("quirks") or []):
        if not isinstance(q, dict): continue
        closed(f, f"quirks[{i}]", q, {"type","value","field","scale","offset","scope",
            "order","width","encoding","additiveOffset","note"}, {"type"})
        if "scale" in q and (not is_num(q["scale"]) or not 0.0001 <= q["scale"] <= 100):
            err(f, f"quirks[{i}].scale outside 0.0001 to 100")
        if q.get("type") == "fieldAtOffset":
            o = q.get("offset")
            if not is_num(o) or o != int(o) or not 0 <= o <= 64:
                err(f, f"quirks[{i}] fieldAtOffset offset must be a whole byte, 0 to 64")
            if q.get("field") == "heartRateBpm":
                err(f, "heart rate from a claimed byte offset is refused in v1: a file does not invent a pulse")
            if not is_int(q.get("width", 2)): err(f, f"quirks[{i}].width must be an integer")
        elif "offset" in q and (not is_num(q["offset"]) or not -1000 <= q["offset"] <= 1000):
            err(f, f"quirks[{i}].offset outside -1000 to 1000")
        if "additiveOffset" in q and (not is_num(q["additiveOffset"]) or not -1000 <= q["additiveOffset"] <= 1000):
            err(f, f"quirks[{i}].additiveOffset outside -1000 to 1000")
        if "value" in q and (not is_int(q["value"]) or not 0 <= q["value"] <= 255):
            err(f, f"quirks[{i}].value must be a byte")
    r = p.get("ranges") if isinstance(p.get("ranges"), dict) else {}
    closed(f, "ranges", r, {"resistance","incline","speed","power","heartRate"})
    for k, (lo, hi) in {"resistance":(0,40),"incline":(-20,100),"speed":(0,60),
                        "power":(0,2000),"heartRate":(30,230)}.items():
        x = r.get(k)
        if x is None: continue
        closed(f, f"ranges.{k}", x, {"min","max","step","unit","source"}, {"min","max"})
        if isinstance(x, dict):
            if not all(is_num(x.get(j)) and lo <= x[j] <= hi for j in ("min","max")):
                err(f, f"ranges.{k} outside {lo} to {hi}")
            if "step" in x and (not is_num(x["step"]) or not 0.05 <= x["step"] <= 10):
                err(f, f"ranges.{k}.step outside 0.05 to 10")
    c = p.get("control") if isinstance(p.get("control"), dict) else {}
    closed(f, "control", c, {"controlPoint","requestControl","resistance","incline",
        "power","heartRate","speed"})
    for k in ("power","heartRate","speed"):
        if c.get(k) is not None:
            err(f, f"control.{k} does not exist in Steady and may not be claimed")
    if c.get("resistance") or c.get("incline"):
        if str(c.get("controlPoint","")).upper() != "2AD9":
            err(f, "control.controlPoint must be the standard 2AD9")
    if "requestControl" in c and not isinstance(c["requestControl"], bool):
        err(f, "control.requestControl must be a boolean")
    for k in ("resistance","incline"):
        x = c.get(k)
        if x is None: continue
        closed(f, f"control.{k}", x, {"opcode","encoding","scale","unit","verified","note"},
               {"opcode","encoding","verified"})
        if isinstance(x, dict):
            scale = x.get("scale", 1)
            if not is_num(scale) or not any(abs(scale-a) < 0.0001 for a in (0.1,1,10)):
                err(f, f"control.{k}.scale must be 0.1, 1, or 10")
            rng = r.get(k) or {}
            enc = x.get("encoding","")
            limit = 127 if enc == "sint8" else 255 if enc == "uint8" else 32767 if str(enc).startswith("sint") else 65535
            if is_num(rng.get("max")) and is_num(scale) and rng["max"] * scale > limit:
                err(f, f"control.{k} range does not fit its encoding")
            if is_num(rng.get("min")) and is_num(scale) and rng["min"] * scale < (-limit-1 if str(enc).startswith("sint") else 0):
                err(f, f"control.{k} range does not fit its encoding")
    st = p.get("status")
    if isinstance(st, dict):
        closed(f, "status", st, {"characteristic","incline","resistance"})
        for k in ("incline","resistance"):
            x = st.get(k)
            if isinstance(x, dict):
                closed(f, f"status.{k}", x, {"opcode","encoding","scale","unit","verified","note"},
                       {"opcode","encoding","verified"})
                if not any(abs(x.get("scale",1)-a) < 0.0001 for a in (0.1,1,10)) if is_num(x.get("scale",1)) else True:
                    err(f, f"status.{k}.scale must be 0.1, 1, or 10")
    pr = p.get("provenance") if isinstance(p.get("provenance"), dict) else {}
    closed(f, "provenance", pr, {"mappedBy","date","firmware","confidence","notes",
        "method","evidence","evidenceSha256"}, {"confidence"})
    if pr.get("evidence") != f"packets/{p.get('id')}/evidence.json":
        err(f, "provenance.evidence must be exactly packets/<id>/evidence.json")
    if not re.fullmatch(r"[0-9a-f]{64}", str(pr.get("evidenceSha256",""))):
        err(f, "provenance.evidenceSha256 must be lowercase SHA-256")

def control_payload(spec, value):
    op = int(spec["opcode"], 16); scale = spec.get("scale", 1)
    raw = round(value * scale); enc = spec["encoding"]
    if enc.endswith("8"):
        return bytes([op, raw & 0xFF])
    fmt = ("<" if enc.endswith("le") else ">") + ("h" if enc.startswith("sint") else "H")
    return bytes([op]) + struct.pack(fmt, raw)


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
    """Returns the computed evidence status. Contributor confidence
    never enters it: packets that replay, control bytes that recompute
    from the profile's own spec, and agreement between what the machine
    confessed and what the profile matches on."""
    f = p["id"] + " evidence"
    pr = p.get("provenance", {})
    if pr.get("method") not in {"auto","calibrated","guided","manual"}:
        err(f, "provenance.method must be auto, calibrated, guided, or manual")
    rel = pr.get("evidence")
    if rel != f"packets/{p['id']}/evidence.json":
        err(f, "evidence path must be exactly packets/<id>/evidence.json"); return "readOnly"
    path = ROOT / rel
    if path.is_symlink() or not path.is_file():
        err(f, "evidence file missing or a symlink"); return "readOnly"
    raw = path.read_bytes()
    if len(raw) > 262144: err(f, "evidence over 256 KB"); return "readOnly"
    if hashlib.sha256(raw).hexdigest() != pr.get("evidenceSha256"):
        err(f, "evidenceSha256 does not match the evidence file. Profile and evidence are bound; regenerate both.")
    try: ev = strict_json(raw, f)
    except Exception as e: err(f, f"invalid evidence JSON: {e}"); return "readOnly"
    if not isinstance(ev, dict): err(f, "evidence must be an object"); return "readOnly"
    closed(f, "evidence", ev, {"evidenceVersion","profileId","method","app",
        "machineReported","fingerprint","reads","decodeGuess","dataPackets",
        "calibrationAnswers","controlTests","statusTranscripts","decodedExamples","notes"})
    if ev.get("profileId") != p["id"]: err(f, "evidence profileId mismatch")
    if ev.get("evidenceVersion") != 1 or not is_int(ev.get("evidenceVersion")):
        err(f, "unknown evidenceVersion")
    privacy_scan(f, ev)
    if isinstance(ev.get("notes"), str) and len(ev["notes"]) > 1000:
        err(f, "evidence notes over 1000 chars")
    # The machine in the evidence is the machine in the profile.
    reported = ev.get("machineReported") if isinstance(ev.get("machineReported"), dict) else {}
    match = p.get("match") or {}
    for evk, mk in (("manufacturer","manufacturerName"), ("modelNumber","modelNumber")):
        if reported.get(evk) and match.get(mk) and str(reported[evk]).lower() != str(match[mk]).lower():
            err(f, f"evidence {evk} disagrees with the profile match")
    bits = ((ev.get("reads") or {}).get("featureBits") or {}) if isinstance(ev.get("reads"), dict) else {}
    if isinstance(bits, dict) and match.get("featureBits"):
        for k in ("machine","target"):
            if bits.get(k) and str(bits[k]).lower() != str(match["featureBits"].get(k,"")).lower():
                err(f, f"evidence feature bits {k} disagree with the profile")
    packets = ev.get("dataPackets")
    if not isinstance(packets, list): err(f, "dataPackets must be a list"); packets = []
    if len(packets) > 256: err(f, "dataPackets over 256")
    distinct, moving, decoded_ok = set(), 0, 0
    for i, pk in enumerate(packets):
        if not isinstance(pk, dict): err(f, f"dataPackets[{i}] must be an object"); continue
        closed(f, f"dataPackets[{i}]", pk, {"tSeconds","hex","expect","characteristic"})
        t = pk.get("tSeconds")
        if not is_num(t) or not 0 <= t <= 86400:
            err(f, f"dataPackets[{i}].tSeconds must be relative seconds")
        hexs = pk.get("hex")
        if not isinstance(hexs, str) or len(hexs) > 512:
            err(f, f"dataPackets[{i}] hex must be short text"); continue
        try: b = bytes.fromhex(hexs.replace(" ", ""))
        except Exception: err(f, f"dataPackets[{i}] hex invalid"); continue
        if not 2 <= len(b) <= 64: err(f, f"dataPackets[{i}] is not an FTMS packet size"); continue
        distinct.add(b)
        try: vals = decode_cross_trainer(b, p["data"].get("quirks", []))
        except Exception as e: err(f, f"dataPackets[{i}] does not decode: {e}"); continue
        decoded_ok += 1
        if (vals.get("stepsPerMin") or 0) >= 25 or (vals.get("watts") or 0) >= 20: moving += 1
        for k, (lo, hi) in SANITY.items():
            v = vals.get(k)
            if v is not None and not (lo <= v <= hi):
                err(f, f"dataPackets[{i}] {k}={v} fails sanity {lo} to {hi}")
        expect = pk.get("expect") or {}
        if not isinstance(expect, dict): err(f, f"dataPackets[{i}].expect must be an object"); continue
        for k, want in expect.items():
            if k not in FIELDS | {"avgSpeedKmh","avgWatts","strideCount","energyKcal","remainingS","distanceM","elapsedS"}:
                err(f, f"dataPackets[{i}].expect.{k} is not a known field"); continue
            if not is_num(want) or vals.get(k) is None or abs(vals[k]-want) > 0.51:
                err(f, f"dataPackets[{i}] {k} decoded {vals.get(k)}, evidence claims {want!r}")
    if len(distinct) < 8:
        err(f, f"evidence needs at least 8 distinct raw packets, has {len(distinct)}. Copies are not evidence")
    if moving < 3:
        err(f, "evidence needs at least 3 moving packets. A still machine is mostly zeros, and zeros fit every theory")
    examples = ev.get("decodedExamples")
    if examples is not None:
        # A ceiling, stated: decoded examples may accompany packets,
        # never replace them, and never lift a status on their own.
        if not isinstance(examples, list) or len(examples) > 20:
            err(f, "decodedExamples must be a list of at most 20")
    # Control bytes recomputed from the profile spec. A transcript that
    # merely looks standard proves nothing about this profile.
    tests = ev.get("controlTests") or []
    if not isinstance(tests, list) or len(tests) > 64:
        err(f, "controlTests must be a list of at most 64"); tests = []
    proven = set()
    for i, t in enumerate(tests):
        if not isinstance(t, dict): err(f, f"controlTests[{i}] must be an object"); continue
        closed(f, f"controlTests[{i}]", t, {"tSeconds","action","sent","response",
            "status","result","observed","target","targetPercentTravel"})
        action = t.get("action")
        sent_hex = t.get("sent")
        try: sent = bytes.fromhex(str(sent_hex).replace(" ", "")) if isinstance(sent_hex, str) else b""
        except Exception: err(f, f"controlTests[{i}] sent hex invalid"); continue
        if action in ("requestControl", "startResume"):
            want = b"\x00" if action == "requestControl" else b"\x07"
            if sent != want: err(f, f"controlTests[{i}] {action} bytes are not the standard ones")
            continue
        if action not in ("resistance", "incline"):
            err(f, f"controlTests[{i}] action {action!r} is not modeled"); continue
        spec = (p.get("control") or {}).get(action)
        if not spec: err(f, f"controlTests[{i}] tests {action} the profile does not claim"); continue
        target = t.get("targetPercentTravel", t.get("target"))
        rng = (p.get("ranges") or {}).get(action) or {}
        if not is_num(target):
            err(f, f"controlTests[{i}] needs a numeric target"); continue
        if is_num(rng.get("min")) and not rng["min"] <= target <= rng["max"]:
            err(f, f"controlTests[{i}] target outside the profile range")
        try: expected = control_payload(spec, target)
        except Exception: err(f, f"controlTests[{i}] spec does not encode"); continue
        if sent != expected:
            err(f, f"controlTests[{i}] sent {sent.hex(' ').upper()} but the profile spec encodes {expected.hex(' ').upper()}")
            continue
        if t.get("response") is not None:
            try: resp = bytes.fromhex(str(t["response"]).replace(" ", ""))
            except Exception: resp = b""
            if len(resp) < 3 or resp[0] != 0x80 or resp[1] != sent[0]:
                err(f, f"controlTests[{i}] response is not the FTMS indication for that opcode")
            elif resp[2] != 0x01:
                err(f, f"controlTests[{i}] machine did not accept the command")
                continue
        if t.get("status"):
            sspec = (p.get("status") or {}).get(action)
            if sspec:
                try: b = bytes.fromhex(str(t["status"]).replace(" ", ""))
                except Exception: b = b""
                value = decode_status(b, sspec)
                if value is None or abs(value - target) > 0.51:
                    err(f, f"controlTests[{i}] status decoded {value}, target {target}")
                    continue
        proven.add(action)
    control = p.get("control") or {}
    claimed = {k for k in ("resistance","incline") if control.get(k)}
    verified = {k for k in claimed if control[k].get("verified") is True}
    for k in sorted(verified - proven):
        err(f, f"control.{k} claims verified with no recomputed control test behind it")
    if pr.get("confidence") == "verified" and verified != claimed:
        err(f, "verified confidence needs every claimed control verified and proven, or no claim")
    if not claimed: return "readOnly"
    if claimed and claimed <= proven and decoded_ok >= 8: return "tested"
    return "partiallyTested"

def load_status():
    """Maintainer-only revocation and kill switch. status.json is not
    in the community PR allowlist and CODEOWNERS covers it, so a
    contributor cannot un-revoke themselves in the same PR that adds a
    profile. Merged into the generated index here, never hand-copied."""
    path = ROOT / "status.json"
    if not path.is_file() or path.is_symlink():
        err("status.json", "missing"); return {"catalogDisabled": True, "revokedProfiles": []}
    try: st = strict_json(path.read_bytes(), "status.json")
    except Exception as e: err("status.json", f"invalid: {e}"); return {"catalogDisabled": True, "revokedProfiles": []}
    closed("status.json", "status", st, {"catalogDisabled","catalogDisabledReason","revokedProfiles"})
    if not isinstance(st.get("catalogDisabled"), bool):
        err("status.json", "catalogDisabled must be a boolean")
    revoked = st.get("revokedProfiles") or []
    if not isinstance(revoked, list) or len(revoked) > 500:
        err("status.json", "revokedProfiles must be a list of at most 500"); revoked = []
    seen = set()
    for i, r in enumerate(revoked):
        if not isinstance(r, dict) or not ID_RE.match(str(r.get("id",""))) or not 3 <= len(str(r.get("id",""))) <= 64:
            err("status.json", f"revokedProfiles[{i}] id is not ASCII kebab"); continue
        closed("status.json", f"revokedProfiles[{i}]", r, {"id","reason"}, {"id"})
        if r["id"] in seen: err("status.json", "duplicate revocation")
        seen.add(r["id"])
        if not isinstance(r.get("reason", ""), str) or len(r.get("reason","")) > 200:
            err("status.json", "revocation reason too long")
    return st

def inventory():
    """The tree is the schema too: regular files only, no symlinks, no
    strays hiding in profiles/ or packets/ for the app or a human to
    trip over later."""
    for base, allowed in (("profiles", None), ("packets", {"README.md"})):
        root = ROOT / base
        if not root.is_dir(): err(base, "missing"); continue
        for path in sorted(root.rglob("*")):
            rel = path.relative_to(ROOT).as_posix()
            if path.is_symlink(): err(rel, "symlinks are refused"); continue
            if path.is_dir(): continue
            if base == "profiles" and not re.fullmatch(r"profiles/[a-z0-9-]+\.json", rel):
                err(rel, "only profiles/<id>.json lives here")
            if base == "packets" and rel != "packets/README.md" and not re.fullmatch(
                    r"packets/[a-z0-9-]+/evidence\.json", rel):
                err(rel, "only packets/<id>/evidence.json lives here")
            if path.stat().st_size > 262144: err(rel, "file over 256 KB")

def build_index(entries, status):
    revoked = {r["id"] for r in status.get("revokedProfiles", []) if isinstance(r, dict)}
    out = {
        "schemaVersion": 1,
        "profileSchemaVersions": sorted({p["schemaVersion"] for p, _, _ in entries}) or [1],
        "profiles": [{
            "id": p["id"], "name": p["name"], "machineType": p["machineType"],
            "manufacturer": p["manufacturer"], "model": p["model"],
            "console": p.get("console"), "schemaVersion": p["schemaVersion"],
            # No contributor confidence in the index. Evidence status
            # is computed by this validator from bound evidence.
            "evidenceStatus": evidence,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "match": p.get("match", {}), "path": f"profiles/{p['id']}.json",
        } for p, raw, evidence in sorted(entries, key=lambda x: x[0]["id"])
          if p["id"] not in revoked],
        "revokedProfiles": status.get("revokedProfiles", []),
        "catalogDisabled": status.get("catalogDisabled", True),
    }
    if status.get("catalogDisabledReason"):
        out["catalogDisabledReason"] = status["catalogDisabledReason"]
    return out

def main():
    try:
        inventory()
        status = load_status()
        files = sorted((ROOT/"profiles").glob("*.json"))
        if len(files) > 500: err("profiles", "over 500 profiles")
        entries, ids = [], set()
        for path in files:
            if path.is_symlink(): continue
            p = validate(path)
            if p:
                if p["id"] in ids: err(path.name, "duplicate id")
                ids.add(p["id"])
                entries.append((p, path.read_bytes(), validate_evidence(p)))
        for d in sorted((ROOT/"packets").glob("*")):
            if d.is_dir() and d.name not in ids:
                err(f"packets/{d.name}", "evidence for a profile that does not exist")
        if "--write-index" in sys.argv and not errors:
            (ROOT/"index.json").write_text(json.dumps(build_index(entries, status), indent=2) + "\n")
            print(f"Wrote index.json with {len(entries)} profile(s).")
        if "--check-index" in sys.argv and not errors:
            idx = ROOT/"index.json"
            if not idx.exists(): err("index.json", "missing, run --write-index")
            else:
                try: current = strict_json(idx.read_bytes(), "index.json")
                except Exception as e: current = None; err("index.json", f"invalid: {e}")
                if current is not None and current != build_index(entries, status):
                    err("index.json", "stale or hand-edited, run python3 tools/validate.py --write-index")
    except Exception as e:  # a crash is a failed validation, never a pass
        err("validator", f"refused on unexpected shape: {type(e).__name__}: {e}")
    if errors:
        print("Validation failed:\n" + "\n".join("  " + e for e in errors)); return 1
    print("OK: profiles valid, evidence recomputed, index honest."); return 0

if __name__ == "__main__":
    sys.exit(main())
