import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "analytics.db"


def get_connection(db_path: Path = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Path = DB_PATH, seed: bool = True) -> None:
    conn = get_connection(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                internal_sku TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL UNIQUE
            );

            CREATE TABLE IF NOT EXISTS stock_batches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL REFERENCES products(id),
                batch_date TEXT NOT NULL,
                initial_qty INTEGER NOT NULL CHECK (initial_qty > 0),
                remaining_qty INTEGER NOT NULL CHECK (remaining_qty >= 0),
                unit_cost REAL NOT NULL CHECK (unit_cost >= 0)
            );

            CREATE TABLE IF NOT EXISTS sales (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                marketplace TEXT NOT NULL CHECK (marketplace IN ('Ozon', 'WB')),
                sale_date TEXT NOT NULL,
                product_id INTEGER NOT NULL REFERENCES products(id),
                qty INTEGER NOT NULL CHECK (qty > 0),
                unit_price REAL NOT NULL CHECK (unit_price >= 0),
                fifo_cost_total REAL NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS fifo_allocations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sale_id INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
                batch_id INTEGER NOT NULL REFERENCES stock_batches(id),
                qty INTEGER NOT NULL CHECK (qty > 0),
                unit_cost REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sale_expenses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sale_id INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
                commission REAL NOT NULL DEFAULT 0,
                logistics REAL NOT NULL DEFAULT 0,
                ads REAL NOT NULL DEFAULT 0
            );
            """
        )

        if seed:
            count = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
            if count == 0:
                seed_initial_data(conn)

        conn.commit()
    finally:
        conn.close()


def seed_initial_data(conn: sqlite3.Connection) -> None:
    from app.fifo import add_batch, add_sale_with_fifo

    conn.execute(
        "INSERT INTO products (internal_sku, name) VALUES (?, ?), (?, ?)",
        ("SKU-A", "Товар А", "SKU-B", "Товар Б"),
    )
    products = {
        row["name"]: row["id"]
        for row in conn.execute("SELECT id, name FROM products").fetchall()
    }

    # Поступления из тестового задания
    add_batch(conn, products["Товар А"], "2026-12-01", 1, 800.0)
    add_batch(conn, products["Товар А"], "2026-12-03", 3, 1000.0)
    add_batch(conn, products["Товар Б"], "2026-12-04", 5, 600.0)

    # Продажи и расходы из тестового задания
    add_sale_with_fifo(
        conn, "Ozon", "2026-12-05", products["Товар А"], 2, 1500.0,
        commission=300.0, logistics=100.0, ads=150.0,
    )
    add_sale_with_fifo(
        conn, "WB", "2026-12-06", products["Товар А"], 1, 1500.0,
        commission=150.0, logistics=50.0, ads=100.0,
    )
    add_sale_with_fifo(
        conn, "Ozon", "2026-12-07", products["Товар Б"], 2, 1200.0,
        commission=240.0, logistics=120.0, ads=80.0,
    )
