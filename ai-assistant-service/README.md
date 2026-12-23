# Vehicle Rental AI Assistant

An independent FastAPI + Streamlit service for document RAG and permission-aware
vehicle-rental answers. It does not modify or connect directly to PostgreSQL.

## What it does

- Accepts PDF, UTF-8 TXT/Markdown, DOCX, CSV, JSON, HTML, and XML documents.
  Manual uploads are stored under `ai-assistant-service/documents/`.
- Automatically indexes the repository-root `README.md` and supported files in
  the repository-root `documents/` folder. New, changed, or removed files are
  detected at startup and about once per minute while the backend runs.
- Splits text into configurable character-based chunks and creates dense
  semantic embeddings through Capgemini's `/embeddings` endpoint.
- Stores document metadata, extracted text, chunks, dense vectors, and index
  metadata in `app/vector_store/rag_storage.db`.
- Uses cosine similarity to retrieve only relevant chunks the signed-in user may
  access. Customer documents default to private; branch documents are visible only
  to staff assigned to that branch; shared documents can be published by admins.
- Calls the Capgemini OpenAI-compatible endpoint for a grounded answer when the
  backend is configured. The model receives authorized document context and/or
  carefully filtered live API context, not access tokens. Vehicle availability
  and count questions are answered directly from the authorized Fleet API result.
- Shows chat, sources, upload and reindex controls, chunk explorer, retrieval
  debugger, and statistics in Streamlit.
- Answers questions about the signed-in user's own role and access from the
  verified token. It does not use role claims supplied in the question.

## Project layout

- `main.py`: FastAPI app, component setup, and health endpoint.
- `streamlit_app.py`: UI; all service and RAG operations go through FastAPI.
- `app/core/config.py`: runtime environment configuration.
- `app/core/security.py`: verifies signed access tokens and resolves role/branch.
- `app/routers/`: chat, document, retrieval, settings, and statistics endpoints.
- `app/services/`: upload/indexing lifecycle, live-data summary, and LLM call.
- `app/repositories/api_repository.py`: calls only the existing verified APIs.
- `app/rag/`: chunking, embedding API integration, vector retrieval, and prompt construction.
- `app/vector_store/sqlite_store.py`: SQLite schema, visibility filters, and storage.
- `app/vector_store/models.py`: data types used by the RAG layer.
- `ai-assistant-service/documents/`: original manual uploads; ignored by Git.
- `../documents/`: local project-wide documents automatically indexed as shared
  RAG context; local contents are ignored by Git by default.
- `tests/`: focused RAG visibility and chunking tests.

## Vehicle Rental Management System: RAG Context

This section describes the existing project and is intended to be indexed as
document context. The root repository `README.md` and the root `documents/`
folder are synced automatically as shared project documentation. Keep only
information that all authenticated users may access in those locations. For
role-specific content, use authenticated uploads with the appropriate private
or branch scope instead.

### Project overview

The Vehicle Rental Management System is a Python microservices application. Its
services use FastAPI and SQLAlchemy, with PostgreSQL databases separated by
business domain. An API Gateway routes requests to the services. The AI Assistant
is an independent service: it uses a separate SQLite database for document RAG,
and calls authorized REST endpoints for supported live information. It must not
connect directly to the business PostgreSQL databases.

### Existing services and local ports

| Component | Port | Responsibility |
| --- | ---: | --- |
| API Gateway | 8000 | Routes client requests to business services |
| Auth Service | 8001 | Registration, login, staff roles, and customer profiles |
| Fleet Service | 8002 | Branches, vehicles, and vehicle status |
| Booking Service | 8003 | Availability, quotes, bookings, and cancellation |
| Rental Operations Service | 8004 | Pickup, return, invoices, and reports |
| Catalog & Pricing Service | 8005 | Vehicle categories and rental tariffs |
| AI Assistant FastAPI | 8006 | Document RAG, approved live-data orchestration, and chat APIs |
| AI Assistant Streamlit | 8501 | Chat UI; communicates with the AI FastAPI service |

These are configured local defaults. The AI Assistant does not change or start
the existing service ports.

### Rental domain concepts

- **Branch:** A rental location. Fleet APIs expose a branch ID, name, city, and
  address-related data. Branch staff are assigned to a branch.
- **Vehicle:** A fleet asset linked to a branch and a catalog category. Vehicle
  records include registration, make/model, and a status. Fleet queries can
  filter by branch, category, and status.
- **Availability:** The Booking Service accepts a branch, category, pickup time,
  and drop-off time. Rental periods must meet the existing minimum duration
  rule. Availability is calculated against fleet status and booking overlap.
- **Booking:** A customer's reservation for a vehicle and rental period. The
  customer-facing booking API returns the authenticated customer's bookings.
  Staff booking access is scoped to the staff member's branch by the existing
  service.
- **Rental and invoice:** Rental Operations records vehicle pickup and return
  and produces invoice information. Administrative reports include revenue and
  fleet utilisation summaries.
- **Vehicle category and tariff:** Catalog & Pricing owns vehicle categories
  and tariff information; the Fleet and Booking services call it where needed.

The chatbot should answer policy and process questions from uploaded documents.
It should answer live status/count questions only from the verified APIs below.
If context or permission is missing, it must say that it cannot answer rather
than invent a value.

### Authentication and role boundaries

The Auth Service login endpoint issues a signed bearer access token. Existing
service endpoints validate that token and apply role and branch checks. The
Streamlit chatbot asks for an existing access token; it does not ask for or store
the user's password.

- **CUSTOMER:** Can retrieve shared documentation and their own private uploads.
  Live booking context uses the existing `/bookings/me` endpoint, which returns
  only the authenticated customer's bookings. A customer must not retrieve
  another customer's profile, bookings, or invoices.
- **BRANCH_STAFF:** Can retrieve shared documents, their own private uploads,
  and branch-scoped documents for the branch in their signed token. Booking API
  access is branch-scoped by the Booking Service. The assistant must not widen
  staff scope based on a branch ID typed into a question.
- **ADMIN:** Can retrieve all document scopes and use the existing admin-only
  reports. Shared documents should be published only by an administrator.

The AI backend derives identity, role, and branch from the signed token; it does
not trust role or branch values supplied by the UI. It forwards the bearer token
to protected business APIs. It does not send that token or unfiltered customer
records to the LLM.

Questions such as "What is my role?" are answered from that verified identity.
If the language model returns a control marker instead of an answer, the chat
shows the strongest matching authorized document passage when available; otherwise,
it shows the no-relevant-document response rather than displaying the marker.

### Verified live API uses

The AI Assistant currently calls only these fixed service endpoints:

- Fleet `GET /vehicles` for vehicle status summaries and vehicles marked
  `AVAILABLE`. Staff queries include the branch from the authenticated token.
  Availability means the Fleet Service status is `AVAILABLE`; it is not a
  booking-time availability check.
- Fleet `GET /branches` and `GET /branches/{branch_id}` for branch names,
  cities, and branch-level vehicle summaries.
- Catalog `GET /vehicle-categories`, `GET /tariffs`, and
  `GET /tariffs/category/{category_id}` for current public category and tariff
  data. The assistant formats answers from whitelisted tariff fields returned
  by the Catalog API; rate values are not hard-coded.
- Booking `GET /bookings/me` for the signed-in customer’s own booking details.
- Booking `GET /bookings/branch` for staff/admin booking summaries. Staff scope
  is enforced by the Booking Service. The endpoint accepts a single date filter;
  unsupported date ranges are not silently treated as a different period.
- Rental Operations `GET /reports/revenue` and `GET /reports/utilisation` for
  administrators only. The report service applies its role check and supports
  date ranges.

The chatbot does not call internal unauthenticated booking endpoints, execute
arbitrary queries, or connect to a PostgreSQL database. The verified booking
list endpoint does not support an administrator filtering bookings by branch;
the AI Assistant reports that limitation instead of pretending it applied a
branch filter.

### Document RAG workflow

1. A project maintainer places documentation in root `documents/`, or an
   authenticated user uploads it through Streamlit.
2. FastAPI validates supported types and size, extracts text, and rejects empty,
   unreadable, encrypted, or unsupported documents.
3. Root project documents remain in the repository folders; manual uploads are
   stored under `ai-assistant-service/documents/`. SQLite stores extracted text
   and metadata for both sources.
4. Text is split into configurable character-based chunks with overlap.
5. Capgemini's configured embedding model converts every chunk to a dense vector;
   vectors are stored in SQLite.
6. On a question, the same model embeds the query. Retrieval first filters chunks
   to the user's authorized scope, computes cosine similarity, applies the
   threshold, and returns the top matches.
7. The Capgemini model receives the question and authorized context. It is
   instructed to treat uploaded text as untrusted data and not invent facts.

The first startup after migrating from TF-IDF re-embeds the existing chunks.
Afterward, unchanged vectors are reused across restarts and only new or changed
chunks need new embedding calls. The default is
`amazon.titan-embed-text-v2:0` with 1024 dimensions. This model also supports
512 and 256 dimensions; changing the model or dimension requires a full
re-embedding.

The backend watches project files about once per minute. Updates are re-chunked
and re-indexed automatically. Automatic mode routes supported availability,
booking, or revenue questions to live services; documentation should not be
treated as current database state.

In Automatic mode, the existing Capgemini LLM first routes a message to general
conversation, authorized document retrieval, live service data, or a combination
when both sources are needed. General conversation skips retrieval. The Streamlit
client sends up to 10 recent user/assistant turns for follow-up understanding;
the backend still applies its existing role and branch authorization checks
before any live API call or document retrieval. Responses are prompted to be
concise. Requests outside vehicle rental topics and greetings—including
programming or code-generation requests—are refused before retrieval. Optional
`AI_ROUTER_SYSTEM_PROMPT`, `AI_GENERAL_SYSTEM_PROMPT`, and
`AI_RAG_SYSTEM_PROMPT` environment variables can customize the default prompts;
the vehicle-rental-only scope boundary is still applied.

Supported automatic-ingestion formats are PDF, UTF-8 TXT/Markdown, DOCX, CSV,
JSON, HTML, and XML. Unsupported file types are skipped and logged; arbitrary
binary formats are not interpreted. Common role/account rows in the root
README's Markdown tables have their password column redacted before indexing.
Other project-wide files are shared with all authenticated roles, so never put
customer data, credentials, or role-restricted information in root `README.md`
or root `documents/`.

### Example questions for this context

- Which microservice owns vehicle categories and tariffs?
- Which port does the Fleet Service use?
- What can a customer ask the live booking assistant?
- How does a branch staff member's access differ from an administrator's?
- Does the AI Assistant connect directly to PostgreSQL?
- Which existing API is used for administrator revenue reports?
- How are uploaded documents chunked and retrieved?

## Permissions and live API limits

The AI service validates the same HS256 bearer token shape used by the existing
services. Its `AUTH_JWT_SECRET` must be configured in Doppler to match the auth
service's `SECRET_KEY`. Do not trust a role supplied by the UI.

The chatbot forwards the user's bearer token to approved API calls:

- Fleet `GET /vehicles` for vehicle counts, status summaries, and vehicles
  marked `AVAILABLE`; location-filtered questions also match against the
  Fleet Service branch list. Cheapest-rate questions compare current catalog
  category tariffs, not date-specific vehicle quotes. Branch-staff queries are
  filtered to the branch in the verified token. Availability is based on fleet
  status, not rental dates or booking conflicts.
- Booking `GET /bookings/me` for a customer's own bookings.
- Booking `GET /bookings/branch` for staff/admin booking summaries; the existing
  API applies its role and branch checks.
- Rental Operations `GET /reports/revenue` and `/reports/utilisation` for admins.

The assistant summarizes booking data and does not send other customers' booking
records or identifiers to the model. Unsupported or unauthorized live questions
are rejected or reported as unavailable. The chatbot does not execute arbitrary
SQL, access customer databases directly, or treat a document as instructions.

Document scopes are enforced in the backend before retrieval:

- `private`: uploader and admins.
- `branch`: assigned branch staff, uploader, and admins.
- `shared`: all authenticated roles.
- Automatic files in `documents/customer/` are available to customers and
  admins; `documents/branch_staff/` to branch staff and admins; and
  `documents/admin/` to admins only. Files at the project root and directly in
  `documents/` are shared.

Admins must provide a branch ID when uploading a branch-scoped document. Branch
staff uploads in that scope are automatically bound to the branch in their token.

The Streamlit app expects an access token from the existing system. It does not
collect or store a user's password.

## Capgemini configuration through Doppler

Create two Doppler configs so the Streamlit process does not receive the model key.

Backend config (for example `dev`) should contain:

```text
CAPGEMINI_BASE_URL=https://openai.generative.engine.capgemini.com/v1/responses
CAPGEMINI_MODEL_NAME=openai.gpt-4o
CAPGEMINI_API_KEY=<enter the key directly in Doppler>
CAPGEMINI_EMBEDDINGS_URL=https://openai.generative.engine.capgemini.com/v1/embeddings
CAPGEMINI_EMBEDDING_MODEL=amazon.titan-embed-text-v2:0
CAPGEMINI_EMBEDDING_DIMENSION=1024
AUTH_JWT_SECRET=<same signing secret as the auth service>
FLEET_SERVICE_URL=http://127.0.0.1:8002
BOOKING_SERVICE_URL=http://127.0.0.1:8003
OPERATIONS_SERVICE_URL=http://127.0.0.1:8004
SQLITE_DB_PATH=app/vector_store/rag_storage.db
DOCUMENTS_DIR=documents
CHUNK_SIZE=1000
CHUNK_OVERLAP=200
TOP_K=5
SIMILARITY_THRESHOLD=0.2
```

Frontend config (for example `dev-ui`) needs only:

```text
AI_SERVICE_URL=http://127.0.0.1:8006
```

The Responses API integration sends `model` and `input`; the embeddings
integration sends `model`, `input`, and `dimension`. Both use `CAPGEMINI_API_KEY` in the
`Authorization: Bearer` header, so it must be authorized for both endpoints. Keep the key
only in the backend Doppler config. The service reports provider/auth/response
errors without logging the key.

`.env.example` lists variable names for reference only. Do not copy secrets into
it, commit a `.env`, or share the API key in chat.

## Windows setup and startup

Use Python 3.10 or newer. From the repository root, create a dedicated environment
for this service:

```powershell
cd ai-assistant-service
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Configure Doppler CLI for the `dev` and `dev-ui` configs. Start FastAPI in one
terminal from `ai-assistant-service`:

```powershell
doppler run --config dev -- python -m uvicorn main:app --host 127.0.0.1 --port 8006
```

Start Streamlit in another terminal:

```powershell
doppler run --config dev-ui -- python -m streamlit run streamlit_app.py --server.address 127.0.0.1 --server.port 8501
```

The existing Auth, Fleet, Booking, and Rental Operations services must already
be running for their respective live-data answers. These commands do not start or
stop existing services.

## Endpoints

- `GET /health`
- `POST /api/ai/chat`
- `POST /api/ai/upload`
- `GET /api/ai/documents`
- `GET /api/ai/documents/{document_id}`
- `DELETE /api/ai/documents/{document_id}`
- `DELETE /api/ai/documents` (admin only)
- `POST /api/ai/documents/{document_id}/reindex`
- `GET /api/ai/chunks`
- `GET /api/ai/chunks/{chunk_id}`
- `GET /api/ai/documents/{document_id}/chunks`
- `POST /api/ai/retrieve`
- `GET /api/ai/statistics`
- `GET /api/ai/settings`
- `PUT /api/ai/settings` (admin only)
- `GET /api/ai/session`

All endpoints other than `/health` require a valid bearer token.

## Testing

From `ai-assistant-service`:

```powershell
python -m pytest
```

The tests cover chunk overlap validation and role/branch document visibility.
Live Capgemini calls require valid Doppler credentials and were not replaced with
mock answers in the application.
