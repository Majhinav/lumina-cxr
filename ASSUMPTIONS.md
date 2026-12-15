# Assumptions

- **Upload limit is 10 MiB by default.** The requested limit was unspecified.
  This is configurable with `MAX_UPLOAD_BYTES`; confirm the limit against the
  intended deployment and upload needs.
- **Extreme aspect ratio means below 1:3 or above 3:1.** This is a conservative
  input warning heuristic, not a clinically validated out-of-distribution
  detector. Revisit it with representative data.
- **Model version is the SHA-256 digest of the HDF5 file.** The model artifact
  contains no verified semantic release identifier in the inspected code.
- **The class ordering in `app.py` is treated as the intended model order.**
  Training metadata was not available to independently verify it.
- **No representative X-ray fixture or expected original-script output was
  provided.** The parity test uses a generated, non-clinical image and does
  not satisfy real-sample regression or clinical validation.
- **Registration requires at least 12 characters and caps passwords at 72
  UTF-8 bytes.** This is an initial policy compatible with bcrypt's input
  limit; confirm it before production use.
- **Sessions expire after eight hours and require HTTPS.** This matches the
  Codespaces forwarded HTTPS deployment target; local HTTP auth is intentionally
  not enabled.
- **Filesystem and MongoDB deletions are not atomic.** The API reports failed
  cleanup operations; a production deployment should add reconciliation for
  partial failures.
- **The static educational content is not clinically approved.** Entries are
  marked `NEEDS CLINICAL REVIEW` and cite source material, but require review
  by a qualified clinician before public or clinical use.
- **The doctor directory is project-supplied and unverified.** Its entries and
  generic Practo URLs are displayed with that limitation; OpenStreetMap
  listings are not treated as proof that a facility offers pneumonia care.
- **The 0.5 pneumonia routing threshold is operational only.** Model scores
  are not known to be calibrated, so this threshold must not be interpreted
  as a diagnosis or clinically validated triage rule.
- **Location is browser-session-only.** Geolocation is requested only after
  an explicit click. Coordinates are sent to this app and forwarded to
  Overpass for the requested search; manually entered city/PIN searches are
  sent to Nominatim. The app does not store them in MongoDB. Public OSM
  services may retain their own request logs; the app caches lookup responses
  in memory and rate-limits Nominatim requests.
- **Verification requests are tracking records, not clinical verification.**
  Users can log pending requests and submit external notes. The app does not
  supply clinician review or let users set a verified status themselves.
