# Profile schema and versioning

## Versions

- Every profile carries an integer `schemaVersion`. The index carries its
  own `schemaVersion` and the `profileSchemaVersions` it contains.
- Schema files live per major version: `schema/v1/profile.schema.json`.
  A new major version adds `schema/v2/`, it never edits v1 in place.
- **Minor, additive changes** (a new optional field, a new quirk type, a new
  enum value the old app can safely skip) may be added within a major version
  and are recorded here with a date. Old profiles remain valid.
- **Breaking changes** (renaming, removing, changing meaning, tightening a
  range so valid profiles fail) require a new major version.

## What the app does with versions

- Known major version: validate, ignore unknown optional fields, use it.
- Unknown quirk type within a known version: the profile is unusable on that
  app version, said plainly ("needs a newer Steady"), never a crash and never
  a silent partial decode. A decoder that skips a quirk it does not understand
  would lie about numbers.
- Newer major version than the app knows: refuse the profile cleanly and say
  an app update is needed. No best-effort guessing.
- Older major versions: supported until a deliberate, announced sunset, with
  a migration tool in `tools/` if that day ever comes. Profiles in this repo
  are migrated by script and revalidated, never hand-edited en masse.

## What the validator does

`tools/validate.py` knows a list of major versions (today: 1). Unknown major
is a clean error naming the version, not a pile of field complaints. Within a
known version it enforces the closed vocabulary, ranges, text limits, opcode
allowlist, and privacy rules.

## Migration expectations

Contributors never migrate other people's profiles. Maintainers run the
migration script, CI revalidates everything, and golden packets must still
decode to the same values. If a migration cannot prove that, it does not ship.

## Quirk vocabulary (v1)

Closed list. New types arrive with app updates and a golden packet test.

- `extraByteAfterFlags` (value): skip one byte after the FTMS flags if it
  equals value. Matrix inserts a zero byte here.
- `fieldScale` (field, scale): field is sent at a nonstandard scale.
- `fieldOffset` (field, offset): constant offset applied after scaling.
- `endianness` (scope, order): per packet or per field byte order.
- `unflaggedTrailingField` (field): field present without its flag bit.
- `fieldNeverReports` (field): field stays zero; treat as absent.
- `zeroMeansAbsent` (field): zero means no signal, not a reading.
- `fieldAtOffset` (field, offset, width, encoding, scale, additiveOffset):
  nonstandard layout found by calibration. Offset is the byte position;
  additiveOffset (additive, optional) is a constant added after scaling,
  for habits like zero based resistance levels. Width 1 to 4, signed
  encodings included at width 3 (sint24le, sint24be).
- `flagsUnreliable`: fixed layout, ignore flags.

## Fields (v1)

heartRateBpm, stepsPerMin, avgStepsPerMin, strideCount, watts, avgWatts,
cadenceRpm, speedKmh, avgSpeedKmh, distanceM, resistance, inclinePct,
rampAngleDeg, mets, energyKcal,
elapsedS, remainingS, elevationGainM.

## Status announcements (additive, v1)

Optional top level `status`: what Fitness Machine Status (0x2ADA) is
known to announce on this model. Closed shape, standard opcodes only:
`incline` is 0x06, `resistance` is 0x07, encoding from the control
vocabulary, `scale` with control semantics (raw divided by scale is the
value), `verified` required before an app believes it. Speed and power
status are not modeled. Absent means the profile claims nothing. Some
machines confess here what the data packet keeps secret: the Matrix A30
never reports incline in data, yet announces every change on status.
CI replays evidence status transcripts through the claim.

## Changelog

- v1, 2026-12-25: initial schema, Matrix A30 XER-02 as worked example.
- v1, 2026-12-25: additive optional `status` announcements (2ADA incline
  and resistance). Old profiles remain valid; old apps ignore the field.
- v1, 2026-12-25: additive optional `additiveOffset` on `fieldAtOffset`,
  signed width 3 decodes, `avgSpeedKmh` and `rampAngleDeg` named in the
  field list the app already knew. Old profiles remain valid; an old app
  ignoring additiveOffset would read zero based levels one low, so
  profiles carrying it want a current Steady.
