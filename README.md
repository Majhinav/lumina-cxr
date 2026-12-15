# Lumina CXR

Responsive, light-mode clinical workspace for AI-assisted chest X-ray
screening. Model scores are uncalibrated indicators, not a diagnosis or
confirmed probabilities. The image and account data remain in the local
MongoDB Community container and private local filesystem; OpenStreetMap's
public services are used only by the optional specialist-search page.

## Run in GitHub Codespaces

From the repository root, make sure `.env` exists. If you already have one,
keep its existing passwords and session secret. Copy the example and replace
all secret placeholders with random values:

```sh
cp .env.example .env
```

Start the local MongoDB Community container:

```sh
docker compose up -d --wait
```

Then start the web app:

```sh
set -a; [ ! -f .env ] || . ./.env; set +a; .venv/bin/python app.py
```

The app binds to `0.0.0.0:8080` by default. In VS Code, forward port **8080**
and open its forwarded HTTPS URL. Keep the terminal running; press **Ctrl+C**
and rerun the command to reload code. Do not browse to MongoDB's port 27017.

If dependencies are not installed in a new environment:

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

## Workspace features

- **Overview:** scan totals, latest result, pending review requests, and quick
  actions.
- **New X-ray analysis:** PNG/JPEG upload or browser camera capture, preview,
  city selection, existing model inference, clinical guidance, and visual
  score bars.
- **My reports:** account-scoped MongoDB history, date/search filters, private
  image previews, PDF export, and deletion.
- **Compare scans:** side-by-side historical images and model scores. This
  does not measure clinical progression.
- **Specialist search:** `/consult?focus=respiratory` uses Leaflet,
  OpenStreetMap tiles, Nominatim geocoding, Overpass facility search, and the
  project-supplied `doctors.json` directory.
- **Verification:** creates a local review-request log and a PDF packet that
  includes the original image. User-entered external notes are labeled
  unverified. The app does not provide clinician review and does not let a
  user mark their own result as verified. An authorized reviewer can update a
  request through the token-protected reviewer endpoint described below.
- **Chest health assistant:** fixed educational answers and appointment
  checklist; it is not an LLM or medical advice service.

## Experimental multiclass model

The supplied Kaggle dataset has three folder labels: `Lung_Opacity`,
`Normal`, and `Viral Pneumonia`. `Lung Opacity` is an image finding, not an
infection diagnosis. This dataset does not label bronchitis or other viral
respiratory diseases. It is licensed under CC BY 4.0; retain attribution to
[the dataset source](https://www.kaggle.com/datasets/fatemehmehrparvar/lung-disease).

With the extracted images in `data/training/lung-disease/`, train the
experimental classifier with:

```sh
.venv/bin/python train_multiclass.py
```

The script uses a deterministic, stratified image-level split, removes exact
duplicate images, and writes `lumina_cxr_multiclass.keras` plus a manifest and
holdout metrics. It reuses the existing frozen image feature extractor and
trains a new three-class output layer. The old two-class weights are preserved.
When both the new model and its manifest exist, the app loads the new model on
restart. Use `--overwrite` to intentionally retrain an existing output.

The dataset does not provide patient identifiers, so the holdout cannot be
confirmed patient-independent and is not clinical validation. Scores remain
uncalibrated research indicators and must not be used to diagnose, assess
severity, or select treatment. A separate, appropriately labeled dataset
would be needed to train and evaluate bronchitis classification.

Registration requires a password of at least 12 characters (up to 72 UTF-8
bytes). Sessions use an HTTPS-only, HttpOnly, SameSite=Lax cookie with an
eight-hour expiry. The account and scan APIs retain CSRF protection.

## OpenStreetMap specialist search

The `/consult` map uses Leaflet and OpenStreetMap tiles, Nominatim for manual
city/PIN geocoding, and Overpass for nearby hospitals, clinics, and doctors.
It requires no API key or billing account. Search is explicit (there is no
autocomplete); the browser debounces repeated manual submissions, while the
server caches lookups and rate-limits Nominatim requests. The server identifies
itself to Nominatim with a project-specific `User-Agent`.

Geolocation is requested only after the user clicks **Use my current
location** and grants browser permission. The coordinates are sent to this
app and to Overpass for that search only; manually entered locations are sent
to Nominatim. The app does not save these searches to MongoDB. Nearby searches
use a 15 km radius. The default filter shows facilities whose OSM name,
`healthcare:speciality`, description, or department tags explicitly mention
chest or respiratory terms. If there are no matching tags, the page falls back
to the nearest tagged hospitals (or nearest available clinics/doctors when
hospitals are absent); missing specialty and department tags are shown as
“Not available.” The **All Nearby Hospitals & Clinics** option shows every
returned facility. Results and map markers are ordered by straight-line
distance from the active location, not driving distance. OSM facilities are
community-contributed—not verified for pneumonia treatment, open status, or
clinical suitability. Call ahead. The map displays required OpenStreetMap
attribution. Project directory entries remain user-supplied/unverified, and
some Practo URLs point to the general site rather than provider-specific
booking pages.

## Local data and API

MongoDB Community is bound to `127.0.0.1:27017`; the configured app user has
access only to the `lumina_cxr` database. Uploaded images are stored under
`data/private/scans` using randomized filenames and restrictive permissions.
API responses do not expose filesystem paths. No Atlas, Firebase, or Supabase
database is used.

Existing API operations include:

- `/api/auth/register`, `/api/auth/login`, `/api/auth/logout`, `/api/auth/me`
- `/api/scans` for account-scoped scan creation and history
- `/api/scans/{id}/image`, `/api/scans/{id}/report.pdf`, and
  `/api/scans/{id}/verification-packet.pdf`
- `/api/scans/{id}/verification-requests` and
  `/api/verification-requests/{id}/notes`
- `PATCH /api/verification-requests/{id}/review` (configured reviewer token)
- `/consult?focus=respiratory` and `/api/doctors`

To enable reviewer status updates, set a private random value of at least 32
characters in `VERIFICATION_REVIEW_TOKEN`. Keep it out of the browser and share
it only with the trusted person responsible for recording an actual clinical
review. The reviewer endpoint accepts only `verified_confirmed` or
`verified_overridden` and requires a review note; it records who submitted the
note as the configured reviewer, but the app cannot independently verify
qualifications or the authenticity of external notes. Leave the setting empty
to disable reviewer updates.

Patient guidance uses the top model class and its score tier: Low below 0.50,
Moderate from 0.50 to below 0.75, and High at or above 0.75. The app specialist
routing threshold is 0.50 for Viral Pneumonia and Lung Opacity; High-tier
results surface unverified directory entries, while Moderate-tier results
offer the verification packet. These uncalibrated model scores and operational
thresholds are not clinical probabilities, diagnoses, or individualized
triage. Educational content in `content/conditions.json` is marked
`NEEDS CLINICAL REVIEW`. Emergency signs are shown in the app; in India call
112 or use your local emergency number.

## Tests

```sh
set -a; [ ! -f .env ] || . ./.env; set +a; .venv/bin/python -m unittest discover -s tests -v
```

Inference tests use generated non-clinical images and do not measure clinical
performance.
