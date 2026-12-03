from odoo import _, fields, models, tools


class OpenmesCostAnalysis(models.Model):
    """One row per settled work order, with its place among the orders of the product.

    Read-only SQL view. "Window" is the sliding window of the company's costing
    settings. For the orders in the window it carries the median, mean and MAD
    of the product's unit cost, how far the order is from the median in robust
    standard deviations, whether that is an anomaly, the cost component that
    moved most and the extra cost an anomaly caused.
    """

    _name = "openmes.cost.analysis"
    _description = "OpenMES Cost Analysis"
    _auto = False
    _rec_name = "work_order_id"
    _order = "date_done desc"

    work_order_id = fields.Many2one("openmes.work.order", "Work Order", readonly=True)
    product_id = fields.Many2one("product.product", "Product", readonly=True)
    company_id = fields.Many2one("res.company", "Company", readonly=True)
    date_done = fields.Datetime("Completed", readonly=True)
    qty = fields.Float("Produced", readonly=True, aggregator="sum")
    scrap_qty = fields.Float("Scrap", readonly=True, aggregator="sum")
    scrap_rate = fields.Float("Scrap rate (%)", readonly=True, aggregator="avg", digits=(16, 2))
    total_cost = fields.Float("Total cost", readonly=True, aggregator="sum", digits=(16, 2))
    material_cost = fields.Float("Material cost", readonly=True, aggregator="sum", digits=(16, 2))
    labor_cost = fields.Float("Labour cost", readonly=True, aggregator="sum", digits=(16, 2))
    additional_cost = fields.Float("Additional costs", readonly=True, aggregator="sum", digits=(16, 2))
    unit_cost = fields.Float("Unit cost", readonly=True, aggregator="avg", digits=(16, 4))
    unit_material = fields.Float("Unit material", readonly=True, aggregator="avg", digits=(16, 4))
    unit_labor = fields.Float("Unit labour", readonly=True, aggregator="avg", digits=(16, 4))
    unit_additional = fields.Float("Unit additional", readonly=True, aggregator="avg", digits=(16, 4))
    in_window = fields.Boolean("In the window", readonly=True)
    orders_in_window = fields.Integer("Orders in the window", readonly=True, aggregator="avg")
    median_cost = fields.Float("Median unit cost", readonly=True, aggregator="avg", digits=(16, 4))
    mean_cost = fields.Float("Mean unit cost", readonly=True, aggregator="avg", digits=(16, 4))
    mad = fields.Float("MAD", readonly=True, aggregator="avg", digits=(16, 4), help="Median absolute deviation of the unit cost.")
    z_score = fields.Float("Robust deviation", readonly=True, aggregator="avg", digits=(16, 2),
                           help="Distance from the median in robust standard deviations.")
    deviation_pct = fields.Float("Deviation from the median (%)", readonly=True, aggregator="avg", digits=(16, 2))
    is_anomaly = fields.Boolean("Anomaly", readonly=True)
    anomaly_count = fields.Integer("Anomalies", readonly=True, aggregator="sum")
    direction = fields.Selection([("high", "Above the median"), ("low", "Below the median")], readonly=True)
    driver = fields.Selection(
        [("material", "Materials"), ("labor", "Labour"), ("additional", "Additional costs (machines, energy…)")],
        "Main driver", readonly=True,
    )
    excess_cost = fields.Float("Extra cost", readonly=True, aggregator="sum", digits=(16, 2),
                               help="What an anomaly above the median cost beyond the median: (unit cost − median) × produced.")

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(
            f"""
            CREATE VIEW {self._table} AS (
            WITH cfg AS (
                SELECT c.id AS company_id,
                       COALESCE(g.window_months, 6) AS window_months,
                       COALESCE(g.anomaly_threshold, 3.0) AS threshold,
                       COALESCE(g.anomaly_min_orders, 5) AS min_orders,
                       COALESCE(g.ignore_currency, false) AS ignore_currency,
                       c.currency_id
                  FROM res_company c
                  LEFT JOIN openmes_costing_config g ON g.company_id = c.id
            ),
            base AS (
                SELECT wo.id AS work_order_id, wo.company_id, wo.product_id, wo.completed_at AS date_done,
                       wo.produced_qty AS qty, COALESCE(wo.scrap_qty, 0) AS scrap_qty,
                       COALESCE(wo.scrap_qty, 0) / NULLIF(wo.produced_qty + COALESCE(wo.scrap_qty, 0), 0) * 100 AS scrap_rate,
                       wo.settlement_total_cost AS total_cost,
                       COALESCE(wo.settlement_material_cost, 0) AS material_cost,
                       COALESCE(wo.settlement_labor_cost, 0) AS labor_cost,
                       COALESCE(wo.settlement_additional_cost, 0) AS additional_cost,
                       wo.settlement_total_cost / wo.produced_qty AS unit_cost,
                       COALESCE(wo.settlement_material_cost, 0) / wo.produced_qty AS unit_material,
                       COALESCE(wo.settlement_labor_cost, 0) / wo.produced_qty AS unit_labor,
                       COALESCE(wo.settlement_additional_cost, 0) / wo.produced_qty AS unit_additional,
                       wo.completed_at >= now() - make_interval(months => cfg.window_months) AS in_window,
                       cfg.threshold, cfg.min_orders
                  FROM openmes_work_order wo
                  JOIN cfg ON cfg.company_id = wo.company_id
                 WHERE wo.settlement_state = 'done' AND wo.produced_qty > 0 AND wo.settlement_total_cost > 0
                   AND wo.completed_at IS NOT NULL AND NOT COALESCE(wo.settlement_mixed_currency, false)
                   AND (cfg.ignore_currency OR wo.settlement_currency_id = cfg.currency_id)
            ),
            stats AS (
                SELECT company_id, product_id, count(*) AS n, avg(unit_cost) AS mean_cost,
                       percentile_cont(0.5) WITHIN GROUP (ORDER BY unit_cost) AS median_cost,
                       percentile_cont(0.5) WITHIN GROUP (ORDER BY unit_material) AS median_material,
                       percentile_cont(0.5) WITHIN GROUP (ORDER BY unit_labor) AS median_labor,
                       percentile_cont(0.5) WITHIN GROUP (ORDER BY unit_additional) AS median_additional
                  FROM base WHERE in_window GROUP BY company_id, product_id
            ),
            mad AS (
                SELECT b.company_id, b.product_id,
                       percentile_cont(0.5) WITHIN GROUP (ORDER BY abs(b.unit_cost - s.median_cost)) AS mad
                  FROM base b JOIN stats s ON s.company_id = b.company_id AND s.product_id = b.product_id
                 WHERE b.in_window GROUP BY b.company_id, b.product_id
            ),
            scored AS (
                SELECT b.*, s.n, s.mean_cost, s.median_cost, m.mad, s.median_material, s.median_labor, s.median_additional,
                       CASE WHEN b.in_window THEN
                            (b.unit_cost - s.median_cost) / NULLIF(GREATEST(1.4826 * m.mad, 0.02 * s.median_cost), 0)
                       END AS z_score
                  FROM base b
                  LEFT JOIN stats s ON s.company_id = b.company_id AND s.product_id = b.product_id AND b.in_window
                  LEFT JOIN mad m ON m.company_id = b.company_id AND m.product_id = b.product_id AND b.in_window
            )
            SELECT sc.work_order_id AS id, sc.work_order_id, sc.company_id, sc.product_id, sc.date_done,
                   sc.qty, sc.scrap_qty, sc.scrap_rate, sc.total_cost, sc.material_cost, sc.labor_cost, sc.additional_cost,
                   sc.unit_cost, sc.unit_material, sc.unit_labor, sc.unit_additional, sc.in_window,
                   sc.n AS orders_in_window, sc.median_cost, sc.mean_cost, sc.mad, sc.z_score,
                   (sc.unit_cost - sc.median_cost) / NULLIF(sc.median_cost, 0) * 100 AS deviation_pct,
                   COALESCE(sc.in_window AND sc.n >= sc.min_orders AND abs(sc.z_score) > sc.threshold, false) AS is_anomaly,
                   CASE WHEN COALESCE(sc.in_window AND sc.n >= sc.min_orders AND abs(sc.z_score) > sc.threshold, false)
                        THEN 1 ELSE 0 END AS anomaly_count,
                   CASE WHEN COALESCE(sc.in_window AND sc.n >= sc.min_orders AND abs(sc.z_score) > sc.threshold, false)
                        THEN CASE WHEN sc.z_score > 0 THEN 'high' ELSE 'low' END END AS direction,
                   CASE WHEN COALESCE(sc.in_window AND sc.n >= sc.min_orders AND abs(sc.z_score) > sc.threshold, false) THEN
                        CASE WHEN sc.unit_material - sc.median_material >= sc.unit_labor - sc.median_labor
                              AND sc.unit_material - sc.median_material >= sc.unit_additional - sc.median_additional THEN 'material'
                             WHEN sc.unit_labor - sc.median_labor >= sc.unit_additional - sc.median_additional THEN 'labor'
                             ELSE 'additional' END
                   END AS driver,
                   CASE WHEN COALESCE(sc.in_window AND sc.n >= sc.min_orders AND sc.z_score > sc.threshold, false)
                        THEN (sc.unit_cost - sc.median_cost) * sc.qty ELSE 0 END AS excess_cost
              FROM scored sc
            )
            """
        )
