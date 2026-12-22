import sqlite3
from typing import Any


class InsufficientStockError(ValueError):
    """Недостаточно остатков товара для списания по FIFO."""


def add_batch(
    conn: sqlite3.Connection,
    product_id: int,
    batch_date: str,
    qty: int,
    unit_cost: float,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO stock_batches (product_id, batch_date, initial_qty, remaining_qty, unit_cost)
        VALUES (?, ?, ?, ?, ?)
        """,
        (product_id, batch_date, qty, qty, unit_cost),
    )
    recalculate_all_fifo(conn)
    return cur.lastrowid


def add_sale_with_fifo(
    conn: sqlite3.Connection,
    marketplace: str,
    sale_date: str,
    product_id: int,
    qty: int,
    unit_price: float,
    commission: float = 0.0,
    logistics: float = 0.0,
    ads: float = 0.0,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO sales (marketplace, sale_date, product_id, qty, unit_price, fifo_cost_total)
        VALUES (?, ?, ?, ?, ?, 0)
        """,
        (marketplace, sale_date, product_id, qty, unit_price),
    )
    sale_id = cur.lastrowid

    conn.execute(
        """
        INSERT INTO sale_expenses (sale_id, commission, logistics, ads)
        VALUES (?, ?, ?, ?)
        """,
        (sale_id, commission, logistics, ads),
    )

    # Пересчитываем FIFO в хронологическом порядке (важно при добавлении операций задним числом)
    recalculate_all_fifo(conn)
    return sale_id


def recalculate_all_fifo(conn: sqlite3.Connection) -> None:
    """Полный детерминированный пересчёт FIFO по всем партиям и продажам."""
    conn.execute("DELETE FROM fifo_allocations")
    conn.execute("UPDATE stock_batches SET remaining_qty = initial_qty")

    sales = conn.execute(
        "SELECT id, product_id, qty, sale_date FROM sales ORDER BY sale_date ASC, id ASC"
    ).fetchall()

    for sale in sales:
        needed = sale["qty"]
        batches = conn.execute(
            """
            SELECT id, remaining_qty, unit_cost
            FROM stock_batches
            WHERE product_id = ? AND remaining_qty > 0 AND batch_date <= ?
            ORDER BY batch_date ASC, id ASC
            """,
            (sale["product_id"], sale["sale_date"]),
        ).fetchall()

        total_cost = 0.0
        for batch in batches:
            if needed <= 0:
                break
            take = min(needed, batch["remaining_qty"])
            total_cost += take * batch["unit_cost"]
            needed -= take

            conn.execute(
                "UPDATE stock_batches SET remaining_qty = remaining_qty - ? WHERE id = ?",
                (take, batch["id"]),
            )
            conn.execute(
                """
                INSERT INTO fifo_allocations (sale_id, batch_id, qty, unit_cost)
                VALUES (?, ?, ?, ?)
                """,
                (sale["id"], batch["id"], take, batch["unit_cost"]),
            )

        if needed > 0:
            raise InsufficientStockError(
                f"Недостаточно остатков на дату {sale['sale_date']} для продажи ID={sale['id']} (не хватает {needed} шт.)"
            )

        conn.execute(
            "UPDATE sales SET fifo_cost_total = ? WHERE id = ?",
            (round(total_cost, 2), sale["id"]),
        )


def build_dashboard_data(
    conn: sqlite3.Connection,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, Any]:
    where_clauses = ["1=1"]
    params: list[Any] = []
    if date_from:
        where_clauses.append("s.sale_date >= ?")
        params.append(date_from)
    if date_to:
        where_clauses.append("s.sale_date <= ?")
        params.append(date_to)
    where_sql = " AND ".join(where_clauses)

    # Детализированный список продаж за период
    sales_rows = conn.execute(
        f"""
        SELECT
            s.id,
            s.sale_date,
            s.marketplace,
            p.name AS product_name,
            s.qty,
            s.unit_price,
            (s.qty * s.unit_price) AS revenue,
            s.fifo_cost_total,
            COALESCE(e.commission, 0) AS commission,
            COALESCE(e.logistics, 0) AS logistics,
            COALESCE(e.ads, 0) AS ads,
            (COALESCE(e.commission, 0) + COALESCE(e.logistics, 0) + COALESCE(e.ads, 0)) AS total_expenses
        FROM sales s
        JOIN products p ON p.id = s.product_id
        LEFT JOIN sale_expenses e ON e.sale_id = s.id
        WHERE {where_sql}
        ORDER BY s.sale_date ASC, s.id ASC
        """,
        params,
    ).fetchall()

    sales_list = []
    for r in sales_rows:
        allocs = conn.execute(
            """
            SELECT fa.qty, fa.unit_cost, sb.batch_date
            FROM fifo_allocations fa
            JOIN stock_batches sb ON sb.id = fa.batch_id
            WHERE fa.sale_id = ?
            ORDER BY sb.batch_date ASC, sb.id ASC
            """,
            (r["id"],),
        ).fetchall()

        profit = r["revenue"] - r["fifo_cost_total"] - r["total_expenses"]
        margin = (profit / r["revenue"] * 100) if r["revenue"] > 0 else 0.0
        breakdown = " + ".join(
            f"{a['qty']} шт. × {int(a['unit_cost'])} ₽ (партия от {a['batch_date'][5:]})"
            for a in allocs
        )
        sales_list.append(
            {
                **dict(r),
                "profit": round(profit, 2),
                "margin": round(margin, 2),
                "fifo_breakdown": breakdown,
            }
        )

    # Поступления
    batches = [
        dict(r)
        for r in conn.execute(
            """
            SELECT sb.id, sb.batch_date, p.name AS product_name,
                   sb.initial_qty, sb.remaining_qty, sb.unit_cost,
                   (sb.initial_qty * sb.unit_cost) AS total_cost
            FROM stock_batches sb
            JOIN products p ON p.id = sb.product_id
            ORDER BY sb.batch_date ASC, sb.id ASC
            """
        ).fetchall()
    ]

    # Текущие остатки и их стоимость
    inventory = [
        dict(r)
        for r in conn.execute(
            """
            SELECT p.id, p.name AS product_name,
                   COALESCE(SUM(sb.remaining_qty), 0) AS remaining_qty,
                   COALESCE(SUM(sb.remaining_qty * sb.unit_cost), 0) AS stock_value
            FROM products p
            LEFT JOIN stock_batches sb ON sb.product_id = p.id
            GROUP BY p.id, p.name
            ORDER BY p.id ASC
            """
        ).fetchall()
    ]

    # Агрегация по товарам и маркетплейсам
    by_product: dict[str, dict[str, float]] = {}
    by_marketplace: dict[str, dict[str, float]] = {}

    for s in sales_list:
        for key, bucket in [(s["product_name"], by_product), (s["marketplace"], by_marketplace)]:
            item = bucket.setdefault(
                key,
                {"qty": 0, "revenue": 0.0, "fifo_cost": 0.0, "expenses": 0.0, "profit": 0.0},
            )
            item["qty"] += s["qty"]
            item["revenue"] += s["revenue"]
            item["fifo_cost"] += s["fifo_cost_total"]
            item["expenses"] += s["total_expenses"]
            item["profit"] += s["profit"]

    for bucket in (by_product, by_marketplace):
        for item in bucket.values():
            item["margin"] = round(
                (item["profit"] / item["revenue"] * 100) if item["revenue"] > 0 else 0.0, 2
            )

    total_revenue = sum(s["revenue"] for s in sales_list)
    total_fifo = sum(s["fifo_cost_total"] for s in sales_list)
    total_expenses = sum(s["total_expenses"] for s in sales_list)
    total_profit = sum(s["profit"] for s in sales_list)
    total_margin = round((total_profit / total_revenue * 100) if total_revenue > 0 else 0.0, 2)
    total_stock_value = sum(i["stock_value"] for i in inventory)
    total_stock_qty = sum(i["remaining_qty"] for i in inventory)

    products = [dict(r) for r in conn.execute("SELECT id, name FROM products ORDER BY id").fetchall()]

    return {
        "kpi": {
            "revenue": round(total_revenue, 2),
            "fifo_cost": round(total_fifo, 2),
            "expenses": round(total_expenses, 2),
            "profit": round(total_profit, 2),
            "margin": total_margin,
            "stock_value": round(total_stock_value, 2),
            "stock_qty": total_stock_qty,
        },
        "sales": sales_list,
        "batches": batches,
        "inventory": inventory,
        "by_product": by_product,
        "by_marketplace": by_marketplace,
        "products": products,
    }
