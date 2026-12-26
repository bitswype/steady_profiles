#!/usr/bin/env python3
"""Adversarial tests: mutate a copy of the real A30 tree and require
refusal. The real tree must pass first, or refusals mean nothing."""
import hashlib, json, os, shutil, subprocess, sys, tempfile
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

    # Round 3: schema coordination, generation, and the tree itself.
    def offset_quirk(t, **kw):
        p, x = prof(t)
        q = {"type": "fieldAtOffset", "field": "resistance", "offset": 20,
             "width": 2, "encoding": "sint16le", "scale": 0.1,
             "packetFlags": 0x7FBE, "packetLength": 37}
        q.update(kw); x["data"]["quirks"].append(q); save(p, x)
    case("calibrated offset round-trips", lambda t: offset_quirk(t), expect_pass=True)
    def unbound(t):
        p, x = prof(t)
        x["data"]["quirks"].append({"type": "fieldAtOffset", "field": "watts",
            "offset": 4, "width": 2, "encoding": "uint16le", "scale": 1}); save(p, x)
    case("offset without flags and length", unbound)
    case("offset past its own length", lambda t: offset_quirk(t, offset=36))
    case("width and encoding disagree", lambda t: offset_quirk(t, encoding="uint8"))
    case("flags word is not 16 bit", lambda t: offset_quirk(t, packetFlags=70000))
    case("bool is not an offset", lambda t: offset_quirk(t, offset=True))
    case("float packet length", lambda t: offset_quirk(t, packetLength=37.0))
    def dup_quirk(t):
        p, x = prof(t); x["data"]["quirks"].append(dict(x["data"]["quirks"][1])); save(p, x)
    case("duplicate quirk, file order decides", dup_quirk)
    def stray(t):
        p, x = prof(t); x["data"]["quirks"][0]["scale"] = 2; save(p, x)
    case("parameter the type does not use", stray)
    def flags_unreliable(t):
        p, x = prof(t); x["data"]["quirks"].append({"type": "flagsUnreliable"}); save(p, x)
    case("flagsUnreliable claimed", flags_unreliable)
    def bidi(t):
        p, x = prof(t); x["name"] = "Matrix \u202e03A"; save(p, x)
    case("bidi override in a name", bidi)
    def surrogate(t):
        p = t/"profiles/matrix-a30-xer02.json"
        p.write_text(p.read_text().replace('"A30"', '"A\\ud80030"', 1))
    case("lone surrogate escape", surrogate)
    def epoch(t):
        evidence(t, lambda x: x.update(notes="x", calibrationAnswers=[{"t": 1766700000}]))
    case("epoch timestamp under an innocent key", epoch)
    def abs_time(t):
        evidence(t, lambda x: x["statusTranscripts"][0].update(tSeconds=999999))
    case("absolute time in a transcript", abs_time)
    def wrong_char(t):
        evidence(t, lambda x: x["dataPackets"][0].update(characteristic="2A37"))
    case("packets from another characteristic", wrong_char)
    def truncated(t):
        def fn(x):
            for pk in x["dataPackets"]: pk["hex"] = " ".join(pk["hex"].split()[:10])
        evidence(t, fn)
    case("truncated packets refused whole", truncated)
    def extra_byte(t):
        def fn(x):
            for pk in x["dataPackets"]:
                b = pk["hex"].split(); b[2] = "07"; pk["hex"] = " ".join(b)
        evidence(t, fn)
    case("extra byte mismatch is another layout", extra_byte)
    def case_collision(t):
        (t/"profiles/Matrix-A30-XER02.json").write_text("{}")
    case("case folding collision", case_collision)
    def unicode_name(t):
        (t/"profiles/caf\u00e9-e1.json").write_text("{}")
    case("unicode filename", unicode_name)
    def symlink_dir(t):
        (t/"packets/evil-e1").symlink_to(t/"packets/matrix-a30-xer02", target_is_directory=True)
    case("symlinked evidence directory", symlink_dir)
    def huge_profile(t):
        p = t/"profiles/matrix-a30-xer02.json"
        with open(p, "ab") as fh: fh.truncate(5_000_000)
    case("five megabyte profile", huge_profile)
    def deep(t):
        (t/"profiles/matrix-a30-xer02.json").write_text("{" * 5000)
    case("absurd nesting", deep)
    def long_maker(t):
        p, x = prof(t); x["manufacturer"] = "M" * 44; save(p, x)
    case("maker the app would refuse", long_maker)
    def negative_incline(t):
        p, x = prof(t); x["ranges"]["incline"]["min"] = -10; save(p, x)
    case("incline the app would refuse", negative_incline)
    def bad_date(t):
        p, x = prof(t); x["provenance"]["date"] = "2026-99-99"; save(p, x)
    case("date that never happened", bad_date)
    def model_dict(t):
        p, x = prof(t); x["match"]["modelNumber"] = {"a": 1}; save(p, x)
    case("model number as an object", model_dict)

    # Generation: the tool numbers, CI compares against the trusted base.
    def generation_cases():
        with tempfile.TemporaryDirectory() as td:
            tree = Path(td)
            for d in ("profiles", "packets"): shutil.copytree(ROOT/d, tree/d)
            shutil.copy(ROOT/"status.json", tree/"status.json")
            shutil.copy(ROOT/"index.json", tree/"index.json")
            base = tree/"base.json"; shutil.copy(ROOT/"index.json", base)
            def run_idx(*args):
                return subprocess.run([sys.executable, str(ROOT/"tools/validate.py"),
                    "--root", str(tree), *args], capture_output=True, text=True)
            def verdict(name, ok, r=None):
                print(("PASS" if ok else "FAIL"), name)
                if not ok:
                    failures.append(name); print(r.stdout if r else "", r.stderr if r else "")
            before = json.loads((tree/"index.json").read_text())["catalogGeneration"]
            r = run_idx("--write-index")
            gen = json.loads((tree/"index.json").read_text())["catalogGeneration"]
            verdict("unchanged content keeps its generation", r.returncode == 0 and gen == before, r)
            st = json.loads((tree/"status.json").read_text())
            st["revokedProfiles"] = [{"id": "old-e3", "reason": "Withdrawn."}]
            (tree/"status.json").write_text(json.dumps(st))
            r = run_idx("--write-index")
            idx = json.loads((tree/"index.json").read_text())
            verdict("changed content raises generation",
                    r.returncode == 0 and idx["catalogGeneration"] == before + 1
                    and idx["profiles"][0]["contributor"], r)
            verdict("raised generation passes base check",
                    run_idx("--check-index", "--base-index", str(base)).returncode == 0)
            idx["catalogGeneration"] = before
            (tree/"index.json").write_text(json.dumps(idx))
            verdict("changed content, same number, refused",
                    run_idx("--check-index", "--base-index", str(base)).returncode != 0)
            idx["catalogGeneration"] = 999999
            (tree/"index.json").write_text(json.dumps(idx))
            verdict("generation land grab refused",
                    run_idx("--check-index", "--base-index", str(base)).returncode != 0)
            idx["catalogGeneration"] = str(before + 1)
            (tree/"index.json").write_text(json.dumps(idx))
            verdict("generation as text refused", run_idx("--check-index").returncode != 0)
            idx["catalogGeneration"] = True
            (tree/"index.json").write_text(json.dumps(idx))
            verdict("generation as bool refused", run_idx("--check-index").returncode != 0)
    generation_cases()
    print(f"{'ALL PASS' if not failures else 'FAILURES: ' + str(failures)}")
    return 1 if failures else 0

if __name__ == "__main__":
    sys.exit(main())
