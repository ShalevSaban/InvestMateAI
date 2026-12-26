"""baseline: agents and properties

Replaces the old revision chain, which could not run on any database (see docs/decisions.md).
Creates only what is missing, so databases that were built by create_all() are adopted as they are.

Revision ID: 0001_baseline
Revises:
"""
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '0001_baseline'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PROPERTY_TYPES = ('apartment', 'house', 'vacation')
COLUMNS = {
    'agents': ('id', 'full_name', 'phone_number', 'email', 'password_hash', 'created_at'),
    'properties': ('id', 'agent_id', 'city', 'address', 'price', 'yield_percent', 'property_type',
                   'rooms', 'floor', 'description', 'rental_estimate', 'image_url', 'created_at'),
}


def _require_columns(bind, existing) -> None:
    """An adopted table must have every column, otherwise the app would fail at query time"""
    missing = []
    for table, columns in COLUMNS.items():
        if table in existing:
            found = {c['name'] for c in sa.inspect(bind).get_columns(table)}
            missing += [f'{table}.{c}' for c in columns if c not in found]
    if missing:
        raise RuntimeError(f"Existing tables are missing columns: {', '.join(missing)}")


def upgrade() -> None:
    bind = op.get_bind()
    existing = set() if context.is_offline_mode() else set(sa.inspect(bind).get_table_names())

    _require_columns(bind, existing)

    if 'agents' not in existing:
        op.create_table(
            'agents',
            sa.Column('id', sa.String(36), primary_key=True),
            sa.Column('full_name', sa.String(100), nullable=False),
            sa.Column('phone_number', sa.String(20), nullable=True),
            sa.Column('email', sa.String(100), nullable=False, unique=True),
            sa.Column('password_hash', sa.String(255), nullable=False),
            sa.Column('created_at', sa.DateTime, nullable=True),
        )

    if 'properties' not in existing:
        property_type = sa.Enum(*PROPERTY_TYPES, name='property_type_enum')
        if bind.dialect.name == 'postgresql':
            # The type can outlive the table, so it is created separately and only when missing
            property_type = postgresql.ENUM(*PROPERTY_TYPES, name='property_type_enum', create_type=False)
            property_type.create(bind, checkfirst=not context.is_offline_mode())
        op.create_table(
            'properties',
            sa.Column('id', sa.String(36), primary_key=True),
            sa.Column('agent_id', sa.String(36), sa.ForeignKey('agents.id', ondelete='CASCADE'), nullable=False),
            sa.Column('city', sa.String(100), nullable=False),
            sa.Column('address', sa.String(200), nullable=False),
            sa.Column('price', sa.Numeric, nullable=False),
            sa.Column('yield_percent', sa.Numeric, nullable=True),
            sa.Column('property_type', property_type, nullable=True),
            sa.Column('rooms', sa.Integer, nullable=True),
            sa.Column('floor', sa.Integer, nullable=True),
            sa.Column('description', sa.Text, nullable=True),
            sa.Column('rental_estimate', sa.Numeric, nullable=True),
            sa.Column('image_url', sa.String, nullable=True),
            sa.Column('created_at', sa.DateTime, nullable=True),
        )


def downgrade() -> None:
    raise NotImplementedError("Downgrading the baseline would delete every agent and property")
