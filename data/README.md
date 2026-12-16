# School test datasets (CSV)

Synthetic data for the 2026-27 academic year of one Indian K-12 school
(grades 1–12, sections A/B/C). Used directly with `DATA_BACKEND=csv`, and imported into
PostgreSQL with `python scripts/import_csv_to_db.py` (same tables and IDs).

- **Regenerate** (also undoes any test changes): `python scripts/generate_seed_data.py`
- **Validate** IDs and rules: `python scripts/validate_seed_data.py`

The generator uses a fixed seed, so the output is identical on every run.
All names, phone numbers and addresses are fake. All e-mails use reserved
`example.com` / `example.org` domains, so no real person can be e-mailed by mistake.

## Relationships

```
parents 1──* students *──1 classes 1──* class_subjects *──1 subjects
                │              │ └─ class_teacher_id ─► teachers    │
                │              └──* timetables ─► teachers, subjects │
                ├──* attendance (marked_by ─► teachers)              teachers.subject_id
                ├──* fees 1──* payments
                ├──* results *──1 exams, ─► subjects
                └──* email_notifications ─► parents
```

Every table has a single-column primary key (first column). Dates are ISO
`YYYY-MM-DD`; money is whole rupees.

## Tables

| File | Rows | Primary key | Columns and notes |
|---|---|---|---|
| `students.csv` | 1,000 | `student_id` (S0001) | admission_no, first_name, last_name, gender, date_of_birth, class_id, roll_no, parent_id, email (grade 6+), phone (some grade 9+), address, admission_date, uses_transport, status |
| `parents.csv` | 828 | `parent_id` (P0001) | first_name, last_name, gender, relation (Father/Mother/Guardian), email, phone, alternate_phone, occupation, address, city, preferred_language. Siblings share one parent. |
| `teachers.csv` | 62 | `teacher_id` (T001) | first_name, last_name, gender, date_of_birth, email, phone, subject_id, designation (PRT/TGT/PGT), qualification, date_of_joining, weekly_periods, status |
| `classes.csv` | 36 | `class_id` (C10A = grade 10, section A) | grade, section, stream (General; Science for 11/12 A–B, Commerce for 11/12 C), class_teacher_id, room_no, capacity, academic_year |
| `subjects.csv` | 16 | `subject_id` (SUB01) | code (ENG, MATH, …), name, category |
| `class_subjects.csv` | 259 | `class_subject_id` | class_id, subject_id, teacher_id, periods_per_week. **Who teaches what to which class.** |
| `timetables.csv` | 1,440 | `timetable_id` | class_id, day_of_week (Mon–Fri), period_no (1–8), start_time, end_time, subject_id, teacher_id, room_no. No teacher clashes. |
| `attendance.csv` | 60,000 | `attendance_id` | student_id, class_id, date, status, marked_by, remarks. 60 school days, 14 Sep – 11 Dec 2026. |
| `fees.csv` | 5,328 | `fee_id` | student_id, academic_year, term (Q1–Q4), fee_type (Tuition/Transport), amount_due, amount_paid, due_date, paid_date, status (paid/partial/pending), payment_mode, receipt_no (of the latest payment) |
| `fee_structures.csv` | 24 | `structure_id` (FS001) | academic_year, grade, fee_type, quarterly_amount, monthly_amount (blank: no monthly payment). What each grade pays; used for new admissions. |
| `payments.csv` | 4,010 | `payment_id` (PAY000001) | receipt_no, student_id, fee_id, amount, payment_mode, paid_date, plan, recorded_by, source, created_at. Adds up to `fees.amount_paid`. |
| `feedback.csv` | 0 | `feedback_id` | created_at, category (bug/feature/general), title, description, page, status (new/under_review/in_progress/resolved/rejected), submitted_by, submitter_name, submitter_role, updated_at, updated_by. |
| `exams.csv` | 6 | `exam_id` (EXM01) | name, exam_type, academic_year, start_date, end_date, max_marks, applicable_grades, status (completed/scheduled) |
| `results.csv` | 17,334 | `result_id` | exam_id, student_id, class_id, subject_id, max_marks, marks_obtained (blank if absent), grade (A1…E, or AB), remarks. Only the 3 completed exams have results. PE and Art are not examined. |
| `audit_log.csv` | 0 | `log_id` | timestamp, actor, actor_role, source (api/chatbot/mcp/system), entity, entity_id, action, changes. Filled by the backend whenever data is changed. |
| `email_notifications.csv` | 0 | `notification_id` | created_at, kind (attendance_warning / custom), category (custom emails only: behaviour, academic, attendance, fees, books, subjects, achievement, event, health, general), student_id, parent_id, recipient, subject, body, status (sent/failed), message_id, error, sent_by, source. One row per email sent (or attempted) to a parent. |
| `warning_skips.csv` | 0 | `skip_id` | student_id, created_at, skipped_until, reason, skipped_by, source. A teacher chose not to warn a student's parent for now (e.g. medical leave); the student is left off the daily review list until `skipped_until`. |
| `users.csv` | 64 | `user_id` | username, full_name, email, role (admin/teacher), teacher_id (teacher accounts only, one per teacher), password_hash (scrypt, never the password), status, created_at, last_login_at. Sign-in accounts: `admin`, `principal` and one per active teacher, all with the demo password `School@2026`. |

`chat_sessions.csv` and `chat_messages.csv` (saved assistant chats) appear here when the app runs with
`DATA_BACKEND=csv`. They are private, so git ignores them.

## Business rules (the backend computes these; they are not stored)

- **Attendance %** = (present + late) / total marked days × 100. `excused` counts as absent but is shown separately.
- **Overdue fee** = status `pending` or `partial` and `due_date` before today. Q4 (due 10 Jan 2027) is not overdue yet.
- **Percentage in an exam** = marks_obtained / max_marks × 100. Grades follow the CBSE bands: A1 ≥ 91, A2 ≥ 81, B1 ≥ 71, B2 ≥ 61, C1 ≥ 51, C2 ≥ 41, D ≥ 33, E < 33.

## Built-in patterns for testing analytics

- 80 students are below 75% attendance: some are always low, and some decline sharply over the term.
- 254 students have at least one overdue fee. Students with poor attendance are more likely to owe fees.
- Students whose attendance is declining also score lower in Unit Test 2.
