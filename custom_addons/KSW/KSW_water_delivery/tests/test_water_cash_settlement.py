"""The month-end cash settlement: cash notes reach the ledger the way BAS books
them, once a month, one entry, three lines per branch till."""
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, new_test_user, tagged

from .test_water_cash import WaterCashCommon


@tagged('post_install', '-at_install')
class TestWaterCashSettlement(WaterCashCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Account = cls.env['account.account']
        cls.sales = Account.create({
            'name': 'Test Cash Sales', 'code': '4999150002', 'account_type': 'income'})
        cls.vat = Account.create({
            'name': 'Test VAT Cash', 'code': '2999010004', 'account_type': 'liability_current'})
        cls.env.company.write({'x_cash_sales_account_id': cls.sales.id,
                               'x_cash_sales_vat_account_id': cls.vat.id})
        plan = cls.env['account.analytic.plan'].create({'name': 'Test Branch Plan'})
        cls.cost_centre = cls.env['account.analytic.account'].create(
            {'name': 'Test Branch', 'plan_id': plan.id})
        cls.picking_type.x_analytic_account_id = cls.cost_centre
        cls.billing = new_test_user(cls.env, 'cashbilling', groups='KSW_water_delivery.group_water_billing')
        cls.manager = new_test_user(cls.env, 'cashmanager', groups='account.group_account_manager')
        cls.Settlement = cls.env['ksw.water.cash.settlement']
        cls.last_month = fields.Date.today().replace(day=1) - timedelta(days=1)

    def _sale(self, amount=None, day=None):
        dispatch = self._pickup(entered_qty=1.0)
        if amount:
            dispatch.sudo().x_cash_received = amount
        dispatch.sudo().picking_id.x_captured_at = fields.Datetime.to_datetime(day or self.last_month)
        self.assertEqual(dispatch.sudo().picking_id.x_delivery_date, day or self.last_month)
        return dispatch

    def _settle(self, **vals):
        return self.Settlement.with_user(self.billing).create(vals)

    # ------------------------------------------------------------------
    def test_the_entry_is_the_bas_voucher(self):
        """Nabiya, November 2026 on BAS voucher 26011160: 199,828.16 =
        173,763.62 + 26,064.54."""
        self._sale(199000.00)
        self._sale(828.16)
        settlement = self._settle()
        self.assertEqual(settlement.note_count, 2)
        settlement.action_post()
        move = settlement.sudo().move_id
        self.assertEqual((move.state, move.date, move.move_type),
                         ('posted', self.last_month, 'entry'))
        self.assertEqual(len(move.line_ids), 3)
        by_account = {l.account_id: l for l in move.line_ids}
        self.assertEqual(by_account[self.till.default_account_id].debit, 199828.16)
        self.assertEqual(by_account[self.sales].credit, 173763.62)
        self.assertEqual(by_account[self.vat].credit, 26064.54)
        self.assertEqual(by_account[self.sales].analytic_distribution, {str(self.cost_centre.id): 100.0})
        self.assertFalse(by_account[self.till.default_account_id].analytic_distribution)
        self.assertTrue(by_account[self.sales].tax_ids, 'the VAT return sees the base')
        self.assertTrue(by_account[self.vat].tax_line_id, 'and the tax')

    def test_any_total_balances(self):
        for halalas in range(1, 60, 7):
            sale = self._sale(1000 + halalas / 100.0)
            settlement = self._settle()
            settlement.action_post()
            self.assertEqual(settlement.amount_total, sale.x_cash_received)
            self.assertAlmostEqual(sum(settlement.sudo().move_id.line_ids.mapped('balance')), 0.0, 2)
            settlement.with_user(self.manager).action_reopen()
            settlement.sudo().unlink()
            sale.sudo().x_cash_invoice_id = self.env['account.move'].search([], limit=1)

    def test_nothing_is_booked_twice(self):
        sale = self._sale()
        settlement = self._settle()
        settlement.action_post()
        self.assertEqual(sale.sudo().x_cash_settlement_id, settlement)
        with self.assertRaises(UserError):
            settlement.action_post()
        previous = self._settle(date_from=self.last_month - relativedelta(months=1))
        self.assertFalse(previous.line_ids)
        with self.assertRaises(UserError):
            previous.action_post()

    def test_a_late_note_waits_for_refresh_or_the_next_month(self):
        self._sale()
        settlement = self._settle()
        late = self._sale()
        settlement.invalidate_recordset()
        self.assertEqual((settlement.note_count, settlement.waiting_count), (1, 1))
        settlement.action_refresh()
        self.assertEqual((settlement.note_count, settlement.waiting_count), (2, 0))
        self.assertEqual(late.sudo().x_cash_settlement_id, settlement)

    def test_a_note_older_than_the_month_is_not_lost(self):
        old = self._sale(day=self.last_month - relativedelta(months=2))
        self.assertEqual(old.sudo().x_cash_settlement_id, self.Settlement)
        settlement = self._settle()
        self.assertEqual(old.sudo().x_cash_settlement_id, settlement)

    def test_this_month_is_left_alone_and_cannot_be_posted_early(self):
        self._sale(day=fields.Date.today())
        self.assertFalse(self._settle().note_count)
        current = self._settle(date_from=fields.Date.today())
        self.assertEqual(current.note_count, 1)
        with self.assertRaises(UserError):
            current.action_post()

    def test_a_sale_not_delivered_yet_is_not_settled(self):
        self._cash_dispatch()
        self.assertFalse(self._settle(date_from=fields.Date.today()).note_count)

    def test_reopen_cancels_the_entry_and_posts_again(self):
        self._sale()
        settlement = self._settle()
        settlement.action_post()
        first = settlement.sudo().move_id
        with self.assertRaises(UserError):
            first.with_user(self.manager).sudo().button_draft()
        with self.assertRaises(UserError):
            first.with_user(self.manager).sudo()._reverse_moves(cancel=True)
        with self.assertRaises(UserError):
            settlement.action_reopen()
        settlement.with_user(self.manager).action_reopen()
        self.assertEqual((first.state, settlement.state), ('cancel', 'draft'))
        settlement.action_post()
        self.assertEqual(settlement.sudo().move_id.state, 'posted')

    def test_only_billing_settles(self):
        self._sale()
        with self.assertRaises(AccessError):
            self.Settlement.with_user(self.dispatch_user).create({})
        settlement = self._settle()
        with self.assertRaises(UserError):
            settlement.with_user(self.manager).action_post()
        with self.assertRaises(UserError):
            settlement.write({'state': 'posted'})

    def test_it_waits_on_billing_until_posted(self):
        self._sale()
        self.Settlement._cron_prepare_last_month()
        self.Settlement._cron_prepare_last_month()
        mine = self.Settlement.with_user(self.billing).search([('x_is_pending_my_action', '=', True)])
        self.assertEqual((len(mine), mine.date_to, mine.note_count), (1, self.last_month, 1))
        self.assertFalse(self.Settlement.with_user(self.manager).search(
            [('x_is_pending_my_action', '=', True)]))
        mine.action_post()
        self.assertFalse(self.Settlement.with_user(self.billing).search(
            [('x_is_pending_my_action', '=', True)]))

    def test_billing_can_open_everything_he_clicks(self):
        self._sale()
        settlement = self._settle()
        settlement.action_post()
        self.env.invalidate_all()
        with Form(settlement):
            pass
        action = settlement.action_view_notes()
        Dispatch = self.env['ksw.water.dispatch'].with_user(self.billing)
        view = Dispatch.get_view(self.env.ref('KSW_water_delivery.view_water_dispatch_list').id, 'list')
        spec = {name: {'fields': {'display_name': {}}} if Dispatch._fields[name].relational else {}
                for name in view['models']['ksw.water.dispatch'] if name in Dispatch._fields}
        self.assertEqual(Dispatch.web_search_read(action['domain'], spec)['length'], 1)
