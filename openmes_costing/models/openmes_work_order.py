import logging

from odoo import models

_logger = logging.getLogger(__name__)


class OpenmesWorkOrder(models.Model):
    _inherit = "openmes.work.order"

    def _openmes_fetch_settlement(self):
        result = super()._openmes_fetch_settlement()
        settled = self.filtered(lambda order: order.settlement_state == "done")
        # Each product once per company, however many of its orders were fetched.
        for company in settled.company_id:
            products = settled.filtered(lambda order: order.company_id == company).product_id
            try:
                with self.env.cr.savepoint():
                    self.env["openmes.cost.update"].sudo()._recompute(products, company)
            except Exception:
                _logger.exception("OpenMES costing after a settlement failed")
        return result
