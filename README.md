# ai-attendance-platform-backend

Backend service for an AI-powered Student Attendance Management System built
with Python, FastAPI, PostgreSQL, and Model Context Protocol (MCP).

Data lives in PostgreSQL (`DATA_BACKEND=database`) or in the CSV files in
`data/csv` (`DATA_BACKEND=csv`). Both behave identically; services, API,
chatbot and MCP server do not know which one is used.

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env          # fill in AI_MODEL, AI_API_KEY and a POSTGRES_PASSWORD

docker compose up -d          # PostgreSQL (port 5433) + Mailpit test inbox (8025)
alembic upgrade head          # create the tables
python scripts/import_csv_to_db.py     # load data/csv into PostgreSQL
# set DATA_BACKEND=database in .env (or keep csv to skip the database)

uvicorn app.main:app --reload
```

- API docs: http://127.0.0.1:8000/docs
- Test inbox (emails sent to parents in development): http://localhost:8025

## Signing in

Every API endpoint except `/health` and `POST /api/v1/auth/login` needs an
access token: `Authorization: Bearer <token>`. The web app handles this for you.

- **Sign in:** `POST /api/v1/auth/login` with `{"username": ..., "password": ...}`
  (username or email). The token lasts `ACCESS_TOKEN_EXPIRE_MINUTES` (8 hours).
- **Accounts:** `users.csv` / the `users` table. Each teacher account is linked to
  one teacher record; admins have none. Passwords are stored only as scrypt hashes.
- **Seeded demo accounts:** `admin`, `principal` (both admins) and one per teacher,
  named after their email (e.g. `dhriti.nagarajan` for T001). All use the demo
  password `School@2026`. **Change these before anyone else can reach the app.**
- **Safety rules:**
  - Changing or resetting a password, or deactivating an account (or its teacher
    record), ends every session of that account at once.
  - 5 failed sign-ins lock that username for 15 minutes
    (`LOGIN_MAX_FAILURES`, `LOGIN_LOCKOUT_MINUTES`).
  - An admin cannot deactivate or demote themselves, and the last active admin
    cannot be removed.
- **Signing key:** `AUTH_SECRET_KEY` in `.env` signs the tokens. Keep it secret;
  changing it signs everyone out. It must be set outside `ENVIRONMENT=development`.
- **In Swagger** (`/docs`): call `/api/v1/auth/login`, copy `access_token`, then
  click **Authorize** and paste it.
- **From the terminal** (`scripts/manage_users.py`):
  ```bash
  python scripts/manage_users.py list
  python scripts/manage_users.py set-password admin      # e.g. a forgotten admin password
  python scripts/manage_users.py token admin --days 30   # long-lived token for an MCP client
  ```
  With `DATA_BACKEND=csv`, stop the API server first (it keeps the CSV files in memory).

| Action | Teacher | Admin |
|---|---|---|
| Read anything | ✓ | ✓ |
| Mark/correct attendance, enter marks | own classes | ✓ |
| Update student/parent contact details | ✓ | ✓ |
| Admit/move/remove students, manage teachers | | ✓ |
| Set the fee structure and payment plans, record payments | | ✓ |
| Send feedback | ✓ | ✓ |
| Review feedback | | ✓ |

## Fees and payments

- **Fee structure** (`fee_structures`): what each grade pays for tuition and transport, per
  quarter and, optionally, per month. Admins set it in Fees & Payments → Fee structure
  (`PUT /api/v1/fees/structure`) or through the chatbot. The code contains no amounts: if a
  grade has no fee configured, an admission is refused with a message saying so.
- **Payment plans:** full year, quarterly or monthly. Monthly is offered only where a monthly
  amount is set; it is never worked out from the yearly fee.
- **Admission** bills only the instalments due on or after the admission date.
- **Payments** (`payments`): one row per payment and instalment, never edited. A payment can be
  partial or cover several instalments (oldest first, one receipt number). Methods come from
  `PAYMENT_MODES` in `.env`.
- The web form and the chatbot use the same `FeeService`, so both give the same result.

## Feedback

Any signed-in user can send a bug report, feature request or opinion (`POST /api/v1/feedback`).
It is stored in the `feedback` table with the user, page and time. Admins list, filter and
update the status (`GET` and `PATCH /api/v1/feedback`).

## AI chatbot

The assistant answers questions and proposes changes using **only** the
backend's tools (40 of them, each a thin wrapper around a service). It never
writes to the data directly and has no free-form query tool.

```
POST /api/v1/chat            {"message": "...", "conversation_id": null}
POST /api/v1/chat/confirm    {"conversation_id", "action_id", "approve": true}
GET  /api/v1/chat/conversations        chat history (own chats, newest first)
GET  /api/v1/chat/conversations/{id}   one chat; PATCH renames it, DELETE removes it
GET  /api/v1/chat/status     provider/model configured?
GET  /api/v1/chat/tools      tools available to the caller's role
```

- **Reads** run immediately and the model answers from the real results.
- **Writes** (admit/update/deactivate students, add teachers, attendance, fees, marks)
  return a preview in `pending_actions`. Nothing changes until the user
  calls `/chat/confirm`. Every executed change is audited with source `chatbot`.
- Teachers are only offered tools for their role, and the services still
  enforce permissions (e.g. own classes only).
- The provider is any OpenAI-compatible API, set by `AI_PROVIDER`,
  `AI_MODEL`, `AI_API_KEY` and `AI_BASE_URL` in `.env`.
- **Chat history:** every conversation is a session with its own ID, stored in `chat_sessions` and
  `chat_messages` and private to its user. Send its `conversation_id` to continue it at any time,
  also after a restart. Chats are kept until the user deletes them.
- **Long chats:** the model gets the recent messages plus a summary of the older ones
  (`prompts/chat_history_summary.md`), so nothing important is forgotten. Proposed changes still
  expire after 15 minutes.

Try it in the terminal: `python scripts/chat_cli.py --sandbox`

## MCP server (Model Context Protocol)

The same tools are published as an MCP server at **`http://127.0.0.1:8000/mcp`**
(streamable HTTP), so any MCP client can work with the school's records:
Claude Code, Claude Desktop, Cursor or another agent.

It follows the same rules as the chatbot, because it uses the same tool
registry and the same propose → confirm code:

- Each user only sees the tools their role allows (43 for admins, 36 for teachers, including the three confirmation tools).
- Write tools return a **preview and an `action_id`**; nothing changes until
  `confirm_action` is called. `confirm_action` is marked destructive, so MCP
  clients ask the person before running it. `cancel_action` and
  `list_pending_actions` are also available.
- Every executed change is audited with source `mcp`.
- The user is identified by the same access tokens as the REST API; without one
  `/mcp` answers 401.

It runs inside the API process on purpose: with CSV storage a second process
would keep its own copy of the data and could overwrite the API's changes.

Connect Claude Code (the backend must be running). Create a token for the
account the client should act as, then pass it as a header:

```bash
TOKEN=$(python scripts/manage_users.py token admin --days 30)
claude mcp add --transport http school http://127.0.0.1:8000/mcp --header "Authorization: Bearer $TOKEN"
```

For a teacher, use their account instead (e.g. `token dhriti.nagarajan`): the
client then gets only teacher tools and teacher permissions.
Clients that only support stdio (such as Claude Desktop) can connect through
the `mcp-remote` bridge: `npx mcp-remote http://127.0.0.1:8000/mcp --header "Authorization:Bearer $TOKEN"`.
Treat the token like a password; it stops working if that account's password changes.

## Parent emails (Email MCP server)

Teachers and admins can email a parent an **attendance warning** for a student
below 75% attendance: from the student's page, from Reports → Low attendance,
or by asking the chatbot ("Warn Forum Acharya's parents about attendance").

- The email is a fixed template filled with the student's **real** attendance
  figures; the user (or the chatbot) can only add a short personal note.
- The full email is shown for approval first; nothing is sent until the user
  presses Send / Confirm. Teachers can only email parents of classes they teach.
- At most one warning per student every 3 days. Every attempt is stored in
  `email_notifications` and in the audit log.
- Sending goes through **`email_mcp/`**, a standalone MCP server with a
  `send_email` tool. The backend is its MCP client (it starts the server over
  stdio for each send), so the app both offers an MCP server and uses another.
- SMTP settings are in `.env` (`SMTP_*`, `EMAIL_FROM`). In development they
  point at Mailpit (`localhost:1025`, no login), which keeps every email in a local
  inbox at http://localhost:8025. Leave `SMTP_USERNAME`/`SMTP_PASSWORD` empty for
  Mailpit: it does not accept a login. As a safety net, `EMAIL_ALLOWED_DOMAINS`
  limits recipients (default: the seed data's `example.com`/`example.org`); set it
  to `*` only for real use.
- Real sending (e.g. Gmail): `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`,
  `SMTP_SECURITY=starttls`, your address as `SMTP_USERNAME` and `EMAIL_FROM`, and
  a Google **app password** (not your account password) as `SMTP_PASSWORD`.
- **Fallback (Brevo):** when the `SMTP_*` server fails (cannot connect, login refused,
  timeout, email rejected), the same email is sent through the `BREVO_SMTP_*` server.
  The order is the same everywhere: `SMTP_*` first, Brevo second, never both. It is off
  until `BREVO_SMTP_HOST`, `BREVO_SMTP_USERNAME` and `BREVO_SMTP_PASSWORD` (the Brevo
  *SMTP key*) are set, and `EMAIL_FROM` must be a verified sender in Brevo.
  Hosts that block the usual mail ports (Render's free plan blocks 25, 465 and 587)
  need this: Brevo also listens on port 2525.
- If the connection drops while the email itself is being handed over, it may already
  have been delivered, so the fallback is **not** used and the error says so.

### Custom emails from admins

Admins can also ask the chatbot to email a parent about **anything school-related**:
behaviour, marks, books, subjects, fees, an achievement, an event, health and so on
("Tell Aarav Shah's parents he won the inter-school quiz", "Remind the parents of
S0412 to buy the new Hindi workbook"). The model writes the email itself; there is no
template. The tool is `send_custom_parent_email` and it is **admin only**.

- The model only picks the student, a category, a subject and the body. The
  **recipient always comes from the parent record** (the registered email); the model
  cannot choose or change it.
- The model looks up real facts with the other tools first (marks, attendance, fees),
  so figures in the email come from the records.
- The full email (recipient, subject, body) is shown in the chat with **Confirm &
  send**; nothing is sent before that. The admin can ask for changes first.
- Checks before sending: no links, no unfilled placeholders like `[Name]`, the same
  subject cannot go to the same student's parent twice within 24 hours, the parent
  must have an email address on an allowed domain. The system adds the sign-off
  (admin's name and school name).
- Stored in `email_notifications` with `kind=custom` and its category, and in the
  audit log. The student's page shows it under "Emails to parent".

```
POST   /api/v1/students/{id}/parent-email/preview   {"category": "achievement", "subject": "...", "body": "..."}   (sends nothing)
POST   /api/v1/students/{id}/parent-email           (same body; admin only)
```

### Daily review list

Warnings are **never sent automatically**. Instead, the **Parent warnings** page
(and the chatbot tool `list_attendance_warnings_to_review`) shows today's list,
rebuilt from the attendance records every time it is opened:

- every active student below 75%, newest first: students who dropped below on the
  latest school day are marked **New**;
- the status of each: **ready**, **recently warned** (waiting for the 3-day gap),
  **skipped** or **no parent email**;
- teachers see only the classes they teach.

From the list a teacher previews one email, or selects several and approves them
together. Every email is still built from that student's records and checked one
by one (threshold, permission, 3-day gap), and one failure does not stop the rest.
**Skip** leaves a student off the list for 3–60 days with a reason (e.g. medical
leave), stored in `warning_skips` and the audit log; it can be undone.

```
GET    /api/v1/notifications?student_id=S0140
POST   /api/v1/students/{id}/attendance-warning/preview   {"note": "..."}   (sends nothing)
POST   /api/v1/students/{id}/attendance-warning           {"note": "..."}
GET    /api/v1/attendance-warnings/review?class_id=C07A                   (sends nothing)
POST   /api/v1/attendance-warnings/send                   {"student_ids": [...], "note": "..."}
POST   /api/v1/students/{id}/attendance-warning/skip      {"reason": "...", "days": 7}
DELETE /api/v1/students/{id}/attendance-warning/skip
```

## System prompts (`prompts/`)

All text sent to the language model as instructions lives in `prompts/`, one Markdown
file per job, never in Python code. `prompts/README.md` lists every file and what uses
it. The main ones:

| File | Purpose |
|---|---|
| `chat_assistant.md` | The chatbot's main system prompt (rules, today's date, the user) |
| `chat_platform_scope.md` | Limits the chatbot to this platform. The model judges each request by meaning; there is no keyword matching |
| `platform_overview.md` | What the app's pages do, for "how do I ..." questions. Update it when pages change |
| `chat_role_admin.md` / `chat_role_teacher.md` | What each role may do, added to the main prompt |
| `parent_email_writing.md` | How to write a custom parent email (admins) |
| `chat_history_summary.md`, `chat_earlier_conversation.md` | Memory of long chats |
| `chat_tool_limit_reached.md`, `chat_write_pending_note.md` | Short notes the chat loop adds |
| `mcp_server_instructions.md`, `mcp_write_*.md` | Instructions for MCP clients |
| `email_mcp_server_instructions.md` | Instructions of the Email MCP server |

- Each file starts with a `<!-- Purpose / Used by / Placeholders -->` comment, which is
  removed before sending. Values are filled into `{{placeholders}}`; a missing or
  unknown placeholder is an error.
- `app/core/prompts.py` loads them (`load_prompt("name", key=value)`) and re-reads a
  file when it changes, so prompt edits apply **without restarting** the backend.
- At startup every prompt is rendered once, so a broken prompt stops the server with a
  clear message instead of failing in the middle of a chat.

## Database (PostgreSQL)

- Schema: `app/db/models.py` (same tables, columns and IDs as the CSV files,
  with foreign keys, unique and check constraints). Migrations in `alembic/`:
  after changing the models run `alembic revision --autogenerate -m "..."` and
  `alembic upgrade head`.
- `app/repositories/sql/` implements the same repository interface as the CSV
  backend. Reads come from an in-memory copy of each table that is checked
  against a per-table change counter (kept by database triggers) on every
  read, so it is as fast as the CSV backend and still sees changes made by
  other processes or by hand.
- **Startup:** with `DATA_BACKEND=database` the app applies any new migrations, then loads the
  CSV files from `CSV_DATA_DIR` once if the database has no school data (`app/db/setup.py`).
  If any school table has data nothing is loaded, so restarts never add duplicates or
  overwrite edits. After that, all records are read from and saved to
  the database only. Turn it off with `DATABASE_AUTO_SETUP=false`
  (then run `alembic upgrade head` yourself after an update).
- `python scripts/import_csv_to_db.py [--reset]` copies CSV data into the
  database. `app.db.importer.export_csv` writes the database back to CSV files.

## Structure

```
app/
  ai/                 chatbot: LLM client, tools, agent loop, propose/confirm
  mcp_server/         MCP server over the same tools, served at /mcp
  integrations/       clients for external services (Email MCP server)
  db/                 PostgreSQL models, engine, change tracking, CSV import/export
  api/v1/endpoints/   HTTP routes (thin: validate input, call a service)
  services/           business logic, permissions, analytics, audit
  repositories/       storage interface + CSV and PostgreSQL implementations
  schemas/            Pydantic entities, inputs and read models
  core/               config, errors, roles, password hashing, access tokens, prompt loader
email_mcp/            standalone Email MCP server (SMTP)
prompts/              all LLM system prompts, one file per purpose
alembic/              database migrations
data/csv/             datasets (see data/README.md)
scripts/              data generator, validator, CSV -> PostgreSQL import, account management
tests/                API, chatbot and MCP tests (on freshly generated data)
```

## Data and tests

```bash
python scripts/generate_seed_data.py   # rebuild the datasets (undoes test changes)
python scripts/validate_seed_data.py   # check IDs and business rules
python -m pytest -q                     # tests use freshly generated data, never data/csv
TEST_DATA_BACKEND=database python -m pytest -q   # same tests on PostgreSQL (<db>_test database)
```
