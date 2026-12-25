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
- App name and version, mapping method: `auto`, `calibrated`, or `manual`.

CI replays the golden packets through the claimed quirks and checks sanity
(heart rate, cadence, watts, speed, resistance, METs in human ranges) and
the claimed values. A profile whose own evidence disagrees with it does not
merge.

Legacy exception, exactly one so far: the Matrix A30 was mapped by hand
before this format existed. Its control transcripts are exact bytes from the
log, but the full raw data packet hex was not preserved, so its evidence
carries a decoded example and says so. Nothing was reconstructed or invented.
New submissions include raw packets.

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
auto, calibrated, or manual. `confidence` is the tier: guessed, community,
verified. Verification is earned by riding, ideally by a second rider.
