import statistics
from unittest.mock import patch

from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import new_test_user

from odoo.addons.openmes_connector.tests.common import OpenmesCase


@tagged("post_install", "-at_install")
class TestCosting(OpenmesCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.currency = cls.company.currency_id
        cls.config = cls.env["openmes.costing.config"]._get(cls.company)
        cls.Update = cls.env["openmes.cost.update"]
        cls.manager = new_test_user(cls.env, "oc_manager", groups="mrp.group_mrp_manager")
        cls.mrp_user = new_test_user(cls.env, "oc_mrp_user", groups="mrp.group_mrp_user")
        cls.salesman = new_test_user(cls.env, "oc_salesman", groups="sales_team.group_sale_salesman")
        cls.product = cls.bread
        cls._counter = 0
        # One unconfirmed sale order is the source of every work order of the tests.
        cls.source_order = cls.env["sale.order"].create({"partner_id": cls.partner.id})

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _wo(self, unit_cost, qty=10, product=None, days_ago=10, material=None, labor=0.0, additional=0.0,
            currency=None, **extra):
        """A settled work order of ``qty`` pieces at ``unit_cost`` per piece."""
        type(self)._counter += 1
        currency = currency or self.currency
        total = unit_cost * qty
        material = total - labor - additional if material is None else material
        vals = {
            "name": f"ODOO-C{self._counter}", "product_id": (product or self.product).id,
            "company_id": self.company.id, "sale_order_id": self.source_order.id, "planned_qty": qty, "produced_qty": qty,
            "state": "sent", "mes_id": 5000 + self._counter, "mes_status": "DONE",
            "completed_at": fields.Datetime.now() - relativedelta(days=days_ago),
            "settlement_state": "done", "settlement_total_cost": total, "settlement_material_cost": material,
            "settlement_labor_cost": labor, "settlement_additional_cost": additional,
            "settlement_currency_id": currency.id, "settlement_currency_code": currency.name,
        }
        vals.update(extra)
        return self.env["openmes.work.order"].sudo().create(vals)

    def _orders(self, costs, **kw):
        return [self._wo(cost, **kw) for cost in costs]

    def _set_cost(self, value, product=None):
        (product or self.product).with_company(self.company).sudo().standard_price = value

    def _cost(self, product=None):
        return (product or self.product).with_company(self.company).sudo().standard_price

    def _updates(self, state=None, product=None):
        domain = [("product_id", "=", (product or self.product).id)] + ([("state", "=", state)] if state else [])
        return self.Update.sudo().search(domain)

    # ── Statistics ───────────────────────────────────────────────────────────

    def test_unit_costs_use_total_over_produced_quantity(self):
        self._wo(10, qty=10)
        self._wo(7, qty=4)
        self.assertEqual(sorted(self.config._unit_costs(self.product)), [7.0, 10.0])

    def test_median_and_mean(self):
        self._orders([10, 11, 12, 13, 100])
        median, mean = self.config._stats(self.config._unit_costs(self.product))
        self.assertEqual(median, 12)
        self.assertAlmostEqual(mean, statistics.fmean([10, 11, 12, 13, 100]))

    def test_orders_outside_the_window_without_cost_or_in_another_currency_do_not_count(self):
        self._wo(10)
        self._wo(50, days_ago=400)                                  # older than 6 months
        self._wo(0)                                                  # no cost
        self._wo(60, produced_qty=0)                                 # nothing produced
        self._wo(70, currency=self.env.ref("base.JPY" if self.currency.name != "JPY" else "base.EUR"))
        self._wo(80, settlement_mixed_currency=True)
        self._wo(90, settlement_state="pending")
        self.assertEqual(self.config._unit_costs(self.product), [10.0])

    def test_ignore_currency_takes_the_other_currency_orders(self):
        other = self.env.ref("base.JPY" if self.currency.name != "JPY" else "base.EUR")
        other.active = True
        self._wo(10)
        self._wo(20, currency=other)
        self.assertEqual(self.config._unit_costs(self.product), [10.0])
        self.config.ignore_currency = True
        self.assertEqual(sorted(self.config._unit_costs(self.product)), [10.0, 20.0])

    def test_the_window_follows_the_setting(self):
        self._wo(10, days_ago=100)
        self.assertEqual(self.config._unit_costs(self.product), [10.0])
        self.config.window_months = 2
        self.assertEqual(self.config._unit_costs(self.product), [])

    # ── Decision rules ───────────────────────────────────────────────────────

    def test_up_to_three_orders_a_person_always_decides(self):
        for count in (1, 2, 3):
            action, _reason = self.config._decide(count, current=100.0, new=100.5)  # +0.5%
            self.assertEqual(action, "propose", count)

    def test_four_and_five_orders_use_the_tight_tolerance(self):
        for count in (4, 5):
            self.assertEqual(self.config._decide(count, 100.0, 103.0)[0], "apply", count)    # exactly 3%
            self.assertEqual(self.config._decide(count, 100.0, 97.0)[0], "apply", count)
            self.assertEqual(self.config._decide(count, 100.0, 103.5)[0], "propose", count)
            self.assertEqual(self.config._decide(count, 100.0, 95.0)[0], "propose", count)

    def test_six_orders_and_more_use_the_wide_tolerance(self):
        for count in (6, 7, 40):
            self.assertEqual(self.config._decide(count, 100.0, 105.0)[0], "apply", count)    # exactly 5%
            self.assertEqual(self.config._decide(count, 100.0, 104.0)[0], "apply", count)
            self.assertEqual(self.config._decide(count, 100.0, 105.5)[0], "propose", count)
            self.assertEqual(self.config._decide(count, 100.0, 90.0)[0], "propose", count)

    def test_no_change_and_no_current_cost(self):
        self.assertEqual(self.config._decide(10, 100.0, 100.0)[0], "none")
        self.assertEqual(self.config._decide(10, 0.0, 12.0)[0], "propose", "nothing to compare with")
        self.assertEqual(self.config._decide(10, 12.0, 0.0)[0], "none")

    def test_the_numbers_are_settings(self):
        self.config.write({"low_orders": 1, "mid_orders": 2, "tolerance_mid": 10, "tolerance_high": 20})
        self.assertEqual(self.config._decide(2, 100.0, 109.0)[0], "apply")
        self.assertEqual(self.config._decide(3, 100.0, 119.0)[0], "apply")
        self.assertEqual(self.config._decide(3, 100.0, 121.0)[0], "propose")

    def test_settings_are_checked(self):
        with self.assertRaises(ValidationError):
            self.config.window_months = 0
        with self.assertRaises(ValidationError):
            self.config.write({"low_orders": 5, "mid_orders": 3})
        with self.assertRaises(ValidationError):
            self.config.tolerance_high = -1

    # ── Engine ───────────────────────────────────────────────────────────────

    def test_six_orders_within_tolerance_update_the_cost_by_themselves(self):
        self._set_cost(10.0)
        self._orders([10.1, 10.2, 10.3, 10.4, 10.5, 10.6])           # median 10.35: +3.5%
        self.Update._recompute(self.product, self.company)

        self.assertAlmostEqual(self._cost(), 10.35)
        update = self._updates("applied")
        self.assertEqual(len(update), 1)
        self.assertEqual((update.mode, update.order_count), ("auto", 6))
        self.assertAlmostEqual(update.median_cost, 10.35)
        self.assertAlmostEqual(update.old_cost, 10.0)
        self.assertFalse(self._updates("pending"))

    def test_a_large_change_is_proposed_and_waits(self):
        self._set_cost(10.0)
        self._orders([12, 12.2, 12.4, 12.6, 12.8, 13])               # median 12.5: +25%
        self.Update._recompute(self.product, self.company)

        self.assertEqual(self._cost(), 10.0, "not applied by itself")
        pending = self._updates("pending")
        self.assertEqual(len(pending), 1)
        self.assertAlmostEqual(pending.new_cost, 12.5)
        self.assertAlmostEqual(pending.variation_pct, 25.0)

    def test_a_proposal_schedules_an_activity_for_a_manager(self):
        self._set_cost(10.0)
        self._orders([20])
        self.Update._recompute(self.product, self.company)

        pending = self._updates("pending")
        self.assertEqual(len(pending.activity_ids), 1)
        self.assertIn(self.product.display_name, pending.activity_ids.summary)
        self.assertTrue(pending.activity_ids.user_id.has_group("mrp.group_mrp_manager") or pending.activity_ids.user_id.id == self.env.ref("base.user_admin").id)

    def test_a_new_order_refreshes_the_same_proposal(self):
        self._set_cost(10.0)
        self._orders([20])
        self.Update._recompute(self.product, self.company)
        self._orders([30])
        self.Update._recompute(self.product, self.company)

        pending = self._updates("pending")
        self.assertEqual(len(pending), 1, "one proposal per product")
        self.assertEqual(pending.order_count, 2)
        self.assertAlmostEqual(pending.new_cost, 25.0)
        self.assertEqual(len(pending.activity_ids), 1)

    def test_an_automatic_update_replaces_a_waiting_proposal(self):
        self._set_cost(10.0)
        self._orders([20, 20])
        self.Update._recompute(self.product, self.company)
        self.assertTrue(self._updates("pending"))

        self._set_cost(20.0)
        self._orders([20.1, 20.2, 20.0, 19.9])                       # 6 orders, median 20: nothing to do
        self.Update._recompute(self.product, self.company)

        self.assertFalse(self._updates("pending"))
        self.assertEqual(self._updates("superseded")[:1].state, "superseded")

    def test_no_change_creates_nothing(self):
        self._set_cost(10.0)
        self._orders([10, 10, 10, 10, 10, 10])
        self.Update._recompute(self.product, self.company)
        self.assertFalse(self._updates())

    def test_a_product_without_cost_gets_a_proposal_whatever_the_orders(self):
        self._set_cost(0.0)
        self._orders([10] * 8)
        self.Update._recompute(self.product, self.company)
        self.assertEqual(len(self._updates("pending")), 1)
        self.assertEqual(self._cost(), 0.0)

    def test_nothing_happens_when_updates_are_off_or_there_are_no_orders(self):
        self.Update._recompute(self.product, self.company)
        self.assertFalse(self._updates())
        self._orders([20])
        self.config.enabled = False
        self.Update._recompute(self.product, self.company)
        self.assertFalse(self._updates())

    def test_other_companies_are_separate(self):
        other = self.env["res.company"].create({"name": "Other bakery", "currency_id": self.currency.id})
        self._set_cost(10.0)
        self._orders([20] * 3)
        self.Update._recompute(self.product, other)
        self.assertFalse(self._updates(), "no orders in the other company")

    # ── Approval ─────────────────────────────────────────────────────────────

    def _proposal(self, cost=10.0, orders=(20,)):
        self._set_cost(cost)
        self._orders(list(orders))
        self.Update._recompute(self.product, self.company)
        return self._updates("pending")

    def test_a_manager_approves_and_the_cost_is_applied(self):
        proposal = self._proposal()
        proposal.with_user(self.manager).action_approve()

        self.assertAlmostEqual(self._cost(), 20.0)
        self.assertEqual((proposal.state, proposal.mode, proposal.decided_by), ("applied", "manual", self.manager))
        self.assertFalse(proposal.activity_ids)

    def test_a_manager_rejects_and_the_cost_stays(self):
        proposal = self._proposal()
        proposal.with_user(self.manager).action_reject()
        self.assertEqual(self._cost(), 10.0)
        self.assertEqual(proposal.state, "rejected")

    def test_only_managers_decide_and_only_a_pending_change(self):
        proposal = self._proposal()
        with self.assertRaises(AccessError):
            proposal.with_user(self.mrp_user).action_approve()
        with self.assertRaises(AccessError):
            proposal.with_user(self.mrp_user).action_reject()
        proposal.with_user(self.manager).action_approve()
        with self.assertRaises(UserError):
            proposal.with_user(self.manager).action_approve()
        with self.assertRaises(UserError):
            proposal.with_user(self.manager).action_reject()

    # ── Towards OpenMES ──────────────────────────────────────────────────────

    def test_a_component_cost_is_sent_to_openmes(self):
        # Flour is a component of the bread's BoM.
        self._set_cost(2.0, self.flour)
        self._orders([2.04] * 6, product=self.flour)
        with patch.object(self.env.registry["openmes.sync"], "_sync_materials") as sync:
            self.Update._recompute(self.flour, self.company)
        self.assertAlmostEqual(self._cost(self.flour), 2.04)
        sync.assert_called_once()
        self.assertEqual(sync.call_args.args[0], self.flour)

    def test_a_finished_product_is_not_sent_it_has_no_price_in_openmes(self):
        self._set_cost(10.0)
        self._orders([10.1] * 6)
        with patch.object(self.env.registry["openmes.sync"], "_sync_materials") as sync:
            self.Update._recompute(self.product, self.company)
        self.assertAlmostEqual(self._cost(), 10.1)
        sync.assert_not_called()

    def test_a_failed_send_does_not_undo_the_update(self):
        self._set_cost(2.0, self.flour)
        self._orders([2.04] * 6, product=self.flour)
        with patch.object(self.env.registry["openmes.sync"], "_sync_materials", side_effect=RuntimeError("down")):
            self.Update._recompute(self.flour, self.company)
        self.assertAlmostEqual(self._cost(self.flour), 2.04)
        self.assertIn("could not be sent", self._updates("applied", self.flour).message_ids[0].body)

    # ── The settlement triggers the calculation ──────────────────────────────

    def test_fetching_a_settlement_recomputes_the_product(self):
        self._set_cost(10.0)
        order = self._wo(30, settlement_state="pending")
        data = {"status": "DONE", "produced_qty": 10, "planned_qty": 10, "consumption": [], "scrap": {"total_qty": 0},
                "costs": {"currency": self.currency.name, "mixed_currency": False, "total_cost": 300, "cost_per_unit": 30,
                          "materials": {"total": 300, "items": []}, "labor": {"total": 0, "items": []},
                          "additional": {"total": 0, "items": []}}}
        with patch.object(self.env.registry["openmes.client"], "_get_work_order_settlement", return_value=data):
            order._openmes_fetch_settlement()

        self.assertEqual(order.settlement_state, "done")
        self.assertEqual(len(self._updates("pending")), 1)
        self.assertAlmostEqual(self._updates("pending").new_cost, 30.0)

    def test_a_failure_in_the_costing_never_breaks_the_settlement(self):
        order = self._wo(30, settlement_state="pending")
        data = {"status": "DONE", "produced_qty": 10, "planned_qty": 10, "consumption": [], "scrap": {"total_qty": 0},
                "costs": {"currency": self.currency.name, "total_cost": 300, "cost_per_unit": 30,
                          "materials": {"total": 300, "items": []}, "labor": {"total": 0, "items": []}, "additional": {"total": 0, "items": []}}}
        with patch.object(self.env.registry["openmes.sync"], "_manufactured_products"), patch.object(
            self.env.registry["openmes.client"], "_get_work_order_settlement", return_value=data), patch.object(
            self.env.registry["openmes.cost.update"], "_recompute_product", side_effect=RuntimeError("boom")):
            order._openmes_fetch_settlement()
        self.assertEqual(order.settlement_state, "done")

    # ── Reports ──────────────────────────────────────────────────────────────

    def _analysis(self, **domain):
        self.env.flush_all()
        self.env.invalidate_all()  # the view is read, not stored: nothing it showed before is still true
        return self.env["openmes.cost.analysis"].sudo().search([("product_id", "=", self.product.id)])

    def test_the_analysis_view_agrees_with_the_engine(self):
        self._orders([10.0, 10.2, 9.9, 10.1, 10.0, 11.0])
        rows = self._analysis()
        self.assertEqual(len(rows), 6)
        median, mean = self.config._stats(self.config._unit_costs(self.product))
        self.assertAlmostEqual(rows[0].median_cost, median, places=4)
        self.assertAlmostEqual(rows[0].mean_cost, mean, places=4)
        self.assertEqual(set(rows.mapped("orders_in_window")), {6})

    def test_an_order_far_from_the_median_is_an_anomaly_with_its_driver_and_extra_cost(self):
        self._orders([10.0, 10.2, 9.9, 10.1, 10.0], material=None)
        bad = self._wo(25.0, qty=10, material=100.0, labor=150.0)    # labour is what moved
        rows = self._analysis()

        flagged = rows.filtered("is_anomaly")
        self.assertEqual(flagged.work_order_id, bad)
        self.assertEqual((flagged.direction, flagged.driver), ("high", "labor"))
        median = statistics.median([10.0, 10.2, 9.9, 10.1, 10.0, 25.0])
        self.assertAlmostEqual(flagged.excess_cost, (25.0 - median) * 10, places=2)
        self.assertGreater(flagged.z_score, 3)
        self.assertEqual(sum(rows.mapped("anomaly_count")), 1)
        self.assertEqual(sum(rows.filtered(lambda r: not r.is_anomaly).mapped("excess_cost")), 0)

    def test_a_cheap_order_is_an_anomaly_but_costs_no_extra(self):
        self._orders([10.0, 10.2, 9.9, 10.1, 10.0])
        cheap = self._wo(2.0)
        flagged = self._analysis().filtered("is_anomaly")
        self.assertEqual(flagged.work_order_id, cheap)
        self.assertEqual((flagged.direction, flagged.excess_cost), ("low", 0))

    def test_too_few_orders_have_no_anomalies(self):
        self._orders([10.0, 10.2, 9.9])
        self._wo(80.0)
        self.assertFalse(self._analysis().filtered("is_anomaly"))

    def test_identical_costs_do_not_divide_by_zero(self):
        self._orders([10.0] * 6)
        rows = self._analysis()
        self.assertFalse(rows.filtered("is_anomaly"))
        self.assertEqual(set(rows.mapped("z_score")), {0.0})

    def test_orders_out_of_the_window_are_listed_but_never_flagged(self):
        self._orders([10.0, 10.1, 9.9, 10.0, 10.2])
        old = self._wo(90.0, days_ago=400)
        row = self._analysis().filtered(lambda r: r.work_order_id == old)
        self.assertFalse(row.in_window)
        self.assertFalse(row.is_anomaly)
        self.assertEqual(row.median_cost, 0)

    def test_the_threshold_is_a_setting(self):
        self._orders([10.0, 10.2, 9.9, 10.1, 10.0])
        self._wo(13.0)
        self.assertTrue(self._analysis().filtered("is_anomaly"))
        self.config.anomaly_threshold = 100
        self.assertFalse(self._analysis().filtered("is_anomaly"))

    def test_the_product_statistics(self):
        self._orders([10.0, 10.2, 9.9, 10.1, 10.0])
        self._wo(25.0)
        self.env.flush_all()
        stat = self.env["openmes.cost.product"].sudo().search([("product_id", "=", self.product.id)])
        self.assertEqual(len(stat), 1)
        self.assertEqual(stat.order_count, 6)
        self.assertAlmostEqual(stat.median_cost, statistics.median([10.0, 10.2, 9.9, 10.1, 10.0, 25.0]), places=4)
        self.assertEqual((stat.min_cost, stat.max_cost), (9.9, 25.0))
        self.assertEqual(stat.anomaly_count, 1)
        self._set_cost(10.0)
        stat.invalidate_recordset()
        self.assertAlmostEqual(stat.current_cost, 10.0)
        self.assertAlmostEqual(stat.variation_pct, (stat.median_cost - 10.0) / 10.0 * 100, places=2)

    # ── Access ───────────────────────────────────────────────────────────────

    def test_access(self):
        self._orders([10.0] * 3)
        self.env.flush_all()
        self.env["openmes.cost.analysis"].with_user(self.mrp_user).search([])
        self.env["openmes.cost.product"].with_user(self.mrp_user).search([])
        with self.assertRaises(AccessError):
            self.env["openmes.cost.analysis"].with_user(self.salesman).search([])
        with self.assertRaises(AccessError):
            self.config.with_user(self.mrp_user).write({"window_months": 3})
        self.config.with_user(self.env.ref("base.user_admin")).write({"window_months": 3})

    def test_recompute_all_from_the_settings(self):
        self._set_cost(10.0)
        self._orders([30])
        self.config.action_recompute_all()
        self.assertEqual(len(self._updates("pending")), 1)
