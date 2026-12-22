# Задание №1. Архитектура системы и структура базы данных

## 1. Архитектурная схема системы

```mermaid
flowchart TB
subgraph External["Внешние источники данных"]
OZ["Ozon Seller API<br/>(FBO/FBS, Финансы, Реклама)"]
WB["Wildberries API<br/>(Отчёты реализации, Остатки, Реклама)"]
ERP["Ручной ввод / Закупки<br/>(Накладные поставщиков)"]
end

    subgraph Ingestion["1. Слой интеграций (Connectors & Staging)"]
        SYNC["Планировщик / Воркеры синхронизации"]
        RAW[("raw_marketplace_events<br/>Сырые ответы API + hash + идемпотентность")]
        NORM["Нормализатор и Маппер артикулов"]
    end

    subgraph Core["2. Ядро системы (Core Domain & Ledger)"]
        PIM["Каталог товаров (MDM)<br/>products + marketplace_listings"]
        FIFO["Движок партионного учёта (FIFO)<br/>stock_batches + fifo_allocations"]
        FIN["Финансовый регистр<br/>sales + sale_expenses + adjustments"]
        OUTBOX[("domain_outbox_events<br/>Шина внутренних событий")]
    end

    subgraph Analytics["3. Слой аналитики (Read Models)"]
        MART["SQL-витрины / Материализованные представления<br/>(P&L по товарам, площадкам, дням)"]
    end

    subgraph Consumers["4. Модули и потребители"]
        UI["Веб-интерфейс руководителя<br/>(Дашборд и детализация)"]
        AI["ИИ-ассистент / Агенты<br/>(Text-to-SQL / Поиск аномалий)"]
        AUTO["Модуль автоматизации<br/>(Закупки, репрайсер)"]
    end

    OZ & WB --> SYNC --> RAW --> NORM
    ERP --> NORM
    NORM --> PIM
    PIM --> FIFO
    PIM --> FIN
    FIFO <--> FIN
    FIFO & FIN --> OUTBOX
    FIFO & FIN --> MART
    MART --> UI
    MART & OUTBOX --> AI
    OUTBOX --> AUTO
```

## 2. Основные сущности и их взаимосвязи

```mermaid
erDiagram
PRODUCTS ||--o{ MARKETPLACE_LISTINGS : "имеет карточки на МП"
PRODUCTS ||--o{ STOCK_BATCHES : "поступает партиями"
PRODUCTS ||--o{ SALE_ITEMS : "продаётся в заказах"

    RAW_MARKETPLACE_EVENTS ||--o{ SALES : "порождает / обновляет"
    RAW_MARKETPLACE_EVENTS ||--o{ SALE_EXPENSES : "порождает / корректирует"

    SALES ||--|{ SALE_ITEMS : "состоит из позиций"
    SALES ||--o{ SALE_EXPENSES : "имеет расходы МП"

    STOCK_BATCHES ||--o{ FIFO_ALLOCATIONS : "списывается по FIFO"
    SALE_ITEMS ||--|{ FIFO_ALLOCATIONS : "формирует себестоимость"

    PRODUCTS {
        bigint id PK
        varchar internal_sku UK "Единый внутренний артикул"
        varchar name "Название товара"
        varchar category
        timestamp created_at
    }

    MARKETPLACE_LISTINGS {
        bigint id PK
        bigint product_id FK
        varchar marketplace "ozon | wb"
        varchar external_sku "offer_id / vendorCode"
        varchar external_product_id "product_id / nmID"
        varchar barcode
    }

    STOCK_BATCHES {
        bigint id PK
        bigint product_id FK
        date batch_date "Дата поступления"
        integer initial_qty "Закуплено шт."
        integer remaining_qty "Остаток шт."
        numeric unit_cost "Цена закупки за 1 шт."
        varchar supplier_doc "Номер накладной"
    }

    SALES {
        bigint id PK
        varchar marketplace "ozon | wb"
        varchar external_order_id UK "ID отправления / srid"
        timestamp sale_date "Дата продажи"
        varchar status "sold | returned | cancelled"
        integer version "Версия документа при пересчёте"
    }

    SALE_ITEMS {
        bigint id PK
        bigint sale_id FK
        bigint product_id FK
        integer qty "Количество шт."
        numeric unit_price "Цена продажи за 1 шт."
        numeric fifo_cost_total "Итоговая себестоимость FIFO"
    }

    FIFO_ALLOCATIONS {
        bigint id PK
        bigint sale_item_id FK
        bigint batch_id FK
        integer qty "Списано из партии шт."
        numeric unit_cost "Цена из партии"
        boolean is_active "False при пересчёте/возврате"
    }

    SALE_EXPENSES {
        bigint id PK
        bigint sale_id FK
        bigint product_id FK
        varchar marketplace
        varchar expense_type "commission | logistics | ads | penalty"
        numeric amount "Сумма расхода"
        date accrual_date "Дата начисления"
        varchar external_tx_id UK "ID транзакции МП"
    }
```

## 3. SQL-описание структуры базы данных

```sql
-- 1. Единый справочник товаров компании (Master Data)
CREATE TABLE products (
id INTEGER PRIMARY KEY AUTOINCREMENT,
internal_sku TEXT NOT NULL UNIQUE, -- Единый внутренний SKU (например, SKU-A)
name TEXT NOT NULL, -- Название товара ("Товар А")
created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 2. Привязка одного товара к разным идентификаторам на Ozon и Wildberries
CREATE TABLE marketplace_listings (
id INTEGER PRIMARY KEY AUTOINCREMENT,
product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
marketplace TEXT NOT NULL CHECK (marketplace IN ('ozon', 'wb')),
external_sku TEXT NOT NULL, -- offer_id (Ozon) или vendorCode (WB)
external_product_id TEXT, -- sku/product_id (Ozon) или nmID (WB)
barcode TEXT,
UNIQUE (marketplace, external_sku)
);

-- 3. Сырые события от API маркетплейсов (для идемпотентности и пересчётов задним числом)
CREATE TABLE raw_marketplace_events (
id INTEGER PRIMARY KEY AUTOINCREMENT,
marketplace TEXT NOT NULL,
event_type TEXT NOT NULL, -- 'sale', 'return', 'finance_report'
external_id TEXT NOT NULL, -- Уникальный ID операции/строки отчёта МП
payload_hash TEXT NOT NULL, -- SHA-256 от JSON, чтобы отлавливать изменения задним числом
raw_payload TEXT NOT NULL, -- Исходный JSON
received_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
UNIQUE (marketplace, event_type, external_id)
);

-- 4. Партии закупок (основа расчёта себестоимости по FIFO)
CREATE TABLE stock_batches (
id INTEGER PRIMARY KEY AUTOINCREMENT,
product_id INTEGER NOT NULL REFERENCES products(id),
batch_date DATE NOT NULL, -- Дата прихода (сортировка FIFO: batch_date ASC, id ASC)
initial_qty INTEGER NOT NULL CHECK (initial_qty > 0),
remaining_qty INTEGER NOT NULL CHECK (remaining_qty >= 0),
unit_cost NUMERIC(12, 2) NOT NULL CHECK (unit_cost >= 0),
comment TEXT,
created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_batches_fifo ON stock_batches(product_id, batch_date ASC, id ASC);

-- 5. Продажи (заголовок заказа / отправления)
CREATE TABLE sales (
id INTEGER PRIMARY KEY AUTOINCREMENT,
marketplace TEXT NOT NULL CHECK (marketplace IN ('ozon', 'wb')),
external_order_id TEXT UNIQUE, -- srid (WB) или posting_number (Ozon)
sale_date DATE NOT NULL,
status TEXT NOT NULL DEFAULT 'completed' CHECK (status IN ('completed', 'returned', 'cancelled')),
raw_event_id INTEGER REFERENCES raw_marketplace_events(id),
created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_sales_date ON sales(sale_date);

-- 6. Товарные позиции внутри продажи
CREATE TABLE sale_items (
id INTEGER PRIMARY KEY AUTOINCREMENT,
sale_id INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
product_id INTEGER NOT NULL REFERENCES products(id),
qty INTEGER NOT NULL CHECK (qty > 0),
unit_price NUMERIC(12, 2) NOT NULL CHECK (unit_price >= 0),
fifo_cost_total NUMERIC(12, 2) NOT NULL DEFAULT 0 -- Кэшированная сумма по активным аллокациям FIFO
);

-- 7. Детализация списания себестоимости по партиям (трассируемость FIFO)
CREATE TABLE fifo_allocations (
id INTEGER PRIMARY KEY AUTOINCREMENT,
sale_item_id INTEGER NOT NULL REFERENCES sale_items(id) ON DELETE CASCADE,
batch_id INTEGER NOT NULL REFERENCES stock_batches(id),
qty INTEGER NOT NULL CHECK (qty > 0),
unit_cost NUMERIC(12, 2) NOT NULL,
is_active INTEGER NOT NULL DEFAULT 1 -- 0 если продажа отменена/возвращена или пересчитана
);

-- 8. Расходы маркетплейсов (комиссия, логистика, реклама, штрафы, корректировки)
CREATE TABLE sale_expenses (
id INTEGER PRIMARY KEY AUTOINCREMENT,
sale_id INTEGER REFERENCES sales(id) ON DELETE CASCADE,
product_id INTEGER NOT NULL REFERENCES products(id),
marketplace TEXT NOT NULL CHECK (marketplace IN ('ozon', 'wb')),
expense_date DATE NOT NULL,
expense_type TEXT NOT NULL CHECK (expense_type IN ('commission', 'logistics', 'ads', 'other')),
amount NUMERIC(12, 2) NOT NULL,
external_tx_id TEXT UNIQUE, -- Для идемпотентности при повторной загрузке отчётов
created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX idx_expenses_date ON sale_expenses(expense_date);
```

## 4. Обоснование ключевых технических решений

1. Единый каталог (products) + таблица привязок (marketplace_listings):
   Один физический товар на Ozon может называться offer_id = "TOVAR-A-OZ", а на Wildberries иметь nmID = 14892011 и баркод 2040001122334. Вынесение привязок в отдельную таблицу позволяет объединять выручку, остатки и маржинальность одного товара по всем каналам продаж и легко подключать в будущем Яндекс Маркет или собственный сайт.
2. Партионный учёт (stock_batches) + таблица аллокаций (fifo_allocations):
   Хранение отдельной записи о том, сколько штук и из какой именно партии списано под конкретную продажу (fifo_allocations), решает сразу две задачи:
   • Прозрачность для руководителя: кликнув на продажу в интерфейсе, собственник видит, из каких именно закупок сложилась её себестоимость (например: 1 шт. по 800 ₽ от 01.12 + 1 шт. по 1 000 ₽ от 03.12).
   • Корректный пересчёт при возвратах и правках задним числом: если продажа от 05.12 отменяется или редактируется, система деактивирует её старые аллокации (is_active = 0), возвращает количество в stock_batches.remaining_qty и пересчитывает цепочку последующих списаний в хронологическом порядке.
3. Слой raw_marketplace_events с хэшированием (payload_hash) для данных задним числом:
   Маркетплейсы (особенно WB в еженедельных отчётах реализации) регулярно доначисляют логистику, штрафы или корректируют суммы за прошлые периоды. Сохраняя сырой JSON и его SHA-256 хэш, коннектор при повторном опросе сразу понимает:
   • хэш не изменился -> дубль игнорируется (идемпотентность);
   • хэш изменился -> создаётся корректирующая финансовая проводка или перепроводится документ.
4. Интеграция с API Ozon и Wildberries:
   • Для Ozon используется комбинация /v3/posting/fbs/list (оперативные продажи) и /v3/finance/transaction/list (точные комиссии, логистика, реклама).
   • Для WB используется /api/v1/supplier/orders (оперативные данные) + /api/v5/supplier/reportDetailByPeriod (финальные финансовые начисления).
   • Синхронизация работает с «перехлёстом» окна дат (например, перезапрашиваем последние 7–14 дней), чтобы гарантированно подхватывать запоздавшие изменения.
5. Расширяемость без переработки ядра:
   • Новые источники данных (например, Яндекс Маркет) добавляются как новый коннектор в слой Ingestion и новая запись в marketplace_listings — ядро FIFO и финансов не меняется.
   • Новые потребители (ИИ-ассистент для ответов на вопросы по прибыли или модуль автозакупок) читают готовые SQL-витрины (Analytics) и подписываются на таблицу domain_outbox_events (Transactional Outbox), не вмешиваясь в транзакции учёта.

```

```
