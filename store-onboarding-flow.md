# Store onboarding: backend flow and API reference

What happens in the backend when a store owner registers a store and uploads its information, with every API involved and where its code lives.

## Overview

Registering a store takes one write call, `POST /api/auth/register`, followed by a setup phase on `/api/store/*` that ends when the owner confirms the policy values. The store is created with status `setup` and becomes `active` only at that confirmation; until then the chat widget does not work.

The register page is a six-step wizard in [RegisterFlow.tsx](frontend/app/register/RegisterFlow.tsx). The steps map to the backend like this:

| Wizard step | What the owner enters | Backend call |
| --- | --- | --- |
| 1. Account | Name, email, password | None. Checked in the browser only. |
| 2. Store | Store name, website, currency | None. Checked in the browser only. |
| 3. Order system | Support API address and key | `POST /api/auth/register` with all fields from steps 1 to 3 |
| 4. Documents | Policy PDFs (optional) | `GET`, `POST`, `DELETE /api/store/documents` |
| 5. Policy values | Reviews suggested values, edits, confirms | `POST /api/store/policy/suggest`, `GET /api/store`, `PUT /api/store/policy` |
| 6. Chat button | Copies the widget snippet and identity secret | None. Shows the response of the confirm call. |

Three facts shape everything below:

- **The browser never calls FastAPI directly.** Next.js rewrites every `/api/*` request to the backend ([next.config.ts](frontend/next.config.ts)), so the session cookie stays on the frontend origin. The forward timeout is raised to 120 s because reading documents is slow.
- **Everything is synchronous.** There is no queue or background worker. Each upload, its embedding call and the model read finish inside their own request.
- **The tenant always comes from the session.** After registration every call depends on `require_session` ([sessions.py:53](backend/app/auth/sessions.py#L53)), which reads the tenant id from the session row and never from the request.

```mermaid
flowchart LR
    W["Register wizard<br/>RegisterFlow.tsx"] --> N["Next.js rewrite<br/>/api/* to backend, 120 s timeout"]
    N --> F["FastAPI backend<br/>auth.py and stores.py"]
    F -- "at register:<br/>POST {apiBaseUrl}/verify" --> S["Store support API"]
    F -- "at upload: embed passages<br/>at policy/suggest: one call per PDF" --> G["Gemini models"]
    F -- "on every call" --> P[("Postgres<br/>tenants, operators, sessions,<br/>documents, document_passages,<br/>activity_log")]
```

## APIs involved

Ten backend endpoints serve the wizard, listed in the order they are first called.

| # | Method and path | Called when | Session needed | Success | Handler |
| --- | --- | --- | --- | --- | --- |
| 1 | `GET /api/auth/me` | Register page loads, to resume a half-finished setup | Yes (401 means a new visitor) | 200 | [auth.py:186](backend/app/api/auth.py#L186) `me` |
| 2 | `POST /api/auth/register` | End of step 3 | No. It creates the session. | 201 | [auth.py:94](backend/app/api/auth.py#L94) `register` |
| 3 | `GET /api/store/documents` | Step 4 opens | Yes | 200 | [stores.py:78](backend/app/api/stores.py#L78) `list_documents` |
| 4 | `POST /api/store/documents` | Once per PDF chosen in step 4 | Yes | 201 | [stores.py:90](backend/app/api/stores.py#L90) `upload_document` |
| 5 | `DELETE /api/store/documents/{document_id}` | Owner removes a PDF | Yes | 204 | [stores.py:126](backend/app/api/stores.py#L126) `delete_document` |
| 6 | `GET /api/store/documents/{document_id}/file` | Owner clicks a document's download link | Yes | 200, PDF bytes | [stores.py:141](backend/app/api/stores.py#L141) `download_document` |
| 7 | `POST /api/store/policy/suggest` | Continue from step 4, only if at least one document exists | Yes | 200 | [stores.py:160](backend/app/api/stores.py#L160) `suggest` |
| 8 | `GET /api/store` | Continue from step 4, always | Yes | 200 | [stores.py:28](backend/app/api/stores.py#L28) `read_store` |
| 9 | `PUT /api/store/policy` | Confirm in step 5 | Yes | 200 | [stores.py:186](backend/app/api/stores.py#L186) `confirm_policy` |
| 10 | `POST /api/auth/logout` | "Log out and finish later" in steps 4 and 5 | No | 204 | [auth.py:180](backend/app/api/auth.py#L180) `logout` |

The frontend wrappers for all ten live in [api.ts:337](frontend/lib/api.ts#L337) (`authApi`) and [api.ts:350](frontend/lib/api.ts#L350) (`storeApi`).

### Outbound calls the backend makes

| Call | Made by | Purpose | Code |
| --- | --- | --- | --- |
| `POST {apiBaseUrl}/verify` on the store's own support API, bearer key, 8 s timeout | `POST /api/auth/register` | Proves the address and key work before anything is saved | [auth.py:59](backend/app/api/auth.py#L59) `test_connection`, [support_api.py:101](backend/app/connectors/support_api.py#L101) `verify_customer` |
| Gemini `embed_content`, one per 50 passages, 15 s timeout | `POST /api/store/documents` | Turns each passage into a vector for search by meaning. A failure does not fail the upload. | [embeddings.py:39](backend/app/documents/embeddings.py#L39) `GeminiEmbedder.embed` |
| Gemini `generate_content`, one per document, 40 s timeout | `POST /api/store/policy/suggest` | Reads each PDF's text and returns policy values as JSON | [policy_extraction.py:184](backend/app/documents/policy_extraction.py#L184) `_ask_model`, [model.py:37](backend/app/agent/model.py#L37) `GeminiModel.generate` |

### Error shape

Every failure returns `{"error": {"code", "message", "field"?}}` ([errors.py:4](backend/app/errors.py#L4), handlers in [main.py:28](backend/app/main.py#L28) and [main.py:33](backend/app/main.py#L33)). The wizard uses `field` to jump back to the step that owns the bad input.

### Same data, changed later from Settings

Four more endpoints edit what registration created, but the wizard never calls them: `PATCH /api/store` ([stores.py:39](backend/app/api/stores.py#L39)), `PUT /api/store/connection` ([stores.py:56](backend/app/api/stores.py#L56)), `POST /api/store/identity-secret` ([stores.py:210](backend/app/api/stores.py#L210)) and `POST /api/auth/login` ([auth.py:152](backend/app/api/auth.py#L152)).

## Step-by-step flow

The calls below run in this order for an owner who completes setup in one sitting.

### 1. Page load: `GET /api/auth/me`

The wizard asks whether a session already exists. A 401 starts a new visitor at step 1. A session whose store is `active` redirects to the dashboard. A session whose store is still `setup` resumes at step 4, because steps 1 to 3 are already saved.

### 2. Register: `POST /api/auth/register`

Request body: `name`, `email`, `password`, `storeName`, `website`, `currency`, `apiBaseUrl`, `apiKey`. The handler ([auth.py:95](backend/app/api/auth.py#L95)) runs these in order and stops at the first failure:

1. **Shape check.** Pydantic enforces the maximum lengths on the `Register` model ([auth.py:83](backend/app/api/auth.py#L83)).
2. **Field cleaning.** `clean_email` lowercases and pattern-checks the email. `check_password` requires 8 to 200 characters. `clean_store_details` ([auth.py:42](backend/app/api/auth.py#L42)) requires a 1 to 80 character store name, reduces the website to its origin (`scheme://host[:port]`, via `origin_of` in [chat.py:243](backend/app/api/chat.py#L243)), and requires one of eight currencies.
3. **Duplicate check.** An existing operator with this email returns 409 `email_taken`.
4. **Connection test.** `test_connection` ([auth.py:59](backend/app/api/auth.py#L59)) first runs `check_store_url` ([support_api.py:19](backend/app/connectors/support_api.py#L19)), which requires https and rejects hosts that resolve to non-public IP addresses unless `allow_private_store_urls` is set. It then sends one real request, `POST {apiBaseUrl}/verify`, with a dummy email and order id. A 401 or 403 is reported against `apiKey`; any other failure against `apiBaseUrl`. A normal "not verified" reply counts as success.
5. **One transaction, three inserts** (`tx` in [core.py:51](backend/app/db/core.py#L51)):
    - `tenants` row: new `public_id` (`st_` plus a random token), name, currency, allowed origin, API address, the API key encrypted with AES-256-GCM, and a freshly generated identity secret, also encrypted ([secrets.py:12](backend/app/tenants/secrets.py#L12)). Status defaults to `setup`.
    - `operators` row: name, email, argon2id password hash ([passwords.py:12](backend/app/auth/passwords.py#L12)).
    - `sessions` row: the SHA-256 of a random cookie value, valid 7 days ([sessions.py:31](backend/app/auth/sessions.py#L31)).
6. **Cookie and reply.** The response sets the `agentx_session` cookie (HttpOnly, SameSite=Lax) and returns 201 with `{operator: {name, email}, store: {name, status: "setup", publicId}}`.

A unique-key collision inside the transaction (two registrations racing on one email) rolls everything back and also returns 409 `email_taken`.

### 3. Documents step opens: `GET /api/store/documents`

Returns the store's documents and the limits the UI enforces before uploading: 10 documents, 5 MB each, 50 pages each ([pdf.py:10](backend/app/documents/pdf.py#L10)).

### 4. Each upload: `POST /api/store/documents`

The browser sends one multipart request per file, field name `file`, one after another ([DocumentsManager.tsx:56](frontend/components/DocumentsManager.tsx#L56)). The handler ([stores.py:91](backend/app/api/stores.py#L91)):

1. Rejects the upload with 422 `too_many_documents` if the store already holds 10.
2. Reads at most 5 MB plus one byte, so an oversized file is detected without buffering it all.
3. Extracts the text of every page and validates the file (`pdf.extract_pages`).
4. Reduces the file name to its last path segment, capped at 120 characters.
5. Splits the page text into passages (`pdf.split_passages`).
6. Embeds the passages (`embed_passages`).
7. Saves the file, its passages and their embeddings in one transaction (`documents_db.add_document`).
8. Writes a `document_upload` row to `activity_log`.
9. Returns 201 with `{id, fileName, sizeBytes, pageCount, uploadedAt}`.

Removing a file calls `DELETE /api/store/documents/{document_id}`. It deletes the `documents` row, the passages follow by cascade, and a `document_delete` row is logged.

### 5. Continue to policy: `POST /api/store/policy/suggest`, then `GET /api/store`

With at least one document, the wizard first calls `suggest`. The handler ([stores.py:161](backend/app/api/stores.py#L161)) runs `suggest_policy`, saves the result to `tenants.policy_suggestions`, and returns `{suggestions: {generatedAt, note, fields}}`. The policy itself is not touched. A failure here is not fatal: the wizard shows a warning and opens an empty form.

With no documents this call is skipped.

Either way the wizard then calls `GET /api/store` for the form's options. The reply ([serialize.py:108](backend/app/api/serialize.py#L108)) carries name, website, currency, status, `publicId`, `apiBaseUrl`, `widgetSnippet`, `policy`, `policySources`, `suggestions`, and the allowed refund reasons and currencies.

### 6. Confirm: `PUT /api/store/policy`

This is the only place policy values are written. The handler ([stores.py:187](backend/app/api/stores.py#L187)):

1. Validates the body against the strict `Policy` model ([values.py:61](backend/app/policy/values.py#L61)): no extra keys, no type coercion. A bad value returns 422 `invalid_policy` with the path of the field.
2. Works out where each value came from (`policy_sources`, [stores.py:168](backend/app/api/stores.py#L168)): `document` if it equals the stored suggestion, `corrected` if the owner changed a suggested value, `manual` if nothing was suggested.
3. Writes `policy`, `policy_sources` and `status = 'active'` in one transaction that locks the tenant row ([tenants.py:76](backend/app/db/tenants.py#L76)).
4. Logs `policy_confirmed`.
5. Returns `{store, identitySecret?}`. The decrypted identity secret is included only when this call moved the store from `setup` to `active`, so it is shown once.

### 7. Chat button step

No call. The page shows `store.widgetSnippet` (built in [serialize.py:101](backend/app/api/serialize.py#L101)) and the identity secret from the confirm response.

## What happens to an uploaded document

An uploaded PDF goes through two separate pipelines: indexing at upload time, and a model read later that only produces suggestions.

### At upload: text extraction, embedding and indexing

`pdf.extract_pages` ([pdf.py:18](backend/app/documents/pdf.py#L18)) rejects a file with a 422 and one of these codes:

| Code | Condition |
| --- | --- |
| `too_large` | More than 5 MB |
| `not_pdf` | First bytes are not `%PDF-`, the file is password-protected, pypdf cannot parse it, or it has no pages |
| `too_many_pages` | More than 50 pages |
| `scanned_pdf` | Fewer than max(100, 20 × pages) non-space characters of text, which means the pages are images |

The file type is judged from its first bytes, never from its name. Text comes from pypdf, one string per page, with runs of whitespace collapsed.

`pdf.split_passages` ([pdf.py:50](backend/app/documents/pdf.py#L50)) cuts each page into passages of about 300 words. A passage never crosses a page, and a final piece under 60 words is merged into the one before it. Every passage after the first on its page also starts with the last 50 words of the one before it, so a sentence cut at a boundary is whole in one of the two. The number of repeated words is stored in `overlap_words`.

`embed_passages` ([embeddings.py:83](backend/app/documents/embeddings.py#L83)) sends the passage texts to the embedding model (`gemini-embedding-001`) and gets back one vector of 768 numbers per passage. If the service is unavailable the upload continues without vectors, the activity log records `embedded: false`, and `python -m scripts.embed_passages` fills them in later.

`documents_db.add_document` ([documents.py:30](backend/app/db/documents.py#L30)) then runs one transaction:

1. Locks the tenant row with `SELECT ... FOR UPDATE`, so two simultaneous uploads cannot both pass the 10-document limit.
2. Counts the documents again under the lock.
3. Inserts the `documents` row, including the raw PDF bytes in a `BYTEA` column.
4. Inserts every passage into `document_passages` as `(tenant_id, document_id, page, position, text, overlap_words, embedding)`.

Postgres fills the `search` column itself: it is a generated `tsvector` with a GIN index. The `embedding` column is a pgvector `vector(768)` ([schema.sql](backend/db/schema.sql)).

Customer chat later finds passages with hybrid search ([search.py](backend/app/documents/search.py)): a full-text search by words and a nearest-vector search by meaning, merged by reciprocal rank fusion. Passages under a similarity of 0.6 are dropped from the search by meaning, so a question the documents do not cover can still find nothing. If the query cannot be embedded, the full-text result is used alone.

### At "Continue": the model reads each document

`suggest_policy` ([policy_extraction.py:254](backend/app/documents/policy_extraction.py#L254)) handles the store's documents one after another:

1. **Rebuild the pages.** `document_pages` in [documents.py](backend/app/db/documents.py) joins the stored passages back into page text, leaving out each passage's overlap words. The PDF is not parsed again.
2. **One model call per document.** `_ask_model` ([policy_extraction.py:184](backend/app/documents/policy_extraction.py#L184)) sends the page text with fixed instructions and a JSON schema. For each of seven fields the model must answer `found`, and if found, a `value`, an exact `quote` and a `page`.
3. **Check the value.** `valid_field_value` ([values.py:73](backend/app/policy/values.py#L73)) applies the same range and type rules as the form.
4. **Check the quote.** `locate_quote` ([policy_extraction.py:206](backend/app/documents/policy_extraction.py#L206)) compares letters and digits only and requires at least 12 of them. A quote found on a different page is kept with the true page number. A quote found nowhere discards the suggestion, which is how invented values are filtered out.
5. **Merge across documents.** `merge` ([policy_extraction.py:237](backend/app/documents/policy_extraction.py#L237)) gives each field one status: `found` when the documents that state it agree, `conflict` with every option listed when they disagree, or `not_found`.

The seven fields are `refund.enabled`, `refund.windowDays`, `refund.approvalAbove`, `refund.reasons`, `cancel.enabled`, `addressChange.enabled` and `undelivered.handoffAfterDaysShipped` ([policy_extraction.py:41](backend/app/documents/policy_extraction.py#L41)).

If the model is unavailable, the document is retried once after 5 seconds. A second failure stops the loop, keeps what earlier documents produced, and sets `note` to say how many documents were not read.

Timing: each model call is capped at 40 seconds ([model.py:8](backend/app/agent/model.py#L8)) and documents are read in sequence, while the Next.js forward timeout for the whole request is 120 seconds ([next.config.ts](frontend/next.config.ts)). This endpoint also does not count against the per-store model call cap, which only the chat agent loop checks ([loop.py:143](backend/app/agent/loop.py#L143)).

## Data written at each step

Onboarding writes to six tables, all defined in [schema.sql](backend/db/schema.sql). Every row carries the store's `tenant_id`.

| Call | Table | What is written |
| --- | --- | --- |
| `POST /api/auth/register` | `tenants` | New row: `public_id`, `name`, `currency`, `allowed_origin`, `api_base_url`, `api_key_encrypted`, `identity_secret_encrypted`; `status` defaults to `setup` |
| `POST /api/auth/register` | `operators` | New row: `name`, `email`, `password_hash`. One operator per tenant, one tenant per email. |
| `POST /api/auth/register` | `sessions` | New row keyed by the SHA-256 of the cookie value, `expires_at` 7 days ahead |
| `POST /api/store/documents` | `documents` | New row: `file_name`, `size_bytes`, `page_count`, `content` (the PDF bytes) |
| `POST /api/store/documents` | `document_passages` | One row per passage: `page`, `position`, `text`, `overlap_words`, `embedding`; `search` is generated |
| `POST /api/store/documents` | `activity_log` | `tool = document_upload` with the file name and page count |
| `DELETE /api/store/documents/{document_id}` | `documents`, `document_passages` | Row deleted; passages removed by `ON DELETE CASCADE` |
| `DELETE /api/store/documents/{document_id}` | `activity_log` | `tool = document_delete` |
| `POST /api/store/policy/suggest` | `tenants` | `policy_suggestions` replaced with the new result |
| `PUT /api/store/policy` | `tenants` | `policy`, `policy_sources`, and `status` set to `active` |
| `PUT /api/store/policy` | `activity_log` | `tool = policy_confirmed` with the confirmed values |
| `POST /api/auth/logout` | `sessions` | Row deleted |

Two secrets are stored per store, both encrypted with the server's `secret_key`: the support API key, which is never returned by any endpoint, and the identity secret, which is returned once by the first policy confirmation.

## Code reference

Reading the files in this order follows a request from the browser to the database.

| Order | File | What to read | Key lines |
| --- | --- | --- | --- |
| 1 | [RegisterFlow.tsx](frontend/app/register/RegisterFlow.tsx) | The six steps and when each call fires | `register` 140, `toPolicy` 182, `confirmPolicy` 218 |
| 2 | [api.ts](frontend/lib/api.ts) | Client wrappers and the shared `request` helper | `authApi` 337, `storeApi` 350 |
| 3 | [next.config.ts](frontend/next.config.ts) | The `/api/*` rewrite to the backend and the 120 s timeout | `rewrites` |
| 4 | [main.py](backend/app/main.py) | App creation, router registration, error handlers | routers 24, handlers 28 and 33 |
| 5 | [api/auth.py](backend/app/api/auth.py) | Registration and its validation helpers | `clean_store_details` 42, `test_connection` 59, `register` 95 |
| 6 | [connectors/support_api.py](backend/app/connectors/support_api.py) | URL safety check and the test call to the store | `check_store_url` 19, `verify_customer` 101, `_call` 144 |
| 7 | [tenants/secrets.py](backend/app/tenants/secrets.py) | Encryption, public id, identity secret | `encrypt` 12, `new_public_id` 23, `new_identity_secret` 27 |
| 8 | [auth/passwords.py](backend/app/auth/passwords.py) | argon2id hashing | `hash_password` 12 |
| 9 | [auth/sessions.py](backend/app/auth/sessions.py) | Cookie creation and the `require_session` dependency | `start_session` 31, `require_session` 53 |
| 10 | [db/tenants.py](backend/app/db/tenants.py) | SQL for tenants, operators, sessions | `create_tenant` 12, `save_policy_suggestions` 72, `confirm_policy` 76, `create_operator` 92, `create_session` 121 |
| 11 | [api/stores.py](backend/app/api/stores.py) | Documents, suggestions, policy confirmation | `upload_document` 91, `suggest` 161, `policy_sources` 168, `confirm_policy` 187 |
| 12 | [documents/pdf.py](backend/app/documents/pdf.py) | Limits, text extraction, passage splitting with overlap | `extract_pages`, `split_passages` |
| 12a | [documents/embeddings.py](backend/app/documents/embeddings.py) | The embedding client and its two helpers | `GeminiEmbedder.embed`, `embed_passages`, `embed_query` |
| 12b | [documents/search.py](backend/app/documents/search.py) | Hybrid search and the rank merge | `search`, `merge` |
| 13 | [db/documents.py](backend/app/db/documents.py) | SQL for documents, passages and both searches | `add_document`, `document_pages`, `search_by_words`, `search_by_meaning` |
| 14 | [documents/policy_extraction.py](backend/app/documents/policy_extraction.py) | Model read, the two checks, the merge | `FIELDS` 41, `read_document` 143, `locate_quote` 206, `merge` 237, `suggest_policy` 254 |
| 15 | [agent/model.py](backend/app/agent/model.py) | The Gemini client behind `get_model` | `GeminiModel.generate` 37, `get_model` 80 |
| 16 | [policy/values.py](backend/app/policy/values.py) | The `Policy` model and per-field rules | `FIELD_KEYS` 16, `Policy` 61, `valid_field_value` 73 |
| 17 | [api/serialize.py](backend/app/api/serialize.py) | Response shapes | `widget_snippet` 101, `store` 108, `me` 129 |
| 18 | [db/log.py](backend/app/db/log.py) | Activity log writes | `log_activity` 11 |
| 19 | [schema.sql](backend/db/schema.sql) | Table definitions | `tenants` 7, `operators` 24, `sessions` 33, `documents` 107, `document_passages` 117, `activity_log` 137 |

Tests that exercise this flow: [test_auth.py](backend/tests/test_auth.py) for registration and sessions, [test_documents.py](backend/tests/test_documents.py) for uploads and suggestions.
