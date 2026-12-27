#!/usr/bin/env python3
"""File a profile and its evidence, exactly as Steady shared them.

    python3 tools/add_profile.py profile.json evidence.json [--credit NAME]

The evidence is copied byte for byte, so its hash is still the one in the
rider's issue. The profile gains the evidence path and hash, and a credit
only if one was asked for. Everything is then validated, and if anything
is refused, nothing is left behind.
"""
import hashlib, json, shutil, sys, tempfile
from pathlib import Path
sys.argv, args = sys.argv[:1], sys.argv[1:]   # validate.py reads argv too
sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate as v

def main():
    credit = None
    if "--credit" in args:
        i = args.index("--credit")
        if i + 1 >= len(args): print(__doc__); return 2
        credit = args[i + 1]; del args[i:i + 2]
    if len(args) != 2: print(__doc__); return 2
    try:
        profile = v.strict_json(v.read_capped(Path(args[0]), v.MAX_BYTES), "profile")
        evidence = v.read_capped(Path(args[1]), 262144)
    except Exception as e: print(f"Refused: {e}"); return 1
    pid = profile.get("id") if isinstance(profile, dict) else None
    if not isinstance(pid, str) or not 3 <= len(pid) <= 64 or not v.ID_RE.match(pid):
        print("Refused: the profile has no usable id"); return 1
    target, folder = v.ROOT/"profiles"/f"{pid}.json", v.ROOT/"packets"/pid
    if target.exists() or folder.exists():
        print(f"Refused: {pid} is already here. Replacing a profile is a decision, so make it by hand."); return 1
    prov = profile.get("provenance")
    if not isinstance(prov, dict): print("Refused: no provenance"); return 1
    prov["evidence"] = f"packets/{pid}/evidence.json"
    prov["evidenceSha256"] = hashlib.sha256(evidence).hexdigest()
    if credit: prov["mappedBy"] = credit
    # Checked in a scratch tree first. The real one is touched last.
    with tempfile.TemporaryDirectory() as td:
        real, v.ROOT = v.ROOT, Path(td)
        (v.ROOT/"profiles").mkdir(); (v.ROOT/"packets"/pid).mkdir(parents=True)
        path = v.ROOT/"profiles"/f"{pid}.json"
        path.write_text(json.dumps(profile, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        (v.ROOT/"packets"/pid/"evidence.json").write_bytes(evidence)
        try:
            checked = v.validate(path)
            status = v.validate_evidence(checked) if checked else None
        except Exception as e: v.err("validator", f"refused on unexpected shape: {type(e).__name__}: {e}")
        if v.errors:
            print("Refused, nothing added:\n" + "\n".join("  " + e for e in v.errors)); return 1
        folder.mkdir(parents=True)
        shutil.copy(v.ROOT/"packets"/pid/"evidence.json", folder/"evidence.json")
        shutil.copy(path, target)
        v.ROOT = real
    print(f"Added {pid}, evidence status {status}.\nNow run: python3 tools/validate.py --write-index")
    return 0

if __name__ == "__main__": sys.exit(main())
