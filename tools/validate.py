#!/usr/bin/env python3
"""Validate Steady machine profiles. Stdlib only. Same checks in CI.

Profiles are data, never code: closed vocabulary, standard opcodes,
sane ranges, short text, no serials, no URLs, no rider data.
"""
import datetime, hashlib, json, math, re, sys, struct, unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if "--root" in sys.argv:  # trusted validator, untrusted data tree
    ROOT = Path(sys.argv[sys.argv.index("--root") + 1]).resolve()
# Version 1 described a data layout that was not the published one: two
# flag bytes where there are three, and every field after steps one bit
# off. The same words mean other bytes there, so it is retired, not
# translated. Steady refuses it for the same reason.
KNOWN_VERSIONS = {2}
QUIRKS = {"extraByteAfterFlags","fieldScale","fieldOffset","endianness",
          "unflaggedTrailingField","fieldNeverReports","zeroMeansAbsent",
          "fieldAtOffset","fieldWidth"}
FIELDS = {"heartRateBpm","stepsPerMin","avgStepsPerMin","strideCount","watts",
          "avgWatts","cadenceRpm","speedKmh","distanceM","resistance",
          "inclinePct","mets","energyKcal","elapsedS","remainingS","elevationGainM",
          "avgSpeedKmh","rampAngleDeg"}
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
    # Bidi overrides, zero width joiners, lone surrogates and other
    # format characters are how text displays as something it is not.
    if any(unicodedata.category(c) in ("Cc","Cf","Cs","Co","Zl","Zp") for c in v):
        err(f, f"{path} carries control, format, or private use characters")

def read_capped(path, cap):
    """Size is judged from stat, before the bytes are in memory. A
    five gigabyte profile is a refusal, not an allocation."""
    if path.stat().st_size > cap: raise ValueError(f"over {cap} bytes")
    raw = path.read_bytes()
    if len(raw) > cap: raise ValueError(f"over {cap} bytes")
    return raw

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
            for k, v in x.items():
                if len(k) > 64 or any(unicodedata.category(c) in ("Cc","Cf","Cs","Co") for c in k):
                    raise ValueError("strange key")
                walk(v, d+1)
        elif isinstance(x, list):
            if len(x) > 512: raise ValueError("list too long")
            for v in x: walk(v, d+1)
        elif isinstance(x, str):
            if len(x) > 2000: raise ValueError("string too long")
            if any(unicodedata.category(c) in ("Cs","Co") for c in x):
                raise ValueError("lone surrogate or private use character")
        elif isinstance(x, (int, float)) and not isinstance(x, bool):
            # Nothing in a profile is near an epoch second, let alone a
            # millisecond. Absolute time is rider data wearing a number.
            if abs(x) > 100_000_000: raise ValueError("number too large for machine data")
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
        if re.search(r"(?:^|[\s\"'(])/(?:Users|home|tmp|var|private)/", x) or "file://" in x.lower() or "\\Users\\" in x:
            err(f, f"{path} carries a local file path")
        if any(unicodedata.category(c) in ("Cc","Cf","Zl","Zp") for c in x):
            err(f, f"{path} carries control or format characters")
        if path.endswith("evidenceSha256"): return
        for rx in SERIAL_RES:
            m = rx.search(x)
            if m: err(f, f"{path} looks like a serial or UUID. Model, never unit."); break


def validate(path):
    f = path.name
    try: raw = read_capped(path, MAX_BYTES)
    except Exception as e: err(f, str(e)); return None
    try: p = strict_json(raw, f)
    except Exception as e: err(f, f"invalid JSON: {e}"); return None
    if not isinstance(p, dict): err(f, "top level must be an object"); return None

    v = p.get("schemaVersion")
    if v == 1 and is_int(v):
        err(f, "schemaVersion 1 is retired: it read the standard data layout wrong. "
               "Learn the machine again in a current Steady and share that profile.")
        return None
    if not is_int(v) or v not in KNOWN_VERSIONS:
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
    # Same limits the app enforces on a download, so a profile that
    # passes here is one the app will actually accept.
    for k, lim in [("name",80),("manufacturer",40),("model",40),("console",40)]:
        if p.get(k) is not None: check_text(f, k, p[k], lim)
    for k in ("name","manufacturer","model"):
        if not isinstance(p.get(k), str) or not p[k].strip(): err(f, f"{k} must be nonempty text")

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
        if pr.get("date"):
            try: datetime.date.fromisoformat(str(pr["date"]))
            except Exception: err(f, "provenance.date must be a real YYYY-MM-DD date")
    strict_profile(f, p)
    privacy_scan(f, p)
    return p

SCALED_FIELDS = {"speedKmh","avgSpeedKmh","distanceM","stepsPerMin","avgStepsPerMin",
    "strideCount","elevationGainM","inclinePct","rampAngleDeg","resistance","watts",
    "avgWatts","energyKcal","mets"}
SUPPRESSIBLE = {"speedKmh","avgSpeedKmh","distanceM","stepsPerMin","cadenceRpm",
    "avgStepsPerMin","strideCount","elevationGainM","inclinePct","rampAngleDeg",
    "resistance","watts","avgWatts","energyKcal","heartRateBpm","mets","elapsedS","remainingS"}
OFFSET_FIELDS = {"speedKmh","stepsPerMin","cadenceRpm","avgStepsPerMin","strideCount",
    "distanceM","resistance","inclinePct","watts","avgWatts","heartRateBpm","mets",
    "energyKcal","elapsedS","remainingS"}
ENCODING_WIDTHS = {"uint8":1,"sint8":1,"uint16le":2,"sint16le":2,"uint16be":2,"sint16be":2,
    "uint24le":3,"sint24le":3,"uint24be":3,"sint24be":3,"uint32le":4,"sint32le":4,
    "uint32be":4,"sint32be":4}

def quirk_matrix(f, quirks):
    """The app's closed quirk matrix, mirrored. A quirk is honored only
    in the exact shape the decoder applies: required parameters present,
    no parameters the type does not use, no duplicates or contradictions
    where file order would silently decide. If this and the app disagree,
    a merged profile is one the app refuses, which is a broken promise
    to the contributor, so they are kept the same on purpose."""
    if not isinstance(quirks, list): return
    seen, by_field = set(), {}
    for i, q in enumerate(quirks):
        if not isinstance(q, dict): continue
        closed(f, f"quirks[{i}]", q, {"type","value","field","scale","offset","scope",
            "order","width","encoding","additiveOffset","packetFlags","packetLength","note"}, {"type"})
        t, field = q.get("type"), q.get("field")
        if field is not None and field not in FIELDS:
            err(f, f"quirks[{i}].field unknown"); continue
        key = (t, q.get("scope") or field or "packet") if t == "endianness" else (t, field or "")
        if key in seen: err(f, f"quirks[{i}] repeats {t} for {field or 'the packet'}")
        seen.add(key)
        if field: by_field.setdefault(field, set()).add(t)
        params = {k for k in q if k not in ("type","field","note")}
        def only(allowed, required=()):
            if not params <= set(allowed) or not set(required) <= params:
                err(f, f"quirks[{i}] {t} parameters {sorted(params)} are not the shape the decoder honors")
                return False
            return True
        if "scale" in q and (not is_num(q["scale"]) or not 0.0001 <= q["scale"] <= 100):
            err(f, f"quirks[{i}].scale outside 0.0001 to 100")
        if "additiveOffset" in q and (not is_num(q["additiveOffset"]) or not -1000 <= q["additiveOffset"] <= 1000):
            err(f, f"quirks[{i}].additiveOffset outside -1000 to 1000")
        if "note" in q: check_text(f, f"quirks[{i}].note", q["note"], 200)
        if t == "extraByteAfterFlags":
            only({"value"}, {"value"})
            if field is not None: err(f, f"quirks[{i}] extra byte names a field")
            if not is_int(q.get("value")) or not 0 <= q["value"] <= 255:
                err(f, f"quirks[{i}].value must be a byte")
        elif t == "fieldScale":
            only({"scale"}, {"scale"})
            if field not in SCALED_FIELDS: err(f, f"quirks[{i}] scales a field the decoder does not scale")
        elif t == "fieldOffset":
            only({"offset"}, {"offset"})
            if field not in SCALED_FIELDS: err(f, f"quirks[{i}] offsets a field the decoder does not offset")
            if not is_num(q.get("offset")) or not -1000 <= q["offset"] <= 1000:
                err(f, f"quirks[{i}].offset outside -1000 to 1000")
        elif t == "endianness":
            only({"scope","order"}, {"order"})
            if str(q.get("order","")).lower() not in ("little","big","le","be"):
                err(f, f"quirks[{i}].order unknown")
            if q.get("scope") is not None and field is not None:
                err(f, f"quirks[{i}] endianness has both scope and field")
            endian_fields = (SCALED_FIELDS | {"elapsedS","remainingS"}) - {"mets"}
            if q.get("scope") not in (None, "packet") and q.get("scope") not in endian_fields:
                err(f, f"quirks[{i}] endianness scope the decoder cannot apply")
            if field is not None and field not in endian_fields:
                err(f, f"quirks[{i}] endianness field the decoder cannot apply")
        elif t == "unflaggedTrailingField":
            only(set())
            if field not in ("remainingS","elapsedS"):
                err(f, f"quirks[{i}] unflagged trailing field the decoder cannot honor")
        elif t == "fieldWidth":
            # One field is known to come in two sizes. Two bytes is the
            # default and needs no quirk.
            only({"width"}, {"width"})
            if field != "resistance" or not is_int(q.get("width")) or q["width"] != 1:
                err(f, f"quirks[{i}] fieldWidth is one byte resistance and nothing else")
        elif t in ("fieldNeverReports","zeroMeansAbsent"):
            only(set())
            if field not in SUPPRESSIBLE: err(f, f"quirks[{i}] suppresses a field the decoder cannot suppress")
        elif t == "fieldAtOffset":
            # Bound to the calibrated layout, exactly as the app requires:
            # an offset is a claim about one flags word and one packet
            # length. On any other layout those bytes are a neighbour.
            only({"offset","width","encoding","scale","additiveOffset","packetFlags","packetLength"},
                 {"offset","width","encoding","scale","packetFlags","packetLength"})
            if field not in OFFSET_FIELDS: err(f, f"quirks[{i}] fieldAtOffset field the decoder cannot place")
            if field == "heartRateBpm":
                err(f, "heart rate from a claimed byte offset is refused: a file does not invent a pulse")
            o, w = q.get("offset"), q.get("width")
            flags, length = q.get("packetFlags"), q.get("packetLength")
            if not is_int(o) or not 3 <= o <= 64:
                err(f, f"quirks[{i}] fieldAtOffset offset must be a whole byte, 3 to 64, after the flags")
            if not is_int(w) or not 1 <= w <= 4:
                err(f, f"quirks[{i}] fieldAtOffset width must be 1 to 4")
            elif ENCODING_WIDTHS.get(q.get("encoding")) != w:
                err(f, f"quirks[{i}] reads a field {w} bytes wide as {q.get('encoding')!r}")
            if not is_int(flags) or not 0 <= flags <= 65535:
                err(f, f"quirks[{i}] packetFlags must be a 16 bit flags word")
            if not is_int(length) or not 4 <= length <= 68:
                err(f, f"quirks[{i}] packetLength must be 4 to 68")
            if is_int(o) and is_int(w) and is_int(length) and o + w > length:
                err(f, f"quirks[{i}] field runs past its own packetLength")
        elif t in QUIRKS:
            err(f, f"quirks[{i}] {t} is not honored")
    for field, types in by_field.items():
        if "fieldAtOffset" in types and types & {"fieldScale","fieldOffset","fieldNeverReports"}:
            err(f, f"{field} is read at an offset and also rescaled, offset, or suppressed")
        if "fieldNeverReports" in types and types & {"fieldScale","fieldOffset","zeroMeansAbsent","unflaggedTrailingField"}:
            err(f, f"{field} never reports and also describes how to read it")


def strict_profile(f, p):
    closed(f, "profile", p, {"schemaVersion","id","name","machineType","manufacturer",
        "model","console","match","data","ranges","control","provenance","status"})
    if p.get("machineType") != "elliptical":
        err(f, "only ellipticals so far; bikes and rowers need their own reviewed slice")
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
    for k in ("manufacturerName","modelNumber"):
        if m.get(k) is not None:
            check_text(f, f"match.{k}", m[k], 64)
            if isinstance(m[k], str) and not m[k].strip(): err(f, f"match.{k} is blank")
    if len(set(prefixes)) != len(prefixes) if isinstance(prefixes, list) else False:
        err(f, "duplicate name prefixes")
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
    if d.get("standard") != "ftms-cross-trainer": err(f, "data.standard must be ftms-cross-trainer")
    quirk_matrix(f, d.get("quirks") or [])
    r = p.get("ranges") if isinstance(p.get("ranges"), dict) else {}
    closed(f, "ranges", r, {"resistance","incline","speed","power","heartRate"})
    for k, (lo, hi) in {"resistance":(0,40),"incline":(0,100),"speed":(0,60),
                        "power":(0,2000),"heartRate":(30,230)}.items():
        x = r.get(k)
        if x is None: continue
        closed(f, f"ranges.{k}", x, {"min","max","step","unit","source"}, {"min","max"})
        if isinstance(x, dict):
            if not all(is_num(x.get(j)) and lo <= x[j] <= hi for j in ("min","max")):
                err(f, f"ranges.{k} outside {lo} to {hi}")
            if "step" in x and (not is_num(x["step"]) or not 0.05 <= x["step"] <= 10):
                err(f, f"ranges.{k}.step outside 0.05 to 10")
            for t in ("unit","source"):
                if x.get(t) is not None: check_text(f, f"ranges.{k}.{t}", x[t], 64)
            if k == "resistance" and is_num(x.get("min")):
                # The app's downloaded bounds, mirrored.
                if not 0 <= x["min"] <= 5: err(f, "ranges.resistance.min outside 0 to 5")
                if "step" in x and is_num(x["step"]) and not 0.5 <= x["step"] <= 5:
                    err(f, "ranges.resistance.step outside 0.5 to 5")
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
            if x.get("unit") is not None: check_text(f, f"control.{k}.unit", x["unit"], 32)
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
    """FTMS 0x2ACE decode under a profile's quirks, mirroring the app
    decoder. The layout is the published one: 24 bits of flags, average
    steps sharing a bit with steps per minute, and direction of movement
    in bit 15 with no bytes of its own. Truncated packets are refused
    whole, fieldScale is the absolute multiplier, fieldOffset lands
    after, endianness per packet or field, fieldAtOffset only on its
    calibrated flags and length, suppressions last. Two decoders that
    disagree would let evidence prove a reading the app never makes."""
    quirks = [q for q in quirks if isinstance(q, dict)]
    if len(b) < 3 or len(b) > 128: raise ValueError("packet size no console sends")
    flags = int.from_bytes(b[:3], "little"); pos = 3
    extra = [q for q in quirks if q.get("type") == "extraByteAfterFlags"]
    if extra:
        if len(b) <= 3 or b[3] != extra[0].get("value", 0):
            raise ValueError("extra byte mismatch: not the layout described")
        pos += 1
    scales = {q["field"]: q["scale"] for q in quirks if q.get("type")=="fieldScale" and "field" in q and is_num(q.get("scale"))}
    offsets = {q["field"]: q["offset"] for q in quirks if q.get("type")=="fieldOffset" and "field" in q and is_num(q.get("offset"))}
    trailing = {q.get("field") for q in quirks if q.get("type")=="unflaggedTrailingField"}
    level_bytes = 1 if any(q.get("type") == "fieldWidth" and q.get("field") == "resistance"
                           and q.get("width") == 1 for q in quirks) else 2
    packet_big, field_big = False, {}
    for q in quirks:
        if q.get("type") != "endianness": continue
        big = str(q.get("order","")).lower() in ("big","be")
        if q.get("scope") and q["scope"] != "packet": field_big[q["scope"]] = big
        elif q.get("field"): field_big[q["field"]] = big
        else: packet_big = big
    has = lambda bit: bool(flags & (1 << bit))
    expected = pos
    for bit, n in ((1,2),(2,3),(3,4),(4,2),(5,4),(6,4),(7,level_bytes),(8,2),(9,2),(10,5),(11,1),(12,1)):
        if has(bit): expected += n
    if not has(0): expected += 2
    if has(13) or "elapsedS" in trailing: expected += 2
    if has(14) or "remainingS" in trailing: expected += 2
    if len(b) < expected: raise ValueError("packet truncated")
    out = {}
    def take(field, size, signed=False):
        nonlocal pos
        raw = int.from_bytes(b[pos:pos+size],
                             "big" if field_big.get(field, packet_big) else "little",
                             signed=signed)
        pos += size; return raw
    def scaled(field, raw, standard):
        return raw * scales.get(field, standard) + offsets.get(field, 0)
    if not has(0): out["speedKmh"] = scaled("speedKmh", take("speedKmh",2), 0.01)
    if has(1): out["avgSpeedKmh"] = scaled("avgSpeedKmh", take("avgSpeedKmh",2), 0.01)
    if has(2): out["distanceM"] = scaled("distanceM", take("distanceM",3), 1)
    if has(3):
        out["stepsPerMin"] = scaled("stepsPerMin", take("stepsPerMin",2), 1)
        out["avgStepsPerMin"] = scaled("avgStepsPerMin", take("avgStepsPerMin",2), 1)
    if has(4): out["strideCount"] = scaled("strideCount", take("strideCount",2), 0.1)
    if has(5):
        out["elevationGainM"] = scaled("elevationGainM", take("elevationGainM",2), 1)
        take("elevationGainM",2)
    if has(6):
        out["inclinePct"] = scaled("inclinePct", take("inclinePct",2,True), 0.1)
        out["rampAngleDeg"] = scaled("rampAngleDeg", take("rampAngleDeg",2,True), 0.1)
    if has(7):
        out["resistance"] = (scaled("resistance", take("resistance",1), 1) if level_bytes == 1
                             else scaled("resistance", take("resistance",2,True), 0.1))
    if has(8): out["watts"] = scaled("watts", take("watts",2,True), 1)
    if has(9): out["avgWatts"] = scaled("avgWatts", take("avgWatts",2,True), 1)
    if has(10):
        out["energyKcal"] = scaled("energyKcal", take("energyKcal",2), 1)
        take("energyKcal",2); pos += 1
    if has(11):
        hr = b[pos]; pos += 1
        out["heartRateBpm"] = None if hr == 0 else hr
    if has(12):
        out["mets"] = scaled("mets", b[pos], 0.1); pos += 1
    if has(13) or "elapsedS" in trailing: out["elapsedS"] = take("elapsedS",2)
    if has(14) or "remainingS" in trailing: out["remainingS"] = take("remainingS",2)
    for q in quirks:
        if q.get("type") != "fieldAtOffset" or not q.get("field"): continue
        field = {"cadenceRpm": "stepsPerMin"}.get(q["field"], q["field"])
        # Direction of movement moves no bytes, so it is not the layout.
        if not is_int(q.get("packetFlags")) or q["packetFlags"] & 0x7FFF != flags & 0x7FFF \
                or q.get("packetLength") != len(b):
            out.pop(field, None); continue   # another layout: refused, not a neighbour
        o, w, enc = q["offset"], q["width"], str(q.get("encoding",""))
        raw = int.from_bytes(b[o:o+w], "big" if enc.endswith("be") else "little",
                             signed=enc.startswith("sint"))
        out[field] = raw * q.get("scale", 1) + q.get("additiveOffset", 0)
    for q in quirks:
        field = {"cadenceRpm": "stepsPerMin"}.get(q.get("field"), q.get("field"))
        if q.get("type") == "fieldNeverReports": out.pop(field, None)
        elif q.get("type") == "zeroMeansAbsent" and out.get(field) == 0: out.pop(field, None)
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

def short_hex(v): return isinstance(v, str) and len(v) <= 512 and bool(re.fullmatch(r"[0-9A-Fa-f ]*", v))

# What the calibration wizard asks about, the decoder's name for it, and
# how far a reading by eye may sit from the bytes. The app's numbers.
GUIDED_FIELDS = {"resistance":("resistance",0.6), "cadence":("stepsPerMin",3.0),
                 "watts":("watts",5.0), "incline":("inclinePct",1.6)}

def validate_guided(f, p, ev):
    """The evidence file the app's guided calibration writes, exactly as
    it writes it: one steady packet per step and what the rider read off
    the console at that step. Nothing it concluded is believed. The
    packets are decoded again under the profile and held against the
    readings. It carries no control bytes, so a guided profile never
    counts as tested here, only partially."""
    closed(f, "evidence", ev, {"evidenceVersion","profileID","method","principle",
        "simulated","confidence","dataCharacteristic","namePrefix","manufacturer",
        "modelNumber","quirks","verifiedFields","control","incline","resistanceMax",
        "questionsAsked","skippedReadings","recoveries","notes","steps","statusPacketHex"},
        {"evidenceVersion","profileID","simulated","confidence","quirks","control",
         "incline","verifiedFields","steps","statusPacketHex"})
    privacy_scan(f, ev)
    match = p.get("match") or {}
    if ev.get("evidenceVersion") != 1 or not is_int(ev.get("evidenceVersion")):
        err(f, "unknown evidenceVersion")
    if ev.get("profileID") != p["id"]: err(f, "evidence profileID mismatch")
    if ev.get("simulated") is not False:
        err(f, "a simulated machine teaches nobody. Only real calibrations are published")
    if ev.get("confidence") not in ("fair","good","high"):
        err(f, "calibration confidence is too low to publish")
    if (p.get("provenance") or {}).get("confidence") == "verified" and ev.get("confidence") == "fair":
        err(f, "the profile claims more confidence than its calibration reached")
    if ev.get("quirks") != (p.get("data") or {}).get("quirks", []):
        err(f, "the profile's quirks are not the ones this calibration found")
    if str(ev.get("dataCharacteristic","")).upper() != str(match.get("dataCharacteristic","")).upper():
        err(f, "evidence dataCharacteristic disagrees with the profile")
    for evk, mk in (("manufacturer","manufacturerName"), ("modelNumber","modelNumber")):
        if str(ev.get(evk) or "").lower()[:40] != str(match.get(mk) or "").lower():
            err(f, f"evidence {evk} disagrees with the profile match")
    for k, count, limit in (("notes",64,400), ("recoveries",64,400)):
        items = ev.get(k) or []
        if not isinstance(items, list) or len(items) > count: err(f, f"{k} must be a list of at most {count}"); continue
        for i, x in enumerate(items):
            texts = [x] if k == "notes" else list(x.values()) if isinstance(x, dict) else [None]
            if k == "recoveries": closed(f, f"recoveries[{i}]", x, {"stepID","kind","field","copy"})
            for t in texts: check_text(f, f"{k}[{i}]", t, limit)
    for k in ("questionsAsked","skippedReadings"):
        if k in ev and (not is_int(ev[k]) or not 0 <= ev[k] <= 1000): err(f, f"{k} must be a small count")
    if ev.get("resistanceMax") is not None: num(f, "resistanceMax", ev["resistanceMax"], 0, 100)
    if ev.get("principle") is not None: check_text(f, "principle", ev["principle"], 200)
    if closed(f, "incline", ev.get("incline"), {"source","unit","maximum"}, {"source"}):
        if ev["incline"].get("source") not in ("data","status","none","unverified"): err(f, "incline.source unknown")
        if ev["incline"].get("unit") is not None: check_text(f, "incline.unit", ev["incline"]["unit"], 32)
        if ev["incline"].get("maximum") is not None: num(f, "incline.maximum", ev["incline"]["maximum"], 0, 100)
    verified_fields = ev.get("verifiedFields")
    if closed(f, "verifiedFields", verified_fields, set(GUIDED_FIELDS)):
        for k, x in verified_fields.items():
            if closed(f, f"verifiedFields.{k}", x, {"verified","cases","inliers","method"}, {"verified"}):
                if x.get("method") is not None: check_text(f, f"verifiedFields.{k}.method", x["method"], 200)
    else: verified_fields = {}

    steps = ev.get("steps")
    if not isinstance(steps, list) or len(steps) > 64: err(f, "steps must be a list of at most 64"); steps = []
    distinct, moving, levels, answers = set(), 0, set(), {k: [] for k in GUIDED_FIELDS}
    for i, st in enumerate(steps):
        if not closed(f, f"steps[{i}]", st, {"id","readings","characteristic","packetHex","packets"},
                      {"id","readings"}): continue
        check_text(f, f"steps[{i}].id", st.get("id"), 64)
        readings = st.get("readings")
        if not closed(f, f"steps[{i}].readings", readings, set(GUIDED_FIELDS)): continue
        if not all(is_num(v) and 0 <= v <= 2000 for v in readings.values()):
            err(f, f"steps[{i}] has a reading no console shows"); continue
        for v in [readings["incline"]] if "incline" in readings else []: answers["incline"].append((v, None))
        if st.get("packetHex") is None: continue
        if str(st.get("characteristic","")).upper() != str(match.get("dataCharacteristic","")).upper():
            err(f, f"steps[{i}] packet is from another characteristic"); continue
        try:
            if not short_hex(st["packetHex"]): raise ValueError("not short hex")
            b = bytes.fromhex(st["packetHex"].replace(" ", ""))
            vals = decode_cross_trainer(b, p["data"].get("quirks", []))
        except Exception as e: err(f, f"steps[{i}] does not decode: {e}"); continue
        distinct.add(b)
        if (vals.get("stepsPerMin") or 0) >= 25 or (vals.get("watts") or 0) >= 20: moving += 1
        if vals.get("resistance") is not None: levels.add(round(vals["resistance"], 1))
        for k, (lo, hi) in SANITY.items():
            if vals.get(k) is not None and not lo <= vals[k] <= hi:
                err(f, f"steps[{i}] {k}={vals[k]} fails sanity {lo} to {hi}")
        for k, v in readings.items():
            got = vals.get(GUIDED_FIELDS[k][0])
            if k == "incline": answers[k][-1] = (v, got)
            else: answers[k].append((v, got))
    if len(distinct) < 6: err(f, f"evidence needs at least 6 distinct packets, has {len(distinct)}")
    if moving < 3: err(f, "evidence needs at least 3 moving packets")
    if len(levels) < 2: err(f, "resistance never changed in the packets, so nothing was learned about it")

    # Riders misread a console now and then, so one odd answer in four is
    # a person. More than that is a profile that does not read the machine.
    def agree(pairs, limit):
        good = [w for w, got in pairs if got is not None and abs(got - w) <= limit(w)]
        return good, len(pairs) - len(good) <= len(pairs) // 4
    spec = (p.get("status") or {}).get("incline")
    announced = []
    heard = ev.get("statusPacketHex")
    if not isinstance(heard, list) or len(heard) > 120 or not all(short_hex(x) for x in heard):
        err(f, "statusPacketHex must be a list of at most 120 short hex strings"); heard = []
    for x in heard:
        try: value = decode_status(bytes.fromhex(x.replace(" ", "")), spec)
        except Exception: value = None
        if value is not None: announced.append(value)
    if (p.get("status") or {}).get("resistance"):
        err(f, "guided calibration does not prove resistance announcements")
    if spec:
        limit = GUIDED_FIELDS["incline"][1]
        asked = {w for w, _ in answers["incline"]}
        proven = {w for w in asked if any(abs(a - w) <= limit for a in announced)}
        if len(proven) < 2 or len(proven) < len(asked):
            err(f, "status announcements do not carry the inclines the rider read")
    for k, (_, tolerance) in GUIDED_FIELDS.items():
        pairs = answers[k]
        if k == "incline": pairs = [x for x in pairs if x[1] is not None]
        good, ok = agree(pairs, lambda w: max(tolerance, abs(w) * 0.05) if k == "watts" else tolerance)
        if not ok:
            err(f, f"{k}: only {len(good)} of {len(pairs)} console readings match the packets under this profile")
        if (verified_fields.get(k) or {}).get("verified") is True and not good and not (k == "incline" and spec):
            err(f, f"{k} is called verified and no reading in the evidence shows it")
    if (verified_fields.get("resistance") or {}).get("verified") is not True:
        err(f, "resistance was not verified, and a profile without it is not worth publishing")

    c = ev.get("control")
    closed(f, "control", c, {"characteristic","works","verified","determined","encoding","verifiedBy","note"})
    c = c if isinstance(c, dict) else {}
    for k in ("characteristic","encoding","verifiedBy","note"):
        if c.get(k) is not None: check_text(f, f"control.{k}", c[k], 400)
    claims = p.get("control") or {}
    if claims.get("incline"): err(f, "guided calibration never proves incline control")
    claim = claims.get("resistance")
    if not claim: return "readOnly"
    want = {"tenths": 10, "whole": 1}.get(c.get("encoding"))
    if not (c.get("works") is True and c.get("verified") is True) or want is None \
            or claim.get("scale", 1) != want or claim.get("encoding") != "sint16le" \
            or str(c.get("characteristic","")).upper() != "2AD9":
        err(f, "the control claim is not the one this calibration verified")
    return "partiallyTested"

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
    try: raw = read_capped(path, 262144)
    except Exception: err(f, "evidence over 256 KB"); return "readOnly"
    if hashlib.sha256(raw).hexdigest() != pr.get("evidenceSha256"):
        err(f, "evidenceSha256 does not match the evidence file. Profile and evidence are bound; regenerate both.")
    try: ev = strict_json(raw, f)
    except Exception as e: err(f, f"invalid evidence JSON: {e}"); return "readOnly"
    if not isinstance(ev, dict): err(f, "evidence must be an object"); return "readOnly"
    if (pr.get("method") == "guided") != (ev.get("method") == "guided"):
        err(f, "profile and evidence disagree about guided calibration"); return "readOnly"
    if ev.get("method") == "guided": return validate_guided(f, p, ev)
    closed(f, "evidence", ev, {"evidenceVersion","profileId","method","app",
        "machineReported","fingerprint","reads","decodeGuess","dataPackets",
        "calibrationAnswers","controlTests","statusTranscripts","decodedExamples","notes"})
    if ev.get("profileId") != p["id"]: err(f, "evidence profileId mismatch")
    if ev.get("evidenceVersion") != 1 or not is_int(ev.get("evidenceVersion")):
        err(f, "unknown evidenceVersion")
    privacy_scan(f, ev)
    # Nested shapes the closed top level cannot see: relative times
    # only, short hex only, no essays. An absolute timestamp or a
    # megabyte string under a creative key is still rider data.
    def bounds(x, path="evidence"):
        if isinstance(x, dict):
            for k, v in x.items():
                if k == "tSeconds" and (not is_num(v) or not 0 <= v <= 86400):
                    err(f, f"{path}.tSeconds must be relative seconds")
                if k in ("hex","sent","response","status","rawHex") and v is not None:
                    if not short_hex(v): err(f, f"{path}.{k} must be short hex")
                bounds(v, f"{path}.{k}")
        elif isinstance(x, list):
            if len(x) > 256: err(f, f"{path} over 256 items")
            for i, v in enumerate(x): bounds(v, f"{path}[{i}]")
        elif isinstance(x, str) and len(x) > 1000:
            err(f, f"{path} over 1000 chars")
    bounds(ev)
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
        ch = pk.get("characteristic")
        if ch is not None and (not isinstance(ch, str) or not re.fullmatch(r"[0-9A-Fa-f]{4}", ch)
                or (match.get("dataCharacteristic") and ch.upper() != str(match["dataCharacteristic"]).upper())):
            err(f, f"dataPackets[{i}] characteristic disagrees with the profile")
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
            if k not in FIELDS:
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
    try: st = strict_json(read_capped(path, 262144), "status.json")
    except Exception as e: err("status.json", f"invalid: {e}"); return {"catalogDisabled": True, "revokedProfiles": []}
    closed("status.json", "status", st, {"catalogDisabled","catalogDisabledReason","revokedProfiles"})
    if not isinstance(st.get("catalogDisabled"), bool):
        err("status.json", "catalogDisabled must be a boolean")
    if st.get("catalogDisabledReason") is not None:
        check_text("status.json", "catalogDisabledReason", st["catalogDisabledReason"], 200)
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
        if r.get("reason") is not None: check_text("status.json", "revocation reason", r["reason"], 200)
    return st

def inventory():
    """The tree is the schema too: regular files only, no symlinks, no
    strays hiding in profiles/ or packets/ for the app or a human to
    trip over later."""
    total, folded = 0, {}
    for base, allowed in (("profiles", None), ("packets", {"README.md"})):
        root = ROOT / base
        if root.is_symlink() or not root.is_dir(): err(base, "missing or a symlink"); continue
        for path in sorted(root.rglob("*")):
            total += 1
            if total > 2000: err(base, "tree over 2000 entries"); return
            # Case and unicode folding collisions: two paths a Mac or a
            # Windows checkout would call one file are one file here too.
            rel0 = path.relative_to(ROOT).as_posix()
            fold = unicodedata.normalize("NFKC", rel0).casefold()
            if fold in folded and folded[fold] != rel0:
                err(rel0, f"collides with {folded[fold]} on a folding filesystem")
            folded[fold] = rel0
            if len(path.relative_to(ROOT).parts) > 3: err(rel0, "nested too deep"); continue
            rel = path.relative_to(ROOT).as_posix()
            if path.is_symlink(): err(rel, "symlinks are refused"); continue
            if path.is_dir(): continue
            if base == "profiles" and not re.fullmatch(r"profiles/[a-z0-9-]+\.json", rel):
                err(rel, "only profiles/<id>.json lives here")
            if base == "packets" and rel != "packets/README.md" and not re.fullmatch(
                    r"packets/[a-z0-9-]+/evidence\.json", rel):
                err(rel, "only packets/<id>/evidence.json lives here")
            if path.stat().st_size > 262144: err(rel, "file over 256 KB")

def build_index(entries, status, generation=1):
    revoked = {r["id"] for r in status.get("revokedProfiles", []) if isinstance(r, dict)}
    out = {
        "schemaVersion": 1,
        # Monotonic list generation. The app refuses an older list, a
        # different list wearing the same number, and a kill switch
        # lifted by a list that cannot prove it is newer.
        "catalogGeneration": generation,
        "profileSchemaVersions": sorted({p["schemaVersion"] for p, _, _ in entries}) or sorted(KNOWN_VERSIONS),
        "profiles": [{
            "id": p["id"], "name": p["name"], "machineType": p["machineType"],
            "manufacturer": p["manufacturer"], "model": p["model"],
            "console": p.get("console"), "schemaVersion": p["schemaVersion"],
            # No contributor confidence in the index. Evidence status
            # is computed by this validator from bound evidence.
            "evidenceStatus": evidence,
            # The freely chosen credit, copied from the profile so the
            # app can hide a contributor before downloading anything.
            # Already public in the profile; this adds no new fact.
            "contributor": (p.get("provenance") or {}).get("mappedBy"),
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

def index_generation(built_without_generation):
    """The number for this content. Unchanged content keeps its number;
    changed content takes the next one. Hand numbering is how two lists
    end up wearing the same generation, so the tool does it."""
    current = None
    idx = ROOT / "index.json"
    if idx.is_file() and not idx.is_symlink():
        try: current = strict_json(read_capped(idx, 524288), "index.json")
        except Exception: current = None
    if not isinstance(current, dict): return 1, current
    gen = current.get("catalogGeneration")
    if not is_int(gen) or not 1 <= gen <= 1_000_000:
        return 1, current   # first numbered list
    sans = {k: v for k, v in current.items() if k != "catalogGeneration"}
    return (gen if sans == built_without_generation else gen + 1), current

def check_generation(current, built):
    gen = current.get("catalogGeneration") if isinstance(current, dict) else None
    if not is_int(gen) or not 1 <= gen <= 1_000_000:
        err("index.json", "catalogGeneration must be an integer, 1 to 1000000. Run --write-index")
        return
    sans = {k: v for k, v in current.items() if k != "catalogGeneration"}
    want = {k: v for k, v in built.items() if k != "catalogGeneration"}
    if sans != want:
        err("index.json", "stale or hand-edited, run python3 tools/validate.py --write-index")
    if "--base-index" in sys.argv:
        # Trusted base, supplied by CI. Changed content must carry a
        # higher number, unchanged the same, and no leap that locks
        # out the next honest publish.
        base_path = Path(sys.argv[sys.argv.index("--base-index") + 1])
        try: base = strict_json(read_capped(base_path, 524288), "base index")
        except Exception as e: err("index.json", f"base index unreadable: {e}"); return
        if not isinstance(base, dict): err("index.json", "base index is not an object"); return
        bgen = base.get("catalogGeneration")
        bgen = bgen if is_int(bgen) and 1 <= bgen <= 1_000_000 else 0
        bsans = {k: v for k, v in base.items() if k != "catalogGeneration"}
        if sans == bsans and gen != max(bgen, 1) and bgen:
            err("index.json", "unchanged content changed its catalogGeneration")
        if sans != bsans and gen <= bgen:
            err("index.json", f"changed content must raise catalogGeneration above {bgen}")
        if gen > bgen + 100:
            err("index.json", "catalogGeneration leapt implausibly; a number is not a land grab")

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
        built = build_index(entries, status)
        if "--write-index" in sys.argv and not errors:
            sans = {k: v for k, v in built.items() if k != "catalogGeneration"}
            generation, _ = index_generation(sans)
            built["catalogGeneration"] = generation
            (ROOT/"index.json").write_text(json.dumps(built, indent=2) + "\n")
            print(f"Wrote index.json, generation {generation}, with {len(entries)} profile(s).")
        if "--check-index" in sys.argv and not errors:
            idx = ROOT/"index.json"
            if idx.is_symlink() or not idx.is_file(): err("index.json", "missing, run --write-index")
            else:
                try: current = strict_json(read_capped(idx, 524288), "index.json")
                except Exception as e: current = None; err("index.json", f"invalid: {e}")
                if current is not None: check_generation(current, built)
    except Exception as e:  # a crash is a failed validation, never a pass
        err("validator", f"refused on unexpected shape: {type(e).__name__}: {e}")
    if errors:
        print("Validation failed:\n" + "\n".join("  " + e for e in errors)); return 1
    print("OK: profiles valid, evidence recomputed, index honest."); return 0

if __name__ == "__main__":
    sys.exit(main())
