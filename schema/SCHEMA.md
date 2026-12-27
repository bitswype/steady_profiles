# Profile schema and versioning

## Versions

- Every profile carries an integer `schemaVersion`. The index carries its
  own `schemaVersion` and the `profileSchemaVersions` it contains.
- Schema files live per major version: `schema/v1/profile.schema.json`.
  A new major version adds a folder, it never edits an old one in place.
  Current is 2, in `schema/v2/`. `schema/v1/` stays as a record.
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
- Version 1 is the exception, and it is retired outright. It read the
  standard data layout wrong, so its quirks correct mistakes the machine
  never made. The same words mean other bytes in version 2, which makes a
  mechanical migration a guess. The app and the validator both refuse it,
  and a machine learned under it is learned again. One profile existed,
  and its own recorded packets proved the move.

## What the validator does

`tools/validate.py` knows a list of major versions (today: 2). Unknown major
is a clean error naming the version, not a pile of field complaints. Within a
known version it enforces the closed vocabulary, ranges, text limits, opcode
allowlist, and privacy rules.

## Migration expectations

Contributors never migrate other people's profiles. Maintainers run the
migration script, CI revalidates everything, and golden packets must still
decode to the same values. If a migration cannot prove that, it does not ship.

## The standard layout (v2)

Quirks describe how a machine departs from the published FTMS Cross
Trainer Data layout (0x2ACE), so the layout has to be right first:

- Three flag bytes, 24 bits, little endian. Every field follows in bit order.
- Bit 0 is More Data: speed (uint16, 0.01 km/h) is there when it is clear.
- 1 average speed (uint16, 0.01), 2 distance (uint24, 1 m).
- 3 steps per minute and average steps per minute together (uint16 each, 1).
- 4 stride count (uint16, 0.1), 5 elevation gain up and down (uint16 each, 1 m).
- 6 incline and ramp angle (sint16 each, 0.1), 7 resistance (sint16, 0.1, or
  one byte of whole levels with `fieldWidth`).
- 8 watts (sint16, 1), 9 average watts (sint16, 1).
- 10 energy total, per hour, per minute (uint16, uint16, uint8).
- 11 heart rate (uint8, zero is no signal), 12 METs (uint8, 0.1).
- 13 elapsed seconds, 14 remaining seconds (uint16 each).
- 15 direction of movement. It has no bytes of its own.

## Quirk vocabulary (v2)

Closed list. New types arrive with app updates and a golden packet test.

- `extraByteAfterFlags` (value): one byte after the FTMS flags, always
  there and always this value. A packet where it differs is another
  layout and is refused whole, never decoded one byte shifted. It sits
  after all three flag bytes, at byte 3. The zero that version 1 called
  Matrix's extra byte was the third flag byte.
- `fieldWidth` (field, width): `resistance`, 1, and nothing else. The
  console sends one byte of whole levels instead of two bytes of tenths.
- `fieldScale` (field, scale): field is sent at a nonstandard scale.
- `fieldOffset` (field, offset): constant offset applied after scaling.
- `endianness` (scope, order): per packet or per field byte order.
- `unflaggedTrailingField` (field): field present without its flag bit.
- `fieldNeverReports` (field): field stays zero; treat as absent.
- `zeroMeansAbsent` (field): zero means no signal, not a reading.
- `fieldAtOffset` (field, offset, width, encoding, scale, packetFlags,
  packetLength, additiveOffset optional): nonstandard layout found by
  calibration. Offset is the byte position, 3 to 64, after the flags; packetFlags and
  packetLength bind it to the exact layout it was calibrated against,
  because on any other flags word or length those bytes are some other
  field. The decoder refuses the field there, never reads a neighbour.
  packetFlags is the low 16 bits, and bit 15 is ignored when matching,
  because a rider pedaling backwards moves no bytes.
  additiveOffset is a constant added after scaling, for habits like zero
  based resistance levels. Width 1 to 4 and the encoding must agree with
  it, signed encodings included at width 3 (sint24le, sint24be). Heart
  rate at a claimed offset is refused: a file does not invent a pulse.

The quirk matrix is closed per type: required parameters present, no
parameters the type does not use, no duplicate or contradictory quirks
where file order would decide. `tools/validate.py` mirrors the app
matrix on purpose, so a merged profile is one the app accepts.

## Fields (v2)

heartRateBpm, stepsPerMin, avgStepsPerMin, strideCount, watts, avgWatts,
cadenceRpm, speedKmh, avgSpeedKmh, distanceM, resistance, inclinePct,
rampAngleDeg, mets, energyKcal,
elapsedS, remainingS, elevationGainM.

## Status announcements

Optional top level `status`: what Fitness Machine Status (0x2ADA) is
known to announce on this model. Closed shape, standard opcodes only:
`incline` is 0x06, `resistance` is 0x07, encoding from the control
vocabulary, `scale` with control semantics (raw divided by scale is the
value), `verified` required before an app believes it. Speed and power
status are not modeled. Absent means the profile claims nothing. Some
machines confess here what the data packet keeps secret: the Matrix A30
never reports incline in data, yet announces every change on status.
CI replays evidence status transcripts through the claim.

## The index (additive, index schema 1)

`index.json` is generated by `tools/validate.py --write-index`, never
hand-edited. It carries `catalogGeneration`, an integer that rises when
the content changes and stays when it does not; the tool numbers it, so
two lists never wear the same generation by hand. CI compares a pull
request against the trusted base list: changed content must raise the
number, unchanged content must keep it, and an implausible leap is
refused. The app refuses an older list, a different list wearing a
number it has seen, and a kill switch lifted by a list that cannot prove
it is newer. Each entry also carries `contributor`, the freely chosen
credit copied from the profile, so a rider can hide a contributor before
downloading anything, and the computed evidence status and SHA-256.

## Changelog

- v1, 2026-12-25: initial schema, Matrix A30 XER-02 as worked example.
- v1, 2026-12-25: additive optional `status` announcements (2ADA incline
  and resistance). Old profiles remain valid; old apps ignore the field.
- v1, 2026-12-25: additive optional `additiveOffset` on `fieldAtOffset`,
  signed width 3 decodes, `avgSpeedKmh` and `rampAngleDeg` named in the
  field list the app already knew. Old profiles remain valid; an old app
  ignoring additiveOffset would read zero based levels one low, so
  profiles carrying it want a current Steady.
- v1, 2026-12-25: `packetFlags` and `packetLength` required on
  `fieldAtOffset` in schema, validator, and docs, matching what the app
  already required, so a calibrated offset profile round-trips. The
  validator decode mirrors the app (unconditional extra byte, truncated
  refused whole, offsets only on their layout, suppressions). Text,
  range, and quirk limits aligned with the app downloaded bounds.
  Index gained `catalogGeneration` and per entry `contributor`.
- v2, 2026-12-27: the published Cross Trainer Data layout, written out
  above. Version 1 is retired. New quirk `fieldWidth`; `flagsUnreliable`
  removed, since nothing ever honored it. Method `guided` has its own
  evidence shape, the file the app exports. The Matrix A30 moved over and
  lost five quirks that were ours, not Matrix's; all 35 of its recorded
  packets decode to the same values as before.
