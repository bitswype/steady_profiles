# Contributing a machine profile

Thank you. Every profile makes Steady work for the next rider.

## The easy way

Run Learn My Machine in Steady and tap Share. She builds the profile, shows
it to you in full, and opens a prefilled submission. You read it before
anything is sent. A GitHub issue is public the moment you post it, under
your account, before validation or review. Credit off in the app is not
anonymity on GitHub.

## By hand

1. Copy `profiles/matrix-a30-xer02.json` as a starting point.
2. One profile per file, one profile per pull request. Filename is the id:
   lowercase kebab-case, for example `acme-e500.json`.
3. Validate: `python3 tools/validate.py` and regenerate the index with
   `python3 tools/validate.py --write-index`. The generator raises
   `catalogGeneration` for you when the content changed; never number a
   list by hand, and never edit `index.json` directly.
4. Open a pull request from your fork.

Evidence is required: `packets/<id>/evidence.json`, hash in provenance,
raw packets CI can replay. See EVIDENCE.md.

## Hard rules (CI enforces these)

- Model, never unit. No serial numbers, no UUIDs, no rider names unless a
  freely chosen credit, no weight or age. Packet heart rate from a test is disclosed in EVIDENCE.md.
- No URLs, no scripts, no expressions. Closed vocabulary only.
- Standard FTMS opcodes only, from the allowlist in the validator.
- Short plain text fields. Notes explain a quirk, they are not a blog.
- `verified: true` on a control means a human felt the machine do it.
  Feature bits claiming it is not verification.

## Schema versions

Every profile carries `schemaVersion`. Current is 1. Do not invent fields:
unknown required ideas are a schema discussion first (open an issue), then a
new minor or major version per schema/SCHEMA.md. Additive optional fields may
land in a minor revision; breaking changes get a new `schema/v2/` and old
profiles keep working.

## Cadence

A human merges, and this is a spare-time project with a two-hours-a-week
ceiling. Pull requests may sit a while. Your profile works locally in the app
whether or not it is merged, subject to the app's own safety bounds, so
you are never blocked on our review.
