#!/usr/bin/env python3
"""Adversarial tests: mutate a copy of the real A30 tree and require
refusal. The real tree must pass first, or refusals mean nothing."""
import hashlib, json, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def run(tree):
    return subprocess.run([sys.executable, str(ROOT/"tools/validate.py"),
                           "--root", str(tree)], capture_output=True, text=True)

def main():
    failures = []
    def case(name, mutate, expect_pass=False):
        with tempfile.TemporaryDirectory() as td:
            tree = Path(td)
            for d in ("profiles", "packets"):
                shutil.copytree(ROOT/d, tree/d)
            shutil.copy(ROOT/"status.json", tree/"status.json")
            mutate(tree)
            r = run(tree)
            ok = (r.returncode == 0) == expect_pass
            print(("PASS" if ok else "FAIL"), name)
            if not ok:
                failures.append(name); print(r.stdout, r.stderr)

    def prof(tree):
        p = tree/"profiles/matrix-a30-xer02.json"
        return p, json.loads(p.read_text())
    def save(p, x): p.write_text(json.dumps(x, indent=2))
    def evidence(tree, fn):
        e = tree/"packets/matrix-a30-xer02/evidence.json"
        x = json.loads(e.read_text()); fn(x)
        e.write_text(json.dumps(x, indent=2))
        p, y = prof(tree)
        y["provenance"]["evidenceSha256"] = hashlib.sha256(e.read_bytes()).hexdigest()
        save(p, y)

    case("real A30 passes", lambda t: None, expect_pass=True)
    case("duplicate keys", lambda t: (t/"profiles/matrix-a30-xer02.json").write_text(
        (t/"profiles/matrix-a30-xer02.json").read_text().replace('"id":', '"id": "evil-e1", "id":', 1)))
    case("NaN scale", lambda t: (t/"profiles/matrix-a30-xer02.json").write_text(
        (t/"profiles/matrix-a30-xer02.json").read_text().replace('"scale": 10', '"scale": NaN', 1)))
    def unknown(t):
        p, x = prof(t); x["surprise"] = True; save(p, x)
    case("closed shape", unknown)
    def vendor(t):
        p, x = prof(t); x["control"]["controlPoint"] = "FFF1"; save(p, x)
    case("vendor control point", vendor)
    def speed(t):
        p, x = prof(t); x["control"]["speed"] = {"opcode": "0x02", "encoding": "uint16le", "verified": True}; save(p, x)
    case("speed control claim", speed)
    def bigscale(t):
        p, x = prof(t); x["control"]["resistance"]["scale"] = 100; save(p, x)
    case("control scale 100", bigscale)
    def generic(t):
        p, x = prof(t); x["match"] = {"advertisedNamePrefixes": ["CT"]}; save(p, x)
    case("generic match hijack", generic)
    def serial(t):
        p, x = prof(t); x["provenance"]["notes"] = "unit CTM123456789"; save(p, x)
    case("serial in notes", serial)
    def forged_key(t):
        p, x = prof(t); x["match"]["peripheralUUID"] = "x"; save(p, x)
    case("forbidden key", forged_key)
    case("copied packets", lambda t: evidence(t, lambda x: x.update(
        dataPackets=[x["dataPackets"][10]] * 20)))
    case("still machine only", lambda t: evidence(t, lambda x: x.update(
        dataPackets=x["dataPackets"][:8] + [dict(x["dataPackets"][0], tSeconds=90 + i) for i in range(4)])))
    def wrong_bytes(t):
        def fn(x):
            for c in x["controlTests"]:
                if c.get("action") == "resistance": c["sent"] = "04 C8 00"
        evidence(t, fn)
    case("control bytes not the spec", wrong_bytes)
    def no_tests(t):
        evidence(t, lambda x: x.update(controlTests=[]))
    case("verified with no control test", no_tests)
    def sibling(t):
        evidence(t, lambda x: x["machineReported"].update(modelNumber="OTHER"))
    case("evidence machine disagrees", sibling)
    case("stray file in profiles", lambda t: (t/"profiles/notes.txt").write_text("hi"))
    case("symlink profile", lambda t: (t/"profiles/evil-e1.json").symlink_to(
        t/"profiles/matrix-a30-xer02.json"))
    def huge(t):
        p, x = prof(t); x["provenance"]["notes"] = "x" * 5000; save(p, x)
    case("oversized text", huge)
    def hr_offset(t):
        p, x = prof(t)
        x["data"]["quirks"].append({"type": "fieldAtOffset", "field": "heartRateBpm",
                                    "offset": 4, "width": 1, "encoding": "uint8"})
        save(p, x)
    case("invented pulse offset", hr_offset)
    def crash(t):
        p, x = prof(t)
        x["data"]["quirks"].append({"type": "fieldAtOffset", "field": "watts", "offset": 4,
                                    "width": 2, "encoding": "uint16le", "additiveOffset": 1e300})
        save(p, x)
    case("1e300 additive", crash)
    print(f"{'ALL PASS' if not failures else 'FAILURES: ' + str(failures)}")
    return 1 if failures else 0

if __name__ == "__main__":
    sys.exit(main())
