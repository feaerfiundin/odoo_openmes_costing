from odoo import api, fields, models, tools


class OpenmesCostProduct(models.Model):
    """The cost of each product over the window: orders, median, mean, spread and the current cost."""

    _name = "openmes.cost.product"
    _description = "OpenMES Product Cost Statistics"
    _auto = False
    _rec_name = "product_id"
    _order = "product_id"

    product_id = fields.Many2one("product.product", "Product", readonly=True)
    company_id = fields.Many2one("res.company", "Company", readonly=True)
    order_count = fields.Integer("Orders", readonly=True, aggregator="sum")
    median_cost = fields.Float("Median", readonly=True, aggregator="avg", digits=(16, 4))
    mean_cost = fields.Float("Mean", readonly=True, aggregator="avg", digits=(16, 4))
    mad = fields.Float("MAD", readonly=True, aggregator="avg", digits=(16, 4))
    min_cost = fields.Float("Minimum", readonly=True, aggregator="min", digits=(16, 4))
    max_cost = fields.Float("Maximum", readonly=True, aggregator="max", digits=(16, 4))
    anomaly_count = fields.Integer("Anomalies", readonly=True, aggregator="sum")
    excess_cost = fields.Float("Extra cost of anomalies", readonly=True, aggregator="sum", digits=(16, 2))
    last_done = fields.Datetime("Last order", readonly=True)
    current_cost = fields.Float("Current cost", compute="_compute_current", digits=(16, 4), compute_sudo=True)
    variation_pct = fields.Float("Median vs current (%)", compute="_compute_current", digits=(16, 2), compute_sudo=True)

    @api.depends("product_id", "company_id", "median_cost")
    def _compute_current(self):
        for record in self:
            current = record.product_id.with_company(record.company_id).sudo().standard_price
            record.current_cost = current
            record.variation_pct = (record.median_cost - current) / current * 100 if current else 0.0

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(
            f"""
            CREATE VIEW {self._table} AS (
                SELECT min(work_order_id) AS id, company_id, product_id,
                       count(*) AS order_count, max(median_cost) AS median_cost, max(mean_cost) AS mean_cost,
                       max(mad) AS mad, min(unit_cost) AS min_cost, max(unit_cost) AS max_cost,
                       sum(anomaly_count) AS anomaly_count, sum(excess_cost) AS excess_cost, max(date_done) AS last_done
                  FROM openmes_cost_analysis
                 WHERE in_window
                 GROUP BY company_id, product_id
            )
            """
        )
