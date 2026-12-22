-- Управленческий P&L отчёт в разрезе товаров и маркетплейсов за период
SELECT
    p.name AS product_name,
    s.marketplace,
    COUNT(s.id) AS orders_count,
    SUM(s.qty) AS units_sold,
    SUM(s.qty * s.unit_price) AS revenue,
    SUM(s.fifo_cost_total) AS fifo_cogs,
    SUM(COALESCE(e.commission, 0) + COALESCE(e.logistics, 0) + COALESCE(e.ads, 0)) AS marketplace_expenses,
    SUM(s.qty * s.unit_price)
        - SUM(s.fifo_cost_total)
        - SUM(COALESCE(e.commission, 0) + COALESCE(e.logistics, 0) + COALESCE(e.ads, 0)) AS net_profit,
    ROUND(
        (
            SUM(s.qty * s.unit_price)
            - SUM(s.fifo_cost_total)
            - SUM(COALESCE(e.commission, 0) + COALESCE(e.logistics, 0) + COALESCE(e.ads, 0))
        ) * 100.0 / NULLIF(SUM(s.qty * s.unit_price), 0),
        2
    ) AS margin_percent
FROM sales s
JOIN products p ON p.id = s.product_id
LEFT JOIN sale_expenses e ON e.sale_id = s.id
WHERE s.sale_date BETWEEN :date_from AND :date_to
GROUP BY p.name, s.marketplace
ORDER BY net_profit DESC;
