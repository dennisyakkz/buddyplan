"""Stores and products for shopping lists: shopping_stores, shopping_products and shopping_items.product_id (REQ-BE-193, REQ-BE-198)."""

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa

from alembic import op

revision: str = "020_shopping_stores_products"
down_revision: str | None = "019_roles_shopping"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

C = sa.Column

# The stores of REQ-BE-193 that are there from the start, with the keys lists already use
FIRST_STORES = [
    ("ah", "Albert Heijn", "https://www.ah.nl/zoeken?query={q}"),
    ("jumbo", "Jumbo", "https://www.jumbo.com/producten/?searchTerms={q}"),
    ("vomar", "Vomar", "https://www.vomar.nl/zoeken?q={q}"),
    ("aldi", "Aldi", "https://www.aldi.nl/zoeken.html?query={q}"),
    ("other", "Andere winkel", None),
]


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def seed_stores(bind) -> None:
    """Adds the first stores that are not there yet, by key or by name."""
    have = {r[0] for r in bind.execute(sa.text("SELECT id FROM shopping_stores"))}
    names = {r[0].lower() for r in bind.execute(sa.text("SELECT name FROM shopping_stores"))}
    for pos, (key, name, url) in enumerate(FIRST_STORES):
        if key in have or name.lower() in names:
            continue
        bind.execute(
            sa.text(
                "INSERT INTO shopping_stores (id, name, search_url, position, created_at) "
                "VALUES (:id, :name, :url, :pos, :now)"
            ),
            {"id": key, "name": name, "url": url, "pos": pos, "now": _now()},
        )


def backfill_products(bind) -> None:
    """Every item becomes a product of its list's store by name, ignoring case (REQ-BE-198).

    The product takes the photo of the most recently changed item with that name that has one.
    Afterwards a photo is in use only while a product or a store logo has it (REQ-BE-196).
    """
    rows = bind.execute(
        sa.text(
            "SELECT i.id, i.name, i.photo_id, l.store FROM shopping_items i "
            "JOIN shopping_lists l ON l.id = i.list_id WHERE i.product_id IS NULL "
            "ORDER BY i.updated_at DESC, i.id DESC"
        )
    ).fetchall()
    products: dict[tuple[str, str], int] = {
        (r[0], r[1]): r[2] for r in bind.execute(sa.text("SELECT store, name_key, id FROM shopping_products"))
    }
    photo_of: dict[int, int | None] = {
        r[0]: r[1] for r in bind.execute(sa.text("SELECT id, photo_id FROM shopping_products"))
    }
    for item_id, name, photo_id, store in rows:
        name = (name or "").strip()[:80] or "?"
        key = (store, name.lower())
        product_id = products.get(key)
        if product_id is None:
            bind.execute(
                sa.text(
                    "INSERT INTO shopping_products (store, name, name_key, photo_id, updated_at) "
                    "VALUES (:store, :name, :key, :photo, :now)"
                ),
                {"store": store, "name": name, "key": name.lower(), "photo": photo_id, "now": _now()},
            )
            product_id = bind.execute(sa.text("SELECT last_insert_rowid()")).scalar()
            products[key] = product_id
            photo_of[product_id] = photo_id
        elif photo_of.get(product_id) is None and photo_id is not None:
            bind.execute(
                sa.text("UPDATE shopping_products SET photo_id = :photo WHERE id = :id"),
                {"photo": photo_id, "id": product_id},
            )
            photo_of[product_id] = photo_id
        bind.execute(
            sa.text("UPDATE shopping_items SET product_id = :p, photo_id = NULL WHERE id = :id"),
            {"p": product_id, "id": item_id},
        )
    used = {
        r[0]
        for r in bind.execute(
            sa.text(
                "SELECT photo_id FROM shopping_products WHERE photo_id IS NOT NULL "
                "UNION SELECT logo_photo_id FROM shopping_stores WHERE logo_photo_id IS NOT NULL"
            )
        )
    }
    for (photo_id,) in bind.execute(sa.text("SELECT id FROM shopping_photos")).fetchall():
        if photo_id in used:
            bind.execute(sa.text("UPDATE shopping_photos SET unused_since = NULL WHERE id = :id"), {"id": photo_id})
        else:
            bind.execute(
                sa.text("UPDATE shopping_photos SET unused_since = :now WHERE id = :id AND unused_since IS NULL"),
                {"now": _now(), "id": photo_id},
            )


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("shopping_stores"):
        op.create_table(
            "shopping_stores",
            C("id", sa.String(20), primary_key=True),
            C("name", sa.String(40), nullable=False, unique=True),
            C("search_url", sa.Text(), nullable=True),
            C("logo_photo_id", sa.Integer(), sa.ForeignKey("shopping_photos.id", ondelete="SET NULL"), nullable=True),
            C("position", sa.Integer(), nullable=True),
            C("created_at", sa.DateTime(), nullable=True),
        )
    if not inspector.has_table("shopping_products"):
        op.create_table(
            "shopping_products",
            C("id", sa.Integer(), primary_key=True, autoincrement=True),
            C("store", sa.String(20), nullable=False, index=True),
            C("name", sa.String(80), nullable=False),
            C("name_key", sa.String(80), nullable=False),
            C("photo_id", sa.Integer(), sa.ForeignKey("shopping_photos.id", ondelete="SET NULL"), nullable=True),
            C("updated_at", sa.DateTime(), nullable=True),
            sa.UniqueConstraint("store", "name_key", name="uq_shopping_product_store_name"),
        )
    columns = {c["name"] for c in sa.inspect(bind).get_columns("shopping_items")}
    if "product_id" not in columns:
        with op.batch_alter_table("shopping_items") as batch_op:
            batch_op.add_column(C("product_id", sa.Integer(), nullable=True))
            batch_op.create_index("ix_shopping_items_product_id", ["product_id"])
            batch_op.create_foreign_key(
                "fk_shopping_items_product_id",
                "shopping_products",
                ["product_id"],
                ["id"],
                ondelete="SET NULL",
            )
    seed_stores(bind)
    backfill_products(bind)


def downgrade() -> None:
    bind = op.get_bind()
    # give the items their name and photo back from the product before dropping it
    bind.execute(
        sa.text(
            "UPDATE shopping_items SET "
            "name = COALESCE((SELECT name FROM shopping_products p WHERE p.id = shopping_items.product_id), name), "
            "photo_id = (SELECT photo_id FROM shopping_products p WHERE p.id = shopping_items.product_id)"
        )
    )
    # a fresh database has the column from the models (001), with other constraint names: the
    # batch copy drops the column with its foreign key and index, whatever they are called
    indexes = {i["name"] for i in sa.inspect(bind).get_indexes("shopping_items")}
    with op.batch_alter_table("shopping_items") as batch_op:
        if "ix_shopping_items_product_id" in indexes:
            batch_op.drop_index("ix_shopping_items_product_id")
        batch_op.drop_column("product_id")
    op.drop_table("shopping_products")
    op.drop_table("shopping_stores")
