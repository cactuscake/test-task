from pathlib import Path
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.database import DB_PATH, get_connection, init_db
from app.fifo import InsufficientStockError, add_batch, add_sale_with_fifo, build_dashboard_data

app = FastAPI(title="EXPIM Management Analytics")
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "templates"))


@app.on_event("startup")
def on_startup() -> None:
    init_db()


@app.get("/", response_class=HTMLResponse)
def dashboard(
    request: Request,
    date_from: str = "",
    date_to: str = "",
    error: str = "",
):
    conn = get_connection()
    try:
        data = build_dashboard_data(
            conn,
            date_from=date_from or None,
            date_to=date_to or None,
        )
    finally:
        conn.close()

    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            **data,
            "date_from": date_from,
            "date_to": date_to,
            "error": error,
        },
    )


@app.post("/batches")
def create_batch(
    batch_date: str = Form(...),
    product_id: int = Form(...),
    qty: int = Form(...),
    unit_cost: float = Form(...),
):
    conn = get_connection()
    try:
        add_batch(conn, product_id, batch_date, qty, unit_cost)
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return RedirectResponse(url=f"/?error={exc}", status_code=303)
    finally:
        conn.close()
    return RedirectResponse(url="/", status_code=303)


@app.post("/sales")
def create_sale(
    sale_date: str = Form(...),
    marketplace: str = Form(...),
    product_id: int = Form(...),
    qty: int = Form(...),
    unit_price: float = Form(...),
    commission: float = Form(0.0),
    logistics: float = Form(0.0),
    ads: float = Form(0.0),
):
    conn = get_connection()
    try:
        add_sale_with_fifo(
            conn, marketplace, sale_date, product_id, qty, unit_price, commission, logistics, ads
        )
        conn.commit()
    except InsufficientStockError as exc:
        conn.rollback()
        return RedirectResponse(url=f"/?error={exc}", status_code=303)
    finally:
        conn.close()
    return RedirectResponse(url="/", status_code=303)


@app.post("/reset")
def reset_demo_data():
    if DB_PATH.exists():
        DB_PATH.unlink()
    init_db(seed=True)
    return RedirectResponse(url="/", status_code=303)
