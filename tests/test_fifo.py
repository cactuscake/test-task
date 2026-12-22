import pytest
from app.database import get_connection, init_db
from app.fifo import InsufficientStockError, add_batch, add_sale_with_fifo, build_dashboard_data


@pytest.fixture
def db_conn(tmp_path):
    db_file = tmp_path / "test_analytics.db"
    init_db(db_path=db_file, seed=True)
    conn = get_connection(db_path=db_file)
    yield conn
    conn.close()


def test_initial_dataset_fifo_and_pnl(db_conn):
    """Проверка эталонных цифр из тестового задания (FIFO, прибыль, маржинальность, остатки)."""
    data = build_dashboard_data(db_conn)

    assert data["kpi"]["revenue"] == 6900.0
    assert data["kpi"]["fifo_cost"] == 4000.0
    assert data["kpi"]["expenses"] == 1290.0
    assert data["kpi"]["profit"] == 1610.0
    assert data["kpi"]["margin"] == 23.33
    assert data["kpi"]["stock_qty"] == 4
    assert data["kpi"]["stock_value"] == 2800.0

    first_sale = data["sales"][0]
    assert first_sale["product_name"] == "Товар А"
    assert first_sale["fifo_cost_total"] == 1800.0
    assert first_sale["profit"] == 650.0


def test_retroactive_batch_recalculates_fifo(db_conn):
    """Добавление прихода задним числом корректно пересчитывает себестоимость последующих продаж."""
    product_a_id = db_conn.execute("SELECT id FROM products WHERE name = 'Товар А'").fetchone()[0]

    add_batch(db_conn, product_a_id, "2026-12-02", qty=1, unit_cost=500.0)
    data = build_dashboard_data(db_conn)

    assert data["kpi"]["fifo_cost"] == 3500.0
    assert data["kpi"]["profit"] == 2110.0


def test_insufficient_stock_raises_error(db_conn):
    """Попытка продать больше товара, чем есть на остатках, блокируется ошибкой."""
    product_a_id = db_conn.execute("SELECT id FROM products WHERE name = 'Товар А'").fetchone()[0]

    with pytest.raises(InsufficientStockError):
        add_sale_with_fifo(
            db_conn,
            marketplace="Ozon",
            sale_date="2026-12-08",
            product_id=product_a_id,
            qty=10,
            unit_price=1500.0,
        )
