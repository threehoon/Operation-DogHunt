"""Derived BGE-M3 embeddings. All original memory tables remain intact."""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
        for table, source in (("memory_child_vectors", "memory_children"), ("memory_parent_vectors", "memory_parents")):
            op.execute(f"""CREATE TABLE {table} (
                id varchar(36) PRIMARY KEY REFERENCES {source}(id) ON DELETE CASCADE,
                embedding vector(1024) NOT NULL,
                content_hash varchar(64) NOT NULL,
                embed_model varchar(100) NOT NULL
            )""")


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.drop_table("memory_child_vectors")
        op.drop_table("memory_parent_vectors")
