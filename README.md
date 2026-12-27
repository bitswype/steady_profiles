# Steady machine profiles

Community machine profiles for Steady, a heart rate controller for FTMS
ellipticals. A profile describes how one model of machine speaks Bluetooth:
its quirks, field scales, ranges, and control encodings. Profile number one
is a Matrix A30 with an XER-02 console, mapped on December 25, 2026.

## The rules that keep this safe

- **Profiles are data, never code.** A profile can only say things from a
  closed vocabulary: known quirk types, known fields, standard FTMS opcodes
  from an allowlist, values in sane ranges. The app interprets. Nothing in a
  profile executes.
- **A model, never a unit.** No serial numbers, no peripheral UUIDs, no rider
  data. CI rejects serial-shaped strings, and the app strips them at creation.
- **Nobody pushes to main.** Pull requests only, validation CI first, a human
  merges. The app never writes to this repo and holds no token. Sharing opens
  a submission under your own GitHub account, which you can read in full first.
- **Trust tiers, stated plainly.** `verified` (confirmed live, ideally by two
  riders), `community` (merged, one rider), `guessed` (auto-detected, not yet
  confirmed). Downloaded profiles are display only in the app's
  current version: no resistance, no incline, however good the evidence.
  The index carries a computed evidence status and a SHA-256 per profile;
  contributor confidence words are not in it. It also carries a monotonic
  `catalogGeneration`, raised by the generator whenever content changes,
  so a replayed or renumbered list cannot resurrect anything on a device,
  and the freely chosen contributor credit, so hiding works before a
  download.

A wrong or malicious profile that somehow merged can make numbers weird.
It cannot move a machine from a download, raise the app's limits, or
survive a revocation in status.json, which only maintainers can edit.
CI runs the validator from main against PR data, never PR code.

## Layout

```
index.json                 generated index: hashes, computed evidence, revocations
status.json                maintainer only kill switch and revocations
profiles/*.json            one profile per file, filename is the id
schema/v2/profile.schema.json
schema/SCHEMA.md           versioning rules, data layout, quirk vocabulary
tools/validate.py          stdlib-only validator, same checks as CI
tools/add_profile.py       files the two files Steady shares (maintainers)
packets/<id>/evidence.json evidence bundle, hash-bound to the profile (see EVIDENCE.md)
```

## Evidence

Every profile carries logs behind its JSON: golden packets, feature and range
reads, calibration answers, control transcripts, hash-bound in provenance.
CI replays the packets. See EVIDENCE.md, including the privacy scrub list.

## Contributing

See CONTRIBUTING.md. Short version: run Learn My Machine in the app, share
the profile, or open a pull request adding one file under `profiles/`.
Run `python3 tools/validate.py` before you send it.

## License

Profiles and documentation are CC0 (see LICENSE). Knowledge about machines
belongs to everyone, including other apps. The validator and tooling are MIT
(see LICENSE-CODE). The Steady app itself is not in this repo.
