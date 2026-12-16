"""fee structures, payments and feedback

Revision ID: c41d7be0a925
Revises: 6a7c6ed2ff46
Create Date: 2026-12-15 18:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c41d7be0a925'
down_revision: Union[str, Sequence[str], None] = '6a7c6ed2ff46'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_TABLES = ("fee_structures", "payments", "feedback")


def upgrade() -> None:
    op.add_column('fees', sa.Column('plan', sa.String(length=10), server_default='quarterly', nullable=False))
    op.create_table('fee_structures',
    sa.Column('structure_id', sa.String(length=8), nullable=False),
    sa.Column('academic_year', sa.String(length=9), nullable=False),
    sa.Column('grade', sa.Integer(), nullable=False),
    sa.Column('fee_type', sa.String(length=20), nullable=False),
    sa.Column('quarterly_amount', sa.Integer(), nullable=False),
    sa.Column('monthly_amount', sa.Integer(), nullable=True),
    sa.CheckConstraint("fee_type IN ('Tuition', 'Transport')", name=op.f('ck_fee_structures_fee_type_valid')),
    sa.CheckConstraint('grade BETWEEN 1 AND 12', name=op.f('ck_fee_structures_grade_range')),
    sa.CheckConstraint('quarterly_amount > 0 AND (monthly_amount IS NULL OR monthly_amount > 0)', name=op.f('ck_fee_structures_amounts_positive')),
    sa.PrimaryKeyConstraint('structure_id', name=op.f('pk_fee_structures')),
    sa.UniqueConstraint('academic_year', 'grade', 'fee_type', name=op.f('uq_fee_structures_academic_year_grade_fee_type'))
    )
    op.create_table('payments',
    sa.Column('payment_id', sa.String(length=12), nullable=False),
    sa.Column('receipt_no', sa.String(length=30), nullable=False),
    sa.Column('student_id', sa.String(length=8), nullable=False),
    sa.Column('fee_id', sa.String(length=10), nullable=False),
    sa.Column('amount', sa.Integer(), nullable=False),
    sa.Column('payment_mode', sa.String(length=20), nullable=False),
    sa.Column('paid_date', sa.Date(), nullable=False),
    sa.Column('plan', sa.String(length=10), nullable=False),
    sa.Column('recorded_by', sa.String(length=40), nullable=False),
    sa.Column('source', sa.String(length=10), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint('amount > 0', name=op.f('ck_payments_amount_positive')),
    sa.ForeignKeyConstraint(['fee_id'], ['fees.fee_id'], name=op.f('fk_payments_fee_id_fees')),
    sa.ForeignKeyConstraint(['student_id'], ['students.student_id'], name=op.f('fk_payments_student_id_students')),
    sa.PrimaryKeyConstraint('payment_id', name=op.f('pk_payments'))
    )
    for column in ('receipt_no', 'student_id', 'fee_id'):
        op.create_index(op.f(f'ix_payments_{column}'), 'payments', [column], unique=False)
    op.create_table('feedback',
    sa.Column('feedback_id', sa.String(length=10), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('category', sa.String(length=10), nullable=False),
    sa.Column('title', sa.String(length=120), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('page', sa.String(length=200), nullable=True),
    sa.Column('status', sa.String(length=15), nullable=False),
    sa.Column('submitted_by', sa.String(length=40), nullable=False),
    sa.Column('submitter_name', sa.String(length=120), nullable=True),
    sa.Column('submitter_role', sa.String(length=10), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_by', sa.String(length=40), nullable=True),
    sa.CheckConstraint("category IN ('bug', 'feature', 'general')", name=op.f('ck_feedback_category_valid')),
    sa.CheckConstraint("status IN ('new', 'under_review', 'in_progress', 'resolved', 'rejected')", name=op.f('ck_feedback_status_valid')),
    sa.PrimaryKeyConstraint('feedback_id', name=op.f('pk_feedback'))
    )
    op.create_index(op.f('ix_feedback_status'), 'feedback', ['status'], unique=False)

    # Databases already in use: take each grade's amounts from the fees it is billed today, so nothing
    # changes for anyone, and give every instalment paid so far one payment record. (Earlier payments
    # on the same instalment were not kept separately.) An empty database gets both from the CSV files.
    op.execute("""
        INSERT INTO fee_structures (structure_id, academic_year, grade, fee_type, quarterly_amount)
        SELECT 'FS' || lpad(row_number() OVER (ORDER BY academic_year, grade, fee_type)::text, 3, '0'), t.*
        FROM (SELECT f.academic_year, c.grade, f.fee_type, mode() WITHIN GROUP (ORDER BY f.amount_due) AS amount
              FROM fees f JOIN students s USING (student_id) JOIN classes c USING (class_id)
              WHERE f.fee_type IN ('Tuition', 'Transport') AND f.term IN ('Q1', 'Q2', 'Q3', 'Q4')
              GROUP BY f.academic_year, c.grade, f.fee_type) t
    """)
    op.execute("""
        INSERT INTO payments (payment_id, receipt_no, student_id, fee_id, amount, payment_mode, paid_date, plan,
                              recorded_by, source, created_at)
        SELECT 'PAY' || lpad(row_number() OVER (ORDER BY paid_on, fee_id)::text, 6, '0'),
               coalesce(receipt_no, 'RCPT' || lpad(substring(fee_id, 2), 6, '0')), student_id, fee_id, amount_paid,
               coalesce(payment_mode, 'Not recorded'), paid_on, 'quarterly', 'system', 'system', paid_on
        FROM (SELECT *, coalesce(paid_date, due_date) AS paid_on FROM fees WHERE amount_paid > 0) f
    """)

    # Change counters for the repository cache (see app/db/change_tracking.py).
    for table in NEW_TABLES:
        op.execute(f"INSERT INTO table_versions (table_name, version) VALUES ('{table}', 1) ON CONFLICT DO NOTHING")
        op.execute(f"CREATE TRIGGER trg_{table}_version AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON {table} "
                   "FOR EACH STATEMENT EXECUTE FUNCTION bump_table_version()")


def downgrade() -> None:
    for table in reversed(NEW_TABLES):
        op.execute(f"DELETE FROM table_versions WHERE table_name = '{table}'")
        op.drop_table(table)
    op.drop_column('fees', 'plan')
