# Evidence bundles and provenance

A profile is a claim. Evidence is why anyone should believe it. Every new
profile ships with an evidence bundle at `packets/<id>/evidence.json`, and
the profile's provenance carries its SHA-256, so the two are bound. Change
one and CI makes you regenerate both.

## What goes in

- Machine-reported facts: manufacturer, model number, hardware and software
  revision, feature bits, range characteristic reads.
- Sanitized golden packets: raw data packet hex with relative timestamps
  (`tSeconds` from capture start, never wall clock), and the values they
  should decode to under the claimed profile.
- Calibration answers: what the console said, what the rider tapped.
- Control test results: exact bytes sent, indications and status packets
  received, and what the rider felt. Legs are the final oracle.
- App name and version, mapping method: `auto`, `calibrated`, `manual`,
  or `guided` for the wizard, whose file is described below.

CI replays the golden packets (at least 8 distinct, at least 3 moving),
checks sanity and claimed values, recomputes every control transcript's
bytes from the profile's own spec, and checks the evidence machine
against the profile match. Evidence status in the index is computed from
that, never from a contributor's confidence word. Decoded examples may
accompany packets and never replace them.

## What the wizard exports

Method `guided` is Learn My Machine. Its evidence file is accepted exactly
as the app writes it: for each step, one steady packet and what the rider
read off the console, plus the status announcements it heard. CI does not
take the app's word for the result. It decodes every packet again under the
profile and holds it against the rider's readings.

- At least 6 distinct packets, 3 of them moving, and more than one level.
- At least three in four readings of each field must match. People misread
  a console now and then. A field called verified needs one that matches.
- Incline claimed from status needs every incline the rider read to have
  been announced.
- The quirks, the machine, and the control claim must be the ones in the
  calibration. Simulated or low confidence calibrations are refused.
- The file holds no control bytes, so CI cannot recompute a control test.
  A guided profile with control is `partiallyTested`, never `tested`.

Honest limit: this is tested with files the app wrote for its pretend
machines (`tools/fixtures/`). No real machine has come through it yet.

## The limits of the scan

Honest limit: the privacy scan is shape matching over keys and values.
It catches serials, UUIDs, emails, paths, and forbidden fields. It cannot
prove free text is clean, which is why text is short, packet heart rate is
disclosed, and a human merges.

The Matrix A30 began as a legacy hand mapping and was upgraded 2026-12-25 with a real Steady capture: 35 raw packets and full status transcripts. No exceptions remain. New submissions include raw packets.

## Privacy scrub list

Never in a profile or evidence bundle:

- Serial numbers, peripheral UUIDs, MAC addresses, advertised names beyond
  a short prefix
- Rider name (a freely chosen credit handle is fine), location, age, weight,
  height, gender, or any health data
- Wall-clock timestamps, time zones, IP addresses, file paths from your
  computer
- URLs, tokens, or anything executable

Heart rate values inside workout packets are machine data in context and are
fine; they describe a test, not a person, and carry no identity or date.
The app strips the scrub list at creation, shows you the bundle in full
before sharing, and CI rejects what slips through.

## Provenance

`mappedBy` is an optional handle. `date` is the mapping date. `method` is
auto, calibrated, guided, or manual. `confidence` in the file is a claim. The index status is computed, and
verified claims with no recomputed control test are refused.
