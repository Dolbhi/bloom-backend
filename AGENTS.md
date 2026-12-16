# AGENTS.md: Plant Bloom API Contract

This file is the single source of truth for the HTTP API between the Expo (React Native) frontend and the Django REST backend. Frontend and backend agents, and any MCP tools they use, must follow it. If the code and this file disagree, treat it as a bug in whichever side moved, then fix it here first.

**Contract version:** 0.10.0
**Base URL:** `https://<render-service>.onrender.com/api/v1`
**Schema:** the backend serves an OpenAPI schema at `/api/v1/schema/` (drf-spectacular). Frontend types are generated from it. Backend CI validates the generated schema. This file describes intent; the OpenAPI schema describes exact types.

---

## 0. Working Rules for Agents

1. **Contract first.** Change this file before changing an endpoint. Frontend agents may assume the shapes here exist even if the backend has not built them yet, and should mock them until they do.
2. **Versioning.** Breaking changes (removing a field, renaming, changing a type, changing a status meaning) require a new contract version and a note in the changelog (section 12). Additive changes (new optional fields, new endpoints) do not.
3. **Owners.** Each endpoint has a `Owner` tag: `FE` or `BE`. The owner implements it. Both sides must agree on the shape before implementation.
4. **Do not invent fields.** If a screen needs data not listed here, add it to this file as a proposed change and flag it. Do not work around it client-side or with undocumented fields.
5. **Errors are part of the contract.** Every endpoint can return the error shapes in section 2.

---

## 1. Conventions

| Topic | Rule |
|---|---|
| Format | JSON request and response bodies, `Content-Type: application/json` (except media upload, see 4.1) |
| Casing | `snake_case` for all JSON keys |
| IDs | UUID v4 strings, e.g. `"8f1c2a4e-6b7d-4e9a-9d3c-2f5b8a1e7c10"` |
| Timestamps | ISO 8601 UTC with `Z`, e.g. `"2026-11-30T04:15:00Z"` |
| Dates (no time) | `YYYY-MM-DD` |
| Months | Calendar response uses zero-padded strings `"01"`–`"12"` |
| Coordinates | Decimal degrees, WGS84. `latitude` in `[-90, 90]`, `longitude` in `[-180, 180]` |
| Pagination | Cursor-based. List responses are `{ "next": string\|null, "previous": string\|null, "results": [...] }`. `limit` defaults to 20, max 50 |
| Empty values | Use `null` for unknown scalars and `[]` for empty lists. Do not omit keys |
| Booleans | `true` / `false` only |
| Enums | Lowercase snake_case strings, listed in each endpoint |

### Shared enums

```
submission_status:  approved | changes_requested | rejected | removed | hidden
review_decision:    approve | request_changes | reject | remove
user_role:          user | moderator | admin
season:             spring | summer | autumn | winter
hemisphere:         northern | southern
growth_habit:       tree | shrub | herb | grass | climber | fern | palm
bloom_status:       blooming_now | blooming_soon | not_blooming
data_source:        community | external
allergen_level:     none | low | moderate | high
photo_source:       inaturalist
photo_license:      cc0 | cc-by | cc-by-sa | cc-by-nd | cc-by-nc | cc-by-nc-sa | cc-by-nc-nd
```

`grass` covers grasses, sedges and rushes. `photo_source` and `photo_license` appear only inside `photo_credit` (5.4). `data_source` says where a specimen's current bloom comes from (7.5).

Generic content flags, `trusted`/`reviewer` roles, and grid-rounded public locations are not implemented. Do not rely on them in v1. `allergen_level` is implemented and curated in Django admin; it drives hay-fever alerts.

---

## 2. Authentication, Authorization, and Errors

### 2.1 Tokens

- Auth uses **JWT** via `djangorestframework-simplejwt`.
- **Access token:** 15 minutes. Sent on every authenticated request as `Authorization: Bearer <access>`.
- **Refresh token:** 30 days. **Rotated** on every refresh, and the old one is blacklisted.
- Frontend stores the refresh token in **Expo SecureStore**. Never in AsyncStorage or plain state persistence.
- On `401`, the frontend calls `POST /auth/refresh/` once, then retries the original request. If refresh fails, it signs the user out.
- `POST /auth/logout/` blacklists the refresh token.

### 2.2 Email verification

- Registration creates an account with `is_email_verified: false` and returns JWTs. The default backend configuration requires verification before login.
- Until verified, users cannot upload photos, create submissions, submit reports, or suggest plant edits. These write actions return `403`.
- Public reads remain available without authentication.

### 2.3 Roles

| Role | How assigned |
|---|---|
| `user` | Default at registration |
| `moderator` | Assigned manually in Django admin, or review access is enabled by the configured reputation/submission metrics |
| `admin` | Manual, Django admin only |

There are no distinct `trusted` or `reviewer` roles. Users eligible by metrics receive `can_moderate` access; moderators/admins also qualify. The configured eligibility rules are documented in 8.8.

### 2.4 Permission matrix

Public plant, calendar, map, and profile reads are anonymous. Submission, upload, report, and plant-edit writes require a verified account. Owners can edit their own submissions only while they are `changes_requested`. Users with `can_moderate` can access the moderation queue, moderation actions, and the audit log. App feedback (`POST /feedback/`) needs any logged-in account, or no account at all while the server allows anonymous feedback for a presentation; its summary is staff only (8.10). There is no assigned-reviewer workflow, suspension/appeal workflow, or generic flag workflow.

### 2.5 Error shape

The backend uses standard Django REST Framework error responses, not a common `{error: ...}` envelope. Validation errors are field-keyed objects, for example:

```json
{ "password": ["This password is too short. It must contain at least 8 characters."] }
```

- Authentication, permission, not-found, conflict, and throttling errors generally use `{ "detail": "..." }`.
- Do not depend on stable application error codes or a `fields` wrapper. Validation detail is returned directly by field name.

| HTTP | Current response | When |
|---|---|---|
| 400 | Field-keyed validation errors or `{ "detail": "..." }` | Invalid request |
| 401 | `{ "detail": "..." }` | Missing/invalid token |
| 403 | `{ "detail": "..." }` | Verification or permission denied |
| 404 | `{ "detail": "..." }` | Resource missing or not visible |
| 409 | `{ "detail": "..." }` | Conflict, such as a concurrent moderation decision |
| 422 | `{ "detail": "..." }` | Invalid submission transition |
| 429 | `{ "detail": "...", "available_in": ... }` | Throttled request |
| 500 | Django/DRF server error response | Unexpected error |

### 2.6 Rate limits

These are the current default settings; deployments may override them through environment variables.

| Scope | Limit |
|---|---|
| Auth endpoints | 20 per minute; anonymous requests are keyed by IP, authenticated requests by user |
| `POST /submissions/{id}/reports/` | 20 per hour per verified user |
| `POST /feedback/` | 10 per hour per user, or per `device_id` when not logged in (per IP if no `device_id`), plus 300 per hour per IP for everyone (8.10) |
| Submission creation and other endpoints | No rate limit is currently configured |

---

## 3. Accounts and Auth (Category 2)

### 3.1 `POST /auth/signup/` — Owner: BE
Auth: none. Rate limit: auth scope (2.6).

Request:
```json
{
  "email": "jane@example.com",
  "password": "correct-horse-battery",
  "display_name": "Jane"
}
```

`display_name` is optional, defaults to an empty string, and is limited to 50 characters. Password validation uses Django's configured validators (minimum 8 characters, common-password and user-similarity checks). Consent versions are not collected by this API.

Response `201`:
```json
{
  "user": {
    "id": "...",
    "email": "jane@example.com",
    "display_name": "Jane",
    "reputation": 0,
    "role": "user",
    "is_email_verified": false,
    "can_moderate": false,
    "reviewer_disabled": false,
    "reviewer_eligibility": {
      "eligible": false,
      "reason": "reputation_too_low",
      "disabled": false,
      "reputation": 0,
      "reputation_required": 100,
      "submissions": 0,
      "submissions_required": 20,
      "declined_submissions": 0,
      "declined_percent": 0,
      "max_declined_percent": 15
    }
  },
  "access": "eyJ...",
  "refresh": "eyJ..."
}
```

The verification email is sent, but JWTs are issued immediately. The default backend configuration requires verification before login and before upload, submission, report, and plant-edit writes.

### 3.2 `POST /auth/verify-email/` — Owner: BE
Auth: none.

Request: `{ "uid": "string", "token": "string" }`
Response `200`: `{ "message": "Email verified successfully.", "user": { ... } }`
Errors: HTTP `400` field-keyed validation errors (expired or used token).

### 3.3 `POST /auth/resend-verification/` — Owner: BE
Auth: none. Always returns `202` to avoid account enumeration.

Request: `{ "email": "jane@example.com" }`
Response `202`: `{ "message": "If an unverified account exists for this address, a verification email has been sent." }`

### 3.4 `POST /auth/login/` — Owner: BE
Auth: none. Rate limit: auth scope (2.6).

Request: `{ "email": "jane@example.com", "password": "..." }`
Response `200`:
```json
{
  "access": "eyJ...",
  "refresh": "eyJ...",
  "user": {
    "id": "...",
    "email": "jane@example.com",
    "display_name": "Jane",
    "reputation": 42,
    "role": "user",
    "is_email_verified": true,
    "can_moderate": false,
    "reviewer_disabled": false,
    "reviewer_eligibility": {
      "eligible": true,
      "reason": "eligible",
      "disabled": false,
      "reputation": 100,
      "reputation_required": 100,
      "submissions": 20,
      "submissions_required": 20,
      "declined_submissions": 0,
      "declined_percent": 0,
      "max_declined_percent": 15
    }
  }
}
```
Errors: bad credentials return HTTP `400` with `non_field_errors`. Unverified users are denied login when `REQUIRE_EMAIL_VERIFICATION` is enabled (default).

### 3.5 `POST /auth/refresh/` — Owner: BE
Auth: none (refresh token in body).

Request: `{ "refresh": "eyJ..." }`
Response `200`: `{ "access": "eyJ...", "refresh": "eyJ..." }` (new refresh token; old one is blacklisted)
Errors: HTTP `401` with a standard `{ "detail": "..." }` response.

### 3.6 `POST /auth/logout/` — Owner: BE
Auth: bearer.

Request: `{ "refresh": "eyJ..." }`
Response `204` (no body).

### 3.7 `POST /auth/password-reset/` — Owner: BE
Auth: none. Always returns `202`.

Request: `{ "email": "jane@example.com" }`
Response `202`: `{ "message": "If an account exists for this address, a password reset email has been sent." }`

### 3.8 `POST /auth/password-reset/confirm/` — Owner: BE
Auth: none.

Request: `{ "uid": "string", "token": "string", "new_password": "string" }`
Response `200`: `{ "message": "Password reset successfully." }`
Errors: HTTP `400` field-keyed validation errors.

### 3.9 `GET /users/me/` — Owner: BE
Auth: bearer.

Response `200`:
```json
{
  "id": "...",
  "email": "jane@example.com",
  "display_name": "Jane",
  "is_email_verified": true,
  "role": "user",
  "reputation": 12,
  "can_moderate": false,
  "reviewer_disabled": false,
  "reviewer_eligibility": {
    "eligible": false,
    "reason": "reputation_too_low",
    "disabled": false,
    "reputation": 12,
    "reputation_required": 100,
    "submissions": 0,
    "submissions_required": 20,
    "declined_submissions": 0,
    "declined_percent": 0,
    "max_declined_percent": 15
  },
  "submissions": {
    "next": null,
    "previous": null,
    "results": []
  }
}
```

`submissions` is the current user's cursor-paginated submission list. Notification and alert preferences are not part of this payload; they are managed through `GET/PATCH/PUT /alerts/preferences/` (6.6).

### 3.10 `PATCH /users/me/` — Owner: BE
Auth: bearer.

Request: `{ "display_name": "Jane D.", "email": "jane.d@example.com" }` (send only the fields being changed).
Response `200`: updated user object (same shape as 3.9).

Changing `email` may require the account to verify the new address again; clients should refresh `GET /users/me/` after a successful update. Notification preferences are managed separately through `GET/PATCH/PUT /alerts/preferences/` (6.6); do not send that field here.

### 3.11 `POST /users/me/password/` — Owner: BE
**Unimplemented.** No backend route is available.

### 3.12 `DELETE /users/me/` — Owner: BE
**Unimplemented.** No backend route is available; account deletion and submission anonymization are not supported.

### 3.13 `GET /users/{id}/` — Owner: BE
Auth: none; public profile is available anonymously.

Response `200`: `{ "id", "display_name", "reputation", "date_joined", "submissions": { "next", "previous", "results" } }`. Email is never returned.

### 3.14 `GET /legal/current/` — Owner: BE
**Unimplemented.** No backend route is available.

---

## 4. Plant Submission (Category 3)

### 4.1 Photo uploads and serving

The backend uses photo keys, not media IDs or a completion state. The API validates the uploaded image, size, and metadata when a submission is created.

#### `POST /uploads/presign/` — Owner: BE
Auth: verified user. Returns HTTP `201`.

Request: `{ "content_type": "image/jpeg", "size_bytes": 1843021 }`

Allowed types: `image/jpeg`, `image/png`, `image/heic`. Maximum size: 10 MiB.

Response:
```json
{
  "upload_url": "https://...",
  "photo_key": "...",
  "expires_in": 300,
  "method": "PUT",
  "headers": { "Content-Type": "image/jpeg" }
}
```

The client sends the raw bytes to `upload_url` with the returned method and headers. For local storage, the URL is served by `PUT /uploads/local/{token}/`; this development route is not used with S3 storage.

#### `GET /photos/{key}/?size=<size>` — Owner: BE
Redirects to the stored photo URL. `size` is `thumbnail`, `normal`, or `original` (default `normal`). Public submissions' photos can be viewed publicly; unsubmitted uploads can only be previewed by their owner.

There is no `/media/{media_id}/complete/` route or `ready` status. Photo processing/completion is not a separate API operation.

### 4.2 Plant name search

#### `GET /plants/search/?q=<text>&tracked=<bool>` — Owner: BE
Auth: optional. Used for autocomplete on the submission form. Min `q` length 2. Returns at most 10.

Response `200`: an array of `{ "id", "common_name", "scientific_name", "status", "is_tracked" }`. Returns at most 10 matches. Approved plants and the caller's own pending plants can be returned. `is_tracked` is `true` when the caller has saved the plant to their tracked list and is always `false` for anonymous callers. The optional `tracked` filter behaves like 7.1: `true` returns only the caller's tracked plants (requires authentication, otherwise `401`), `false` excludes them. No `match` classification is provided, and approved plants are not filtered by whether they have approved submissions.

### 4.3 Create submission

#### `POST /submissions/` — Owner: BE
Auth: verified user. No submission-creation rate limit is currently configured.

Request:
```json
{
  "plant_id": "...",
  "photo_key": "user-id/photo.jpg",
  "lat": -37.8136,
  "lng": 144.9631,
  "observed_at": "2026-08-14T03:20:00Z",
  "bloom_start": "2026-08-01",
  "bloom_end": "2026-09-30",
  "description": "Bright yellow ball-shaped flowers on a small tree."
}
```

Say which plant it is in one of three ways:
- `plant_id`: a species picked from search.
- `new_plant_name`: a typed name. If a specimen (7.5) of an approved plant with that common or scientific name is within `SPECIMEN_RADIUS_M`, the submission joins that plant and specimen instead of creating a new plant.
- `specimen_id`: a plant the user tapped on the map. The plant comes from the specimen. `plant_id` may be sent too but must match; `new_plant_name` may not.

`lat` and `lng` are required, except with `specimen_id`, when they are optional and default to the specimen's coordinates. Send both or neither. `photo_key` and one `bloom_start`/`bloom_end` date range are required. `observed_at` is when the plant was seen; it is optional, defaults to the time of submitting, and may not be more than 10 minutes in the future. The description is optional, may be blank, and is limited to 2,000 characters. A date range may not end before it starts and is limited to 366 days. Plant names are 2–80 characters. A photo key can be submitted only once. `client_request_id` idempotency is unimplemented.

**Every submission is its own record.** Submissions are never merged; each keeps its own location, `observed_at`, bloom window, description and photo. The backend links each one to a **specimen** (one physical plant on the map, 7.5):
1. the specimen picked with `specimen_id` (the link is "pinned" and survives regrouping), otherwise
2. the nearest specimen of the same plant whose anchor point is within `SPECIMEN_RADIUS_M` (20 m), otherwise
3. a new specimen anchored at this submission's location.

Grouping applies across users and across imported data.

Response `201`:
```json
{
  "id": "...",
  "status": "approved",
  "revision": 1,
  "plant": { "id": "...", "common_name": "Golden Wattle", "status": "approved" },
  "specimen_id": "...",
  "observed_at": "2026-08-14T03:20:00Z",
  "photos": [
    {
      "id": "...",
      "photo_url": "https://.../photos/user-id/photo.jpg?size=normal",
      "thumbnail_url": "https://.../photos/user-id/photo.jpg?size=thumbnail",
      "created_at": "2026-11-30T04:15:00Z"
    }
  ],
  "grouped": false,
  "message": null,
  "created_at": "2026-11-30T04:15:00Z"
}
```

New submissions are created as `approved`, and their plant is published immediately. `id` is always the new submission. `grouped` is `true` when it joined a specimen already on the map, and `message` is then a user-facing note such as "Your sighting was added to a Golden Wattle already on the map." (otherwise `null`). Reputation for a submission is awarded once per user per specimen: submitting the same plant again adds a record but no extra reputation.

Errors: validation failures are HTTP `400`.

### 4.4 Submission detail

Returned by get and patch. Public reads include exact coordinates. A separate submission-review workflow is not implemented.

```json
{
  "id": "...",
  "status": "approved",
  "revision": 1,
  "plant": { "id": "...", "common_name": "Golden Wattle", "status": "approved" },
  "specimen_id": "...",
  "photo_url": "https://.../photos/user-id/photo.jpg?size=normal",
  "thumbnail_url": "https://.../photos/user-id/photo.jpg?size=thumbnail",
  "photos": [
    {
      "id": "...",
      "photo_url": "https://.../photos/user-id/photo.jpg?size=normal",
      "thumbnail_url": "https://.../photos/user-id/photo.jpg?size=thumbnail",
      "created_at": "2026-11-30T04:15:00Z"
    }
  ],
  "contributor_count": 1,
  "lat": -37.8136,
  "lng": 144.9631,
  "observed_at": "2026-08-14T03:20:00Z",
  "bloom_start": "2026-08-01",
  "bloom_end": "2026-09-30",
  "description": "Bright yellow ball-shaped flowers on a small tree.",
  "contributor": { "id": "...", "display_name": "Jane" },
  "latest_review": null,
  "created_at": "2026-11-30T04:15:00Z",
  "updated_at": "2026-11-30T04:15:00Z"
}
```

`specimen_id` is the physical plant this submission belongs to (7.5); use it to open the specimen screen. `observed_at` is when the plant was seen. `photos` lists the submission's photos, oldest first; since submissions are no longer merged this is normally one photo, and `contributor_count` is normally `1`. `photo_url` and `thumbnail_url` point at the first (primary) photo. Submissions are always users' own uploads, so they carry no `photo_credit`; imported photos are external sightings (5.4). `latest_review` is `null` for anonymous/public viewers; the submitter and moderators may see the latest decision and comment. A submission becomes `hidden` when its open-report count reaches `REPORT_HIDE_THRESHOLD`; hidden submissions return `404` to the public and remain visible to their owner and moderators. There is no `status_note`, `review_summary`, or moderation-pending state in this API.

### 4.5 Own submissions

`GET /submissions/mine/` is unimplemented. `GET /users/me/` includes the caller's cursor-paginated submissions instead.

#### `GET /submissions/{id}/` — Owner: BE
Auth: optional. Approved submissions are public; owners and users with moderation access can also see their visible submissions. Returns the detail shape in 4.4.
Errors: `404 not_found` for others.

#### `PATCH /submissions/{id}/` — Owner: BE
Auth: verified owner. Allowed only when `status` is `changes_requested`. Any subset of the create fields may be sent. A successful edit publishes the submission again.

Errors: HTTP `422` when the submission is not in an editable state.

#### `POST /submissions/{id}/withdraw/` — Owner: BE
**Unimplemented.**

#### `POST /submissions/{id}/resubmit/` — Owner: BE
**Unimplemented.**

---

## 5. Plant Details (Category 4)

### 5.1 `GET /plants/{id}/` — Owner: BE
Auth: optional. The endpoint is public and does not return a `viewer_contributed` field.

Response `200`:
```json
{
  "id": "...",
  "common_name": "Golden Wattle",
  "scientific_name": "Acacia pycnantha",
  "description": "Plant description.",
  "family": "Fabaceae",
  "growth_habit": "tree",
  "allergen_level": "low",
  "flowering_months": ["07", "08", "09", "10", "11"],
  "status": "approved",
  "is_tracked": false,
  "hero_photo_url": "https://.../photos/user-id/photo.jpg?size=normal",
  "hero_photo_credit": null,
  "prediction": {
    "method": "thermal_time",
    "start": "03-12",
    "end": "03-20",
    "based_on": 5,
    "bloom_status": "blooming_soon",
    "starts_in_days": 9,
    "summary": "Thermal-time model predicts blooming early Mar to late Mar (GDD 250 at base 10°C, 5 sightings)",
    "confidence": 0.76,
    "confidence_label": "high",
    "gdd_base_temp_c": 10.0,
    "gdd_threshold": 250.0,
    "gdd_accumulated": 180.0,
    "bloom_duration_days": 9,
    "chill_units_required": 500.0,
    "chill_units_accumulated": 512.0,
    "dormancy_break": "2026-08-15",
    "forecast_until": "2026-03-28",
    "historical_reference": { "year": 2025, "first_bloom": "2025-03-14" }
  },
  "submission_count": 5,
  "contributor_count": 4,
  "locations": [{ "submission_id": "...", "lat": -37.8136, "lng": 144.9631 }],
  "submissions": {
    "next": null,
    "previous": null,
    "results": []
  }
}
```
`submission_count` is the number of approved user submissions for the plant (imported sightings are not counted). `contributor_count` is the number of distinct users who have contributed an approved photo to the plant. `locations` contains exact coordinates for approved submissions and is limited to the newest 500; use the map (7.2) for specimens. `submissions.results` contains gallery entries with `id`, `plant`, `specimen_id`, `photo_url`, `thumbnail_url`, `photos`, `contributor_count`, `observed_at`, `bloom_start`, `bloom_end`, `contributor`, and `created_at`.

`family` is a string (`""` when unknown). `growth_habit` is a `growth_habit` enum value or `null`. `allergen_level` is an `allergen_level` enum value, curated in Django admin; it defaults to `none` for plants that have not been reviewed and drives hay-fever alerts (6.4). `flowering_months` lists the months the species usually flowers, as zero-padded strings in calendar order; it is `[]` when unknown. `family`, `growth_habit`, `allergen_level` and `flowering_months` come from imported reference data (5.4) or Django admin as applicable, are not user-editable, and are separate from `prediction`, which is based on sightings and weather. The hero photo is a community photo when one exists; otherwise the newest imported photo, and then `hero_photo_credit` is its `photo_credit` (5.4). `hero_photo_credit` is `null` for community photos. `is_tracked` is `true` when the caller has saved the plant to their tracked list and is always `false` for anonymous callers (see 7.4).

The embedded `prediction` is computed lazily the first time a plant's detail is requested and then cached. Plants with species thermal-time data use the growing-degree-day (GDD) model, optionally preceded by the Utah chill-units model to determine dormancy break; daily temperatures come from Open-Meteo and are blended with historical climatology past the forecast horizon. Plants without that data (or where the thermal model cannot run) fall back to the circular mean of the bloom windows of approved submissions and imported sightings. `method` is `thermal_time`, `chill_gdd`, or `historical`. The optional GDD/chill fields are present only when that model was used; `starts_in_days` is present when applicable. `fallback_reason` is present when a parameterised plant fell back to historical data (for example `weather_unavailable` or `beyond_climate_horizon`). Confirmation counts, aggregated windows, centroid rounding, and viewer-contribution status are unimplemented.

Errors: `404` if the plant is missing or not visible to the caller.

### 5.2 `GET /plants/{id}/submissions/?cursor=&limit=` — Owner: BE
Auth: optional. Approved submissions only, for the "contributions" section. This standalone route is being added; it returns the same gallery-entry shape as `submissions.results` in 5.1 using cursor pagination.

Response (cursor-paginated):
```json
{
  "next": null,
  "previous": null,
  "results": [
    {
      "id": "...",
      "plant": { "id": "...", "common_name": "Golden Wattle" },
      "photo_url": "https://...",
      "thumbnail_url": "https://...",
      "photos": [
        {
          "id": "...",
          "photo_url": "https://...",
          "thumbnail_url": "https://...",
          "created_at": "2026-02-10T00:00:00Z"
        }
      ],
      "contributor_count": 1,
      "specimen_id": "...",
      "observed_at": "2026-02-09T23:10:00Z",
      "bloom_start": "2026-08-01",
      "bloom_end": "2026-09-30",
      "contributor": { "id": "...", "display_name": "Jane" },
      "created_at": "2026-02-10T00:00:00Z"
    }
  ]
}
```

### 5.3 Confirmations (post-launch, roadmap)
`POST /plants/{id}/confirmations/` — Owner: BE. Auth: verified user. Request: `{ "observed_at": "2026-11-28", "latitude": -37.8, "longitude": 144.9 }`. Response `201`. Rate limit: 1 per plant per user per day.

### 5.4 Imported data and credits

Plants and sightings are partly filled from external sources by backend management commands (no API route). Imported sightings are **external sightings**, stored apart from users' submissions. They are the baseline for the map when we have no community data yet: they are grouped into specimens like submissions (7.5), feed bloom predictions (6.1), and provide the plant hero photo until a community photo exists. They never appear in submission lists or counts.

An imported photo carries a `photo_credit` (on `external_sightings` entries and the photo of an `external` specimen in 7.5, and `hero_photo_credit` in 5.1):

```json
{
  "attribution": "(c) Jane Doe, some rights reserved (CC BY)",
  "license": "cc-by",
  "source": "inaturalist",
  "source_url": "https://www.inaturalist.org/observations/123456"
}
```

`source_url` may be `null`. **FE must show `attribution` wherever an imported photo is shown full size** (plant hero photo, specimen photo, external sightings list), and should link to `source_url`; the licences require it. Thumbnails in lists and map pins may omit it.

The app's About/Credits screen must also credit the data sources:
- iNaturalist (sightings and photos), https://www.inaturalist.org
- Atlas of Living Australia (plant names), https://www.ala.org.au
- AusTraits (plant type and flowering months, CC-BY 4.0): Falster, Gallagher et al. (2021) *AusTraits, a curated plant trait database for the Australian flora*, Scientific Data 8: 254. https://doi.org/10.5281/zenodo.24543275

---

## 6. Temporal Representation (Category 5)

### 6.1 Bloom prediction

There is no standalone bloom-prediction route. Plant detail (5.1) embeds a prediction. The evidence is the bloom windows of approved submissions plus imported external sightings (5.4). Optional `lat`/`lng` restrict the evidence to sightings within the configured prediction radius and provide the weather location when present.

- **Thermal-time model.** When a plant has `gdd_base_temp_c` and `gdd_threshold`, the backend accumulates growing degree days since dormancy break using daily min/max temperatures from Open-Meteo. If the plant also has `chill_units_required`, the Utah chill-units model is used first to find when dormancy breaks. Forecast temperatures cover the near future; beyond that the model blends in historical climatology. The first day the GDD threshold is reached becomes `start`, and `end` is `start` plus the species bloom duration. `method` is `thermal_time` or `chill_gdd`.
- **Historical fallback.** Plants without thermal parameters, or plants whose thermal prediction would fall beyond the climate horizon (or whose weather is unavailable), use the circular mean of approved sighting windows. `method` is `historical`; `fallback_reason` explains a fallback, and the summary uses the most recent year's first sighting when available.
- **Confidence.** `confidence` is a number from `0` to `1`; `confidence_label` is `low`, `medium`, or `high`.

The response always includes `method`, `start`, `end`, `based_on`, `bloom_status`, `summary`, `confidence`, and `confidence_label`. `starts_in_days` is present when the window is upcoming. `historical_reference` (`year`, `first_bloom`) is included when sightings exist. Thermal fields are optional and present only when applicable.

Species parameters (`gdd_base_temp_c`, `gdd_threshold`, `bloom_duration_days`, `chill_units_required`) are stored on the plant and currently managed through Django admin; they are not accepted by the plant-edit API.

### 6.2 Seasonal calendar

#### `GET /calendar/?lat=<lat>&lng=<lng>&season=<season>` — Owner: BE
Auth: none. Both `lat` and `lng` are required. Hemisphere is derived from latitude. `season` is optional and defaults to the current season at that latitude.

Response `200`:
```json
{
  "hemisphere": "southern",
  "season": "spring",
  "months": ["09", "10", "11"],
  "radius_km": 50,
  "blooming_now": [],
  "blooming_soon": [],
  "timeline": []
}
```

- Each item in `blooming_now` and `timeline` contains `plant_id`, `common_name`, `start`, `end`, and `based_on`. Items in `blooming_soon` also include `starts_in_days`.
- `months` contains zero-padded month strings for the selected season. The response does not include year, month, or per-day bloom arrays.

### 6.3 Plant timeline

#### `GET /plants/{id}/timeline/` — Owner: BE
**Unimplemented.** No backend route is available.

### 6.4 Pollen and hay fever warnings

There is no external pollen provider or `GET /pollen/warnings/` route. Hay-fever risk is derived from the same bloom prediction as the calendar (6.1) combined with the plant's curated `allergen_level` (5.1). The alert engine notifies a user when a nearby plant is `blooming_now` or `blooming_soon`:

- **Bloom alert** (`bloom_alert`): any nearby approved plant whose prediction is blooming now or soon. Optional `bloom_alerts_enabled` preference turns these off.
- **Hay-fever alert** (`hay_fever_alert`): only plants whose `allergen_level` is `moderate` or `high`. Optional `hay_fever_alerts_enabled` preference turns these off.

"Nearby" means an approved sighting within the user's saved `radius_km`. Alerts are created by `python manage.py send_alerts` (optionally `--user <uuid>` or `--dry-run`); the command can be run from cron/a Render job. The same plant and kind are not alerted again within `BLOOM_ALERT_COOLDOWN_DAYS` (default 7). Each alert appears in `GET /notifications/`; push-token registration exists, but actual push delivery is still a separate step.

### 6.5 Caching
There are no pollen or standalone prediction endpoints to cache. The frontend should avoid unnecessary repeated requests to the plant-detail endpoint. The alert command reuses the cached bloom prediction.

### 6.6 Push devices and notifications

Users receive short-lived notifications attached to their account; alert preferences and location are stored per user (6.6). Push delivery is not implemented yet, but Expo push tokens can be registered now.

#### `POST /devices/` — Owner: BE
Auth: bearer. Registers or refreshes the caller's Expo push token.

Request:
```json
{ "token": "ExponentPushToken[xxxxxxxxxxxxxxxxxxxxxx]", "platform": "ios" }
```

`platform` is `ios` or `android`. Tokens are unique: registering the same token again updates its owner and platform instead of creating a duplicate.

Response `201` when created, `200` when updated:
```json
{
  "id": "...",
  "token": "ExponentPushToken[xxxxxxxxxxxxxxxxxxxxxx]",
  "platform": "ios",
  "created_at": "2026-12-06T04:15:00Z",
  "updated_at": "2026-12-06T04:15:00Z"
}
```

#### `DELETE /devices/{device_id}/` — Owner: BE
Auth: bearer. Deletes one of the caller's devices. Response `204`. Returns `404` for another user's device.

#### `GET /notifications/?unread=<bool>&cursor=&limit=` — Owner: BE
Auth: bearer. Returns the caller's active notifications, newest first, cursor-paginated. Notifications that are expired or dismissed are excluded. `unread` is optional; `true` returns only unread items, `false` only read ones.

Response `200`:
```json
{
  "next": null,
  "previous": null,
  "results": [
    {
      "id": "...",
      "kind": "bloom_alert",
      "title": "Golden Wattle is blooming near you",
      "body": "Sightings are starting within 5 km of your saved location.",
      "data": { "plant_id": "..." },
      "created_at": "2026-12-06T04:15:00Z",
      "expires_at": "2026-12-13T04:15:00Z",
      "read_at": null,
      "dismissed_at": null,
      "is_read": false
    }
  ]
}
```

`kind` is `bloom_alert`, `hay_fever_alert`, or `system`.

#### `POST /notifications/{id}/read/` — Owner: BE
Auth: bearer. Marks a notification read. Idempotent. Returns the notification object; `read_at` is set the first time.

#### `POST /notifications/{id}/dismiss/` — Owner: BE
Auth: bearer. Marks a notification dismissed. Idempotent. Returns the notification object; dismissed notifications no longer appear in the list.

Both action endpoints return `404` for another user's notification. Notifications expire after `NOTIFICATION_TTL_DAYS` (default 7). `python manage.py purge_notifications` deletes expired and dismissed rows, optionally with `--dry-run`.

#### `GET/PATCH/PUT /alerts/preferences/` — Owner: BE
Auth: bearer (a verified email is not required). Stores the caller's alert location and toggles.

`GET` returns the current preferences, creating the defaults (`radius_km` 50, both alert kinds enabled) the first time. Response `200`:
```json
{
  "lat": -37.8136,
  "lng": 144.9631,
  "radius_km": 50,
  "bloom_alerts_enabled": true,
  "hay_fever_alerts_enabled": true,
  "updated_at": "2026-12-08T04:15:00Z"
}
```

`PATCH` updates any subset; `PUT` replaces the supplied fields. `lat` and `lng` use the same names and ranges as the other read endpoints; send both, or send both as `null` to pause location-based alerts. `radius_km` must be between 1 and 500. Saving a location opts the user into the alert engine (6.4).

---

## 7. Spatial and Filtering (Categories 6 and 7)

### 7.1 Plant list

#### `GET /plants/?tracked=<bool>` — Owner: BE
Auth: optional. Returns approved plants only. Cursor pagination uses the `cursor` and `limit` parameters. The optional `tracked` filter restricts the list to (`true`) or excludes (`false`) the caller's tracked plants; `true` requires authentication and returns `401` for anonymous callers.

Response `200`:
```json
{
  "next": null,
  "previous": null,
  "results": [
    {
      "id": "...",
      "common_name": "Golden Wattle",
      "scientific_name": "Acacia pycnantha",
      "description": "Plant description.",
      "family": "Fabaceae",
      "growth_habit": "tree",
      "allergen_level": "low",
      "flowering_months": ["07", "08", "09", "10", "11"],
      "is_tracked": false
    }
  ]
}
```

`family`, `growth_habit`, `allergen_level` and `flowering_months` are described in 5.1. `is_tracked` is described in 7.4.

Plant filters `q`, bloom, distance/radius, allergen, and pending status are unimplemented.

### 7.2 Map pins

#### `GET /map/pins/?bbox=<west>,<south>,<east>,<north>&plant=<id>&blooming_now=<bool>&season=<season>&near=<lat>,<lng>&radius_km=<km>` — Owner: BE
Auth: none.

Send the area the map is showing, not the user's location. **One pin per specimen** (physical plant, 7.5). The app clusters nearby pins on the device (for example with Supercluster or the map library's built-in clustering); the backend does not cluster.

- `bbox` is required as `minLng,minLat,maxLng,maxLat`; coordinates must be in range and min values must be less than max values. No maximum area is enforced.
- Optional filters: `plant` (plant ID), `blooming_now`, `season`, and `near` with `radius_km`. Bloom filters use each specimen's current bloom.
- Specimens appear when their plant is approved and they have at least one approved submission or imported sighting.

Response `200`:
```json
{
  "count": 1,
  "truncated": false,
  "results": [
    {
      "id": "...",
      "lat": -37.8136,
      "lng": 144.9631,
      "plant": { "id": "...", "common_name": "Golden Wattle", "growth_habit": "tree" },
      "data_source": "community",
      "bloom_start": "2026-08-01",
      "bloom_end": "2026-09-30",
      "bloom_status": "blooming_now",
      "last_observed_at": "2026-08-14T03:20:00Z",
      "submission_count": 3,
      "external_count": 1,
      "thumbnail_url": "https://..."
    }
  ]
}
```

- `id` is the **specimen ID**; open the specimen screen with `GET /specimens/{id}/` (7.5). `plant.id` is the species, for filtering, tracking and colouring pins.
- `lat`/`lng` are the specimen's anchor point (exact). `growth_habit` may be `null`.
- The current bloom (`bloom_start`, `bloom_end`, `bloom_status`, `last_observed_at`, `thumbnail_url`) comes from the specimen's latest approved submission by `observed_at`. Only when it has no approved submission does it come from its latest imported sighting; `data_source` is then `external`.
- `submission_count` counts approved user submissions; `external_count` counts imported sightings.
- At most 500 specimens are returned, most recently observed first; `truncated` is true if more match. A backend summary for very wide zoom levels is planned but not built: when `truncated` is true, ask the user to zoom in.

### 7.3 Filter presets (optional, Category 7)
Filters are persisted on-device by FE (last used). No server endpoint is required for v1.

### 7.4 Tracked plants

Users can save plants to a personal "Tracked" list. Tracking is a personal preference, so it needs a bearer token but not a verified email address. Plants that are not visible to the caller return `404`.

#### `GET /plants/tracked/?cursor=&limit=` — Owner: BE
Auth: bearer. Returns the caller's tracked plants, newest first, cursor-paginated. Results use the same shape as 7.1, with `is_tracked` always `true`.

#### `POST /plants/{id}/track/` — Owner: BE
Auth: bearer. Adds the plant to the caller's tracked list. Idempotent: returns `201` when newly tracked and `200` when it was already tracked.

Response `201` / `200`:
```json
{
  "plant_id": "...",
  "is_tracked": true,
  "tracked_at": "2026-12-08T04:15:00Z"
}
```

#### `DELETE /plants/{id}/track/` — Owner: BE
Auth: bearer. Removes the plant from the caller's tracked list. Idempotent; returns `204` even when the plant was not tracked.

### 7.5 Specimens

A **specimen** is one physical plant at one spot, such as "the Golden Wattle at the park gate". It belongs to one plant (species) and has an anchor location. Submissions (4.3) and imported sightings (5.4) of that plant within `SPECIMEN_RADIUS_M` of the anchor belong to it. Anchors do not move. Moderators can lock a specimen after fixing its members by hand; the radius is a backend setting, and changing it regroups existing data.

#### `GET /specimens/{id}/?cursor=&limit=` — Owner: BE
Auth: optional. Returns `404` when the specimen is missing, its plant is not visible to the caller, or it has no approved submission or imported sighting.

Response `200`:
```json
{
  "id": "...",
  "lat": -37.8136,
  "lng": 144.9631,
  "plant": {
    "id": "...",
    "common_name": "Golden Wattle",
    "scientific_name": "Acacia pycnantha",
    "growth_habit": "tree",
    "status": "approved"
  },
  "data_source": "community",
  "bloom_start": "2026-08-01",
  "bloom_end": "2026-09-30",
  "bloom_status": "blooming_now",
  "last_observed_at": "2026-08-14T03:20:00Z",
  "submission_count": 3,
  "external_count": 1,
  "photo_url": "https://...",
  "thumbnail_url": "https://...",
  "photo_credit": null,
  "submissions": { "next": null, "previous": null, "results": [] },
  "external_sightings": [
    {
      "id": "...",
      "lat": -37.81362,
      "lng": 144.96305,
      "observed_at": "2025-09-14T02:00:00Z",
      "bloom_start": "2025-08-31",
      "bloom_end": "2025-09-28",
      "photo_url": "https://...",
      "thumbnail_url": "https://...",
      "photo_credit": { "attribution": "(c) Jane Doe, some rights reserved (CC BY)", "license": "cc-by", "source": "inaturalist", "source_url": "https://www.inaturalist.org/observations/123456" }
    }
  ]
}
```

- The summary fields match the map pin (7.2). `photo_url`/`thumbnail_url` are the photo of the observation the current bloom comes from; `photo_credit` is its credit when `data_source` is `external`, otherwise `null`.
- `submissions` is the specimen's bloom history: approved submissions as gallery entries (5.2), newest `observed_at` first, cursor-paginated with `cursor` and `limit`.
- `external_sightings` lists up to 20 imported sightings, newest first. Imported sightings have one observation date; their bloom window is centred on it.

---

## 8. Community Moderation (Category 8)

### 8.1 Current moderation model

Submissions are published immediately as `approved`; no submission approval or assigned-review workflow exists. Each distinct user's open report counts equally; reaching the configured report-count threshold changes the submission to `hidden` (public reads return `404`). Moderators manually review hidden submissions and either restore (`approve`) or remove (`remove`) them. Plant edits are separately queued for moderator decisions (`approve`, `request_changes`, or `reject`).

### 8.2 Moderator queue

#### `GET /moderation/queue/?type=<plant_edit|report>&cursor=&limit=` — Owner: BE
Auth: user with moderation access. Returns pending plant edits and open reports; higher-reputation reports come first, then oldest first. Plant edits follow reports. The caller's own items are excluded. The response is cursor-paginated.

Plant-edit items include `type`, `id`, `plant`, `proposed_changes`, `contributor`, `created_at`, and `queued_at`. Report items include `type`, `id`, `submission_id`, `thumbnail_url`, `plant_name`, `reason`, `weight`, `contributor`, `created_at`, and `queued_at`.

Submission review assignments and the `/reviews/queue/` endpoint are unimplemented.

### 8.3 Submission moderation

#### `GET /moderation/submissions/{id}/` — Owner: BE
Auth: user with moderation access. Returns submission details, contributor data, possible duplicates, previous reviews, reports, and exact coordinates.

#### `POST /moderation/submissions/{id}/decision/` — Owner: BE
Auth: user with moderation access. Hidden submissions can be restored with `approve` or taken down with `remove`; already approved submissions can only be taken down.

Request: `{ "decision": "remove", "comment": "Optional note." }`

`approve` restores a hidden submission and dismisses its open reports. `remove` marks the submission `removed` and resolves its open reports as `removed`.

Response includes `submission` (`id`, `status`), `review` (`id`, `decision`, `comment`, `submission_revision`), and `reputation_changes`.

An invalid transition returns HTTP `422`; a concurrent decision conflict may return `409`. Approval thresholds, request-changes/reject decisions for submissions, checklists, and a public submission-review endpoint are unimplemented.

### 8.4 Plant-edit moderation

#### `POST /plants/{id}/edits/` — Owner: BE
Auth: verified user. Request contains `proposed_changes` (a non-empty object with any of `common_name`, `scientific_name`, and `description`) and an optional `reason`. Response `201` contains `id`, `proposed_changes`, `reason`, `status`, and `created_at`.

#### `GET /moderation/plant-edits/{id}/` — Owner: BE
Auth: user with moderation access. Returns plant, current and proposed values, reason, contributor, review history, and creation time.

#### `POST /moderation/plant-edits/{id}/decision/` — Owner: BE
Auth: user with moderation access. Accepts `decision` (`approve`, `request_changes`, or `reject`) and an optional comment. Returns the edit status, review, and reputation changes.

### 8.5 Submission reports

#### `POST /submissions/{id}/reports/` — Owner: BE
Auth: verified user. Rate limit: 20/hour by default per user. Only approved submissions on approved plants can be reported.

Request: `{ "reason": "Free-text reason, up to 1000 characters." }`

Each distinct verified user contributes one report, regardless of reputation. The `weight` response field snapshots reporter reputation (minimum `1`) for moderation-queue priority only; it does not affect hiding. The first open report returns `201` with `{ "id", "status", "weight", "created_at" }`. Repeating an open report by the same user returns `200` with the existing report. The number of open reports is compared with `REPORT_HIDE_THRESHOLD` (default `3`); reaching it hides the submission until a moderator restores or removes it. Generic flags on plants/users and flag-reason enums are unimplemented.

#### `POST /moderation/reports/{id}/dismiss/` — Owner: BE
Auth: user with moderation access. Dismisses an open report and returns `{ "id", "status", "resolved_at" }`. Removing a reported submission also resolves its open reports.

### 8.6 Reviewer access and other moderation features

#### `PATCH /users/{id}/reviewer-status/` — Owner: BE
Auth: user with moderation access. Request: `{ "disabled": true }`. Response: `{ "reviewer_disabled": true }`.

This toggles metric-based review access; it does not grant a distinct reviewer role. Role changes are managed through Django admin, not an API.

User suspension, unsuspension, appeals, generic flag resolution, and `/moderation/users/{id}/roles/` are unimplemented.

### 8.7 Reputation

The backend exposes `reputation` as an integer and it may be negative. Values are configured in backend settings. By default, approved submissions add 10, removed submissions reverse the associated approval reputation, approved/rejected plant edits add/subtract 5, and completed moderator decisions add 2 to the moderator. Submission-report reputation snapshots prioritize the moderator queue but do not change the report count used for hiding.

Metric-based moderation access defaults to reputation at least 100, at least 20 decided submissions, and a declined-submission percentage below 15. There is no automatic `trusted` role promotion or `TRUST_THRESHOLD`.

### 8.8 Notifications

Notifications are stored per user and read through `GET /notifications/`; users can mark them read or dismiss them (see 6.6). A moderator decision on a submission creates a `system` notification for its contributor, with the plant name and decision in the title/body and `submission_id`, `plant_id`, and `decision` in `data`. Notifications expire after `NOTIFICATION_TTL_DAYS` and are removed by `python manage.py purge_notifications`. Push-token registration exists, but actual push delivery is still a separate step. Bloom and hay-fever alerts are generated by `python manage.py send_alerts` from each user's saved alert location and preferences (6.4, 6.6).

### 8.9 Moderation audit log

Every moderation action is appended to an immutable database table. Logged actions include submission takedowns, plant-edit decisions, report dismissals, and reviewer-access changes. Each entry records the actor, action, target type and ID, the affected user, optional linked submission/plant-edit/report/review, a comment, action-specific details, and when it happened.

Actions: `submission_removed`, `plant_edit_approved`, `plant_edit_changes_requested`, `plant_edit_rejected`, `report_dismissed`, `reviewer_disabled`, `reviewer_enabled`.

Target types: `submission`, `plant_edit`, `submission_report`, `user`, `review`.

#### `GET /moderation/logs/?action=&target_type=&target_id=&cursor=&limit=` — Owner: BE
Auth: user with moderation access. Newest first, cursor-paginated. All filters are optional.

Response `200`:
```json
{
  "next": null,
  "previous": null,
  "results": [
    {
      "id": "...",
      "actor": { "id": "...", "display_name": "Mod" },
      "action": "submission_removed",
      "target_type": "submission",
      "target_id": "...",
      "target_user": { "id": "...", "display_name": "Jane" },
      "submission_id": "...",
      "plant_edit_id": null,
      "report_id": null,
      "review_id": "...",
      "comment": "Confirmed by report.",
      "details": {
        "decision": "remove",
        "previous_status": "approved",
        "new_status": "removed"
      },
      "created_at": "2026-12-04T21:30:00Z"
    }
  ]
}
```

### 8.10 App feedback

Lets people tell the team what they like or dislike, report bugs and suggest ideas. Built for audience feedback during the presentation, where most people use the app in Expo Go without an account.

Server settings (environment variables):

| Setting | Default | Meaning |
|---|---|---|
| `FEEDBACK_ENABLED` | `true` | `false` closes feedback: `POST /feedback/` returns `403 { "detail": "Feedback is closed." }` |
| `FEEDBACK_ALLOW_ANONYMOUS` | `false` | `true` lets people send feedback without logging in. **Demo only: keep `false` for a public launch** |
| `FEEDBACK_EVENT_TAG` | empty | Stored on every new entry (e.g. `demo-2026-12`) so presentation feedback can be filtered later |

#### `POST /feedback/` — Owner: BE
Auth: any logged-in user (email verification not required). While `FEEDBACK_ALLOW_ANONYMOUS` is on, no account is needed; a valid bearer token still links the entry to the user. An expired token returns `401` as on every endpoint, so refresh it or send the request without one. Rate limits are in 2.6.

Request:
```json
{
  "kind": "like",
  "rating": 5,
  "area": "map",
  "message": "Love seeing what is blooming near me.",
  "device_id": "3b2f6a8e-1c4d-4f7a-9e2b-5d8c0a1f6e34",
  "platform": "ios",
  "app_version": "1.0.0"
}
```

| Field | Required | Rules |
|---|---|---|
| `kind` | yes | `like`, `dislike`, `bug`, `idea`, `other` |
| `rating` | no | Whole number 1–5, or `null` |
| `area` | no | Part of the app: `general` (default), `map`, `search`, `plant_details`, `submit`, `seasons`, `alerts`, `profile`, `account`, `review`, `other` |
| `message` | no | Up to `FEEDBACK_MESSAGE_MAX` characters; surrounding spaces are trimmed |
| `device_id` | no | UUID the app creates once and keeps on the device (not the push token). Used to rate-limit people who are not logged in |
| `platform` | no | `ios`, `android`, `web` |
| `app_version` | no | Up to 40 characters |

Either a non-empty `message` or a `rating` is required; otherwise `400 { "message": ["Write a comment or give a rating."] }`.

Response `201`:
```json
{ "id": "6f0c1b9e-2d3a-4b5c-8e7f-9a0b1c2d3e4f", "created_at": "2026-12-16T09:30:00Z" }
```

Feedback is never shown back through the public API. If the user later deletes their account, their feedback stays without the link to them.

#### `GET /feedback/summary/?event=<tag>&limit=<n>` — Owner: BE
Auth: staff (`is_staff`, the same people who can open Django admin). For showing results during or after the presentation.

- `event`: entries with this tag. Defaults to the current `FEEDBACK_EVENT_TAG`, or every entry if that is empty; `all` always means every entry.
- `limit`: how many of the newest entries to include in `latest`, 0–50, default 10.
- Entries the team has marked as spam are left out.

Response `200`:
```json
{
  "event": "demo-2026-12",
  "total": 42,
  "rating_count": 30,
  "average_rating": 4.3,
  "by_kind": { "like": 20, "dislike": 5, "bug": 3, "idea": 10, "other": 4 },
  "by_area": { "general": 12, "map": 15, "search": 2, "plant_details": 4, "submit": 5, "seasons": 3, "alerts": 1, "profile": 0, "account": 0, "review": 0, "other": 0 },
  "latest": [
    { "id": "...", "kind": "idea", "rating": 4, "area": "map", "message": "Filter by colour?", "created_at": "2026-12-16T09:31:00Z" }
  ]
}
```
`event` is `null` when every entry is counted. `average_rating` has two decimal places and is `null` when no entry has a rating. `by_kind` and `by_area` list every value, including zeros.

**Reading and exporting (team only, no API).** Django admin → Feedback lists every entry with filters (kind, rating, area, event, status, date) and search. The team can set `status` (`new`, `reviewed`, `actioned`, `spam`) and a private `staff_note`, and download the selected entries as CSV. `python manage.py export_feedback [--format csv|json] [--event <tag>] [--since YYYY-MM-DD] [--include-spam] [--output <file>]` exports the same columns; it includes the user ID but never the email address.

---

## 9. Testing Contract (Category 9)

- There is no `POST /dev/seed/` fixture endpoint. Local development data is created with `python manage.py seed_demo`; it creates a demo moderator and contributor and is guarded against non-debug and Supabase use unless forced.
- Backend CI runs Django tests and validates the OpenAPI schema. Frontend CI is maintained outside this repository.
- Example responses in this file are the source for FE mock data. FE mocks live in `/mocks` and must match this file.

---

## 10. Shared Constants

```
PASSWORD_MIN_LENGTH:        8
DISPLAY_NAME_MAX:           50
PLANT_NAME_MIN:             2
PLANT_NAME_MAX:             80
BOTANICAL_NAME_MAX:         120
DESCRIPTION_MIN:            0
DESCRIPTION_MAX:            2000
MEDIA_PER_SUBMISSION_MIN:   1
MEDIA_PER_SUBMISSION_MAX:   1
BLOOM_WINDOWS_MIN:          1
BLOOM_WINDOWS_MAX:          1
SPECIMEN_RADIUS_M:          20 (metres)
OBSERVED_AT_FUTURE_LEEWAY:  10 minutes
MAX_UPLOAD_BYTES:           10485760
REQUIRED_APPROVALS:         not applicable (submissions publish immediately)
REPORT_HIDE_THRESHOLD:      3 (open report count)
TRUST_THRESHOLD:            not applicable (no automatic trusted-role promotion)
ACCESS_TOKEN_TTL:           15m
REFRESH_TOKEN_TTL:          30d
PUBLIC_LOCATION_PRECISION:  exact coordinates
MAP_CLUSTER_ZOOM:           client-side (the app clusters pins)
MAP_MAX_POINTS:             500 specimens
SPECIMEN_EXTERNAL_LIMIT:    20
PAGE_SIZE_DEFAULT:          20
PAGE_SIZE_MAX:              50
NOTIFICATION_TTL_DAYS:      7
NOTIFICATION_TITLE_MAX:     120
ALERT_RADIUS_KM_DEFAULT:    50
ALERT_RADIUS_KM_MAX:        500
BLOOM_ALERT_COOLDOWN_DAYS:  7
FEEDBACK_MESSAGE_MAX:       2000
FEEDBACK_RATING_MIN:        1
FEEDBACK_RATING_MAX:        5
```

Frontend must import these from `shared/constants.ts`, generated from this section. Do not hard-code them in screens.

---

## 11. Open Questions

None currently. Hay-fever alerts use the plant's curated `allergen_level` rather than an external pollen provider; a provider can be added later without changing the notification shapes.

---

## 12. Changelog

| Version | Date | Change |
|---|---|---|
| 0.1.0 | 2026-11-30 | Initial contract for categories 2–9. |
| 0.2.0 | 2026-12-02 | Align contract with current backend behavior; mark deferred features; retain UUID API IDs, cursor pagination, and selected implementation changes. |
| 0.2.1 | 2026-12-04 | Document plant aggregation: new-plant submissions reuse the earliest sighting's plant when names match and coordinates are within 0.0001 degrees. |
| 0.3.0 | 2026-12-04 | Group matching photos into the earliest existing submission; add submission `photos`, `grouped`, and `message` response fields. |
| 0.4.0 | 2026-12-04 | Weighted submission reports, `hidden` submission status, and manual moderator restore/remove decisions. |
| 0.4.1 | 2026-12-04 | Submission reports count equally toward hiding; reporter reputation remains a queue-priority signal. |
| 0.4.2 | 2026-12-04 | Add the moderation audit log table and read-only `GET /moderation/logs/` endpoint. |
| 0.5.0 | 2026-12-06 | Add push-device registration and short-lived notification list/read/dismiss endpoints. |
| 0.6.0 | 2026-12-07 | Document optional GDD/Utah-chill thermal-time bloom predictions, lazy caching, and historical fallback. |
| 0.6.1 | 2026-12-07 | Add plant `submission_count`/`contributor_count` and per-sighting `contributor_count` to plant detail, submission detail, and gallery entries. |
| 0.6.2 | 2026-12-07 | Additive: plant `family`, `growth_habit`, `flowering_months` (5.1, 7.1); `photo_credit` on submissions and gallery entries, `hero_photo_credit` on plant detail; new 5.4 on imported data and required credits. |
| 0.6.3 | 2026-12-07 | Allow `email` to be updated through `PATCH /users/me/` so the profile settings screen can change the account address. |
| 0.7.0 | 2026-12-08 | Add personal tracked plants: `POST`/`DELETE /plants/{id}/track/`, `GET /plants/tracked/`, the `tracked` filter on the plant list and search, and `is_tracked` on plant responses (7.4). |
| 0.7.1 | 2026-12-08 | Additive: a moderator decision on a submission notifies its contributor (8.8). |
| 0.8.0 | 2026-12-08 | **Breaking.** Specimens (physical plants): every submission is its own record, linked to a specimen within `SPECIMEN_RADIUS_M` (20 m) instead of being merged into an earlier submission (4.3). New optional `specimen_id` and `observed_at` on create; `lat`/`lng` optional with `specimen_id`; `specimen_id` and `observed_at` on submission responses. Map pins are now one per specimen with a new shape (7.2); new `GET /specimens/{id}/` (7.5). Imported sightings move out of submissions into external sightings (5.4): `photo_credit` is removed from submission and gallery shapes, submission counts exclude imports, the plant hero falls back to an imported photo. `PLANT_MATCH_DEGREES` replaced by `SPECIMEN_RADIUS_M`. |
| 0.9.0 | 2026-12-08 | Add location/preference-based bloom and hay-fever alerts: `GET/PATCH/PUT /alerts/preferences/`, `plant.allergen_level`, and `python manage.py send_alerts` (6.4, 6.6, 8.8). |
| 0.10.0 | 2026-12-16 | Add app feedback: `POST /feedback/` (anonymous only while `FEEDBACK_ALLOW_ANONYMOUS` is on, for presentations), staff-only `GET /feedback/summary/`, admin triage and `export_feedback` (2.4, 2.6, 8.10, 10). |
