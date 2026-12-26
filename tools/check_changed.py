#!/usr/bin/env python3
"""Community PR changed-files gate, run from the trusted base tree.

Renames are off (a rename is a delete plus an add wearing a trench
coat), paths are NUL separated (newlines in filenames are a classic),
modes are checked (no symlinks, submodules, or executables), deletions
are maintainer work, and one profile id per PR. status.json, tools/,
schema/, and workflows are never community-editable.
"""
import re, subprocess, sys, unicodedata

repo, base = sys.argv[1], sys.argv[2]
raw = subprocess.run(["git", "-C", repo, "diff", "--no-renames", "-z", "--raw",
                      f"{base}...HEAD"], capture_output=True)
if raw.returncode != 0:
    print("Cannot diff against the base; refusing rather than guessing.")
    print(raw.stderr.decode(errors="replace")); sys.exit(1)
parts = raw.stdout.split(b"\0")
changes, i = [], 0
while i < len(parts):
    if not parts[i]:
        i += 1; continue
    try:
        meta = parts[i].decode(); path = parts[i + 1].decode()
    except Exception:
        print("Refused: a changed path is not plain UTF-8."); sys.exit(1)
    i += 2
    fields = meta.split()
    old_mode, new_mode, status = fields[0][1:], fields[1], fields[4]
    changes.append((old_mode, new_mode, status, path))
bad, ids = [], set()
for old, new, status, path in changes:
    print(status, new, path)
    if status.startswith("D"):
        bad.append(f"{path}: deletions are maintainer work"); continue
    if new != "100644":
        bad.append(f"{path}: mode {new} refused (regular non-executable files only)"); continue
    m = re.fullmatch(r"profiles/([a-z0-9-]+)\.json", path) or \
        re.fullmatch(r"packets/([a-z0-9-]+)/evidence\.json", path)
    if m:
        ids.add(m.group(1))
    elif path != "index.json":
        bad.append(f"{path}: community PRs may only change one profile, its evidence, and index.json")
folded = {}
for _, _, _, path in changes:
    fold = unicodedata.normalize("NFKC", path).casefold()
    if fold in folded and folded[fold] != path:
        bad.append(f"{path}: collides with {folded[fold]} on a folding filesystem")
    folded[fold] = path
    if any(unicodedata.category(c) in ("Cc","Cf","Cs","Co") for c in path):
        bad.append(f"{path!r}: control or format characters in a path")
if len(changes) > 8:
    bad.append("a community pull request is one profile, its evidence, and the index")
if len(ids) > 1:
    bad.append(f"one profile per pull request, this one touches {sorted(ids)}")
if not changes:
    bad.append("no changes")
if bad:
    print("Refused:\n" + "\n".join("  " + b for b in bad)); sys.exit(1)
print("Changed files are within the community allowlist.")
