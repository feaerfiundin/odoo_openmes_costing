import statistics
from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class OpenmesCostingConfig(models.Model):
    _name = "openmes.costing.config"
    _description = "OpenMES Costing Settings"
    _rec_name = "company_id"

    company_id = fields.Many2one(
        "res.company", required=True, ondelete="cascade", default=lambda self: self.env.company, index=True
    )
    enabled = fields.Boolean(
        "Update product costs",
        default=True,
        help="Recompute the cost of a product each time an OpenMES work order of it is settled. "
        "The reports work whatever this says.",
    )
    window_months = fields.Integer("Window (months)", default=6, help="Only work orders completed in this many months count.")
    low_orders = fields.Integer(
        "Proposal up to (orders)",
        default=3,
        help="With this many valid orders or fewer the new cost is always proposed, never applied by itself.",
    )
    mid_orders = fields.Integer(
        "Tight tolerance up to (orders)",
        default=5,
        help="With more than the previous and up to this many orders the tight tolerance applies; "
        "with more orders the wide one.",
    )
    tolerance_mid = fields.Float(
        "Tight tolerance (%)",
        default=3.0,
        help="Change in percent of the current cost up to which the new cost is applied automatically.",
    )
    tolerance_high = fields.Float(
        "Wide tolerance (%)",
        default=5.0,
        help="The same, for products with more orders than the tight tolerance covers.",
    )
    anomaly_threshold = fields.Float(
        "Anomaly threshold",
        default=3.0,
        help="An order is anomalous when its unit cost is more than this many robust standard deviations "
        "from the median of the product. The scale is the larger of 1.4826 × MAD and 2% of the median.",
    )
    anomaly_min_orders = fields.Integer(
        "Orders needed to judge", default=5, help="A product with fewer orders in the window has no anomalies."
    )
    ignore_currency = fields.Boolean(
        "Ignore currency",
        help="OpenMES costs are in its own currency and are never converted. By default only orders whose cost "
        "currency is the company currency count; tick this when the two are the same money under another code.",
    )

    _sql_constraints = [("company_unique", "unique(company_id)", "There is one costing setting per company.")]

    @api.constrains("window_months", "low_orders", "mid_orders", "tolerance_mid", "tolerance_high", "anomaly_threshold", "anomaly_min_orders")
    def _check_values(self):
        for config in self:
            if config.window_months < 1 or config.low_orders < 1 or config.anomaly_min_orders < 1:
                raise ValidationError(_("The window and the numbers of orders must be at least 1."))
            if config.mid_orders < config.low_orders:
                raise ValidationError(_("The tight tolerance range cannot end before the proposal range."))
            if config.tolerance_mid < 0 or config.tolerance_high < 0 or config.anomaly_threshold <= 0:
                raise ValidationError(_("Tolerances cannot be negative and the anomaly threshold must be positive."))

    @api.model
    def _get(self, company=None):
        company = company or self.env.company
        config = self.sudo().search([("company_id", "=", company.id)], limit=1)
        return config or self.sudo().create({"company_id": company.id})

    @api.model
    def action_open(self):
        config = self._get()
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": config.id,
            "view_mode": "form",
            "target": "current",
            "name": _("Costing settings"),
        }

    def _orders_domain(self, product=None):
        """Work orders that count: settled, with a cost, in the window and in the company currency."""
        self.ensure_one()
        domain = [
            ("company_id", "=", self.company_id.id),
            ("settlement_state", "=", "done"),
            ("produced_qty", ">", 0),
            ("settlement_total_cost", ">", 0),
            ("settlement_mixed_currency", "=", False),
            ("completed_at", ">=", fields.Datetime.now() - relativedelta(months=self.window_months)),
        ]
        if not self.ignore_currency:
            domain.append(("settlement_currency_id", "=", self.company_id.currency_id.id))
        if product:
            domain.append(("product_id", "=", product.id))
        return domain

    def _unit_costs(self, product):
        self.ensure_one()
        orders = self.env["openmes.work.order"].sudo().search(self._orders_domain(product))
        return [order.settlement_total_cost / order.produced_qty for order in orders]

    def _decide(self, order_count, current, new):
        """What to do with a new cost: ('none'|'apply'|'propose', reason).

        Up to ``low_orders`` orders a person always decides. Beyond, the new
        cost is applied by itself when it is within the tolerance of the current
        one (tight up to ``mid_orders``, wide above), else it is proposed. A
        product with no cost yet has nothing to compare with: proposed.
        """
        self.ensure_one()
        precision = self.env["decimal.precision"].precision_get("Product Price")
        if not new or abs(new - current) < 10 ** -precision / 2:
            return "none", _("The cost does not change.")
        if order_count <= self.low_orders:
            return "propose", _("Only %(count)s order(s): up to %(limit)s a person decides.", count=order_count, limit=self.low_orders)
        if current <= 0:
            return "propose", _("The product has no cost yet to compare with.")
        tolerance = self.tolerance_mid if order_count <= self.mid_orders else self.tolerance_high
        variation = (new - current) / current * 100
        if abs(variation) <= tolerance:
            return "apply", _("%(count)s orders, change of %(var).2f%% within ±%(tol).1f%%.", count=order_count, var=variation, tol=tolerance)
        return "propose", _("%(count)s orders, change of %(var).2f%% beyond ±%(tol).1f%%.", count=order_count, var=variation, tol=tolerance)

    def action_recompute_all(self):
        self.ensure_one()
        products = self.env["openmes.work.order"].sudo().search(self._orders_domain()).product_id
        self.env["openmes.cost.update"]._recompute(products, self.company_id)
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": "success", "sticky": False,
            "message": _("Costs recomputed for %s product(s).", len(products))}}

    @staticmethod
    def _stats(values):
        return statistics.median(values), statistics.fmean(values)
