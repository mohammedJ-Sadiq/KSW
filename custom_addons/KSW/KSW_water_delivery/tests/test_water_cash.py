"""Cash sales at the branch desk (Oct 2026).

The dispatcher takes the money when the order is placed, the driver delivers
it like any dispatch, and nothing is posted: the month-end settlement books the
sale (test_water_cash_settlement.py). What these guard:

1. Dispatch records the cash for the pricelist price, and posts nothing.
2. A delivered cash note is never offered for invoicing.
3. Back to draft or cancelled before delivery hands the cash back.
4. Cash works on any branch, and the cash customer has no site to enforce.
5. A dispatcher, with no accounting rights, can use the form.
"""
from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from .test_offline_capture import OfflineCaptureCommon
from .test_water_delivery import FAR


class WaterCashCommon(OfflineCaptureCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dispatch_user = cls.env['res.users'].create({
            'name': 'Cash Desk', 'login': 'cashdesk@ksw.test',
            'group_ids': [(6, 0, [cls.env.ref('KSW_water_delivery.group_water_dispatch').id])],
        })
        cls.till = cls.env['account.journal'].create({
            'name': 'Test Branch Till', 'code': 'TTIL', 'type': 'cash'})
        cls.picking_type.write({
            'x_issue_mode': 'dispatch',
            'x_dispatcher_user_ids': [(6, 0, cls.dispatch_user.ids)],
            'x_cash_journal_id': cls.till.id,
        })
        cls.picking_type.action_create_cash_customer()
        cls.cash_customer = cls.picking_type.x_cash_partner_id
        cls.env['product.pricelist.item'].create({
            'x_client_id': cls.cash_customer.id, 'product_id': cls.water.id,
            'fixed_price': 10.0})
        cls.Dispatch = cls.env['ksw.water.dispatch']

    def _cash_dispatch(self, **extra):
        values = {
            'picking_type_id': self.picking_type.id, 'x_is_cash': True,
            'x_collected_by': 'ours',
            'partner_id': self.cash_customer.id, 'product_id': self.water.id,
            'entered_qty': 3.0, 'driver_user_id': self.driver_user.id,
            'x_buyer_name': 'Abu Fahad', 'x_buyer_phone': '0500000000',
        }
        values.update(extra)
        dispatch = self.Dispatch.with_user(self.dispatch_user).create(values)
        dispatch.action_dispatch()
        return dispatch

    def _confirm(self, dispatch, **extra):
        payload = self._payload(dispatch_id=dispatch.id, **extra)
        return self.Capture.with_user(self.driver_user)._receive(payload, self.driver)

    def _pickup(self, **extra):
        values = {
            'picking_type_id': self.picking_type.id, 'x_is_cash': True,
            'partner_id': self.cash_customer.id, 'product_id': self.water.id,
            'entered_qty': 32.0, 'x_pickup_plate': 'ABC 9999', 'x_pickup_driver': 'Saeed',
        }
        values.update(extra)
        dispatch = self.Dispatch.with_user(self.dispatch_user).create(values)
        dispatch.action_dispatch()
        return dispatch


@tagged('post_install', '-at_install')
class TestWaterCash(WaterCashCommon):

    # ------------------------------------------------------------------
    def test_the_branch_gets_a_cash_customer_with_its_own_pricelist(self):
        self.assertTrue(self.cash_customer)
        pricelist = self.cash_customer.specific_property_product_pricelist
        self.assertEqual(pricelist.x_client_id, self.cash_customer)

    def _no_entry(self, dispatch):
        self.assertFalse(dispatch.sudo().x_cash_payment_id)
        self.assertFalse(dispatch.sudo().x_cash_invoice_id)
        self.assertFalse(self.env['account.move'].search([('journal_id', '=', self.till.id)]))

    def test_dispatch_records_the_cash_and_posts_nothing(self):
        dispatch = self._cash_dispatch()
        self.assertEqual(dispatch.x_cash_received, 34.5, '3 x 10 + 15% VAT')
        self._no_entry(dispatch)

    def test_a_delivered_cash_note_is_never_invoiced(self):
        dispatch = self._cash_dispatch()
        capture = self._confirm(dispatch)
        self.assertEqual(capture.state, 'issued')
        self._no_entry(dispatch)
        note = dispatch.sudo().picking_id
        self.assertEqual(note.x_invoice_status, 'no')
        self.assertNotIn(note, note.search(note._water_invoiceable_domain()))
        with self.assertRaises(UserError):
            note.sale_id._create_invoices()

    def test_people_cannot_change_the_cash_figures(self):
        dispatch = self._cash_dispatch()
        for vals in ({'x_cash_received': 1.0}, {'x_is_cash': False}):
            with self.assertRaises(UserError):
                dispatch.with_user(self.dispatch_user).write(vals)

    def test_a_sale_paid_the_old_way_loses_its_payment_when_delivered(self):
        dispatch = self._cash_dispatch()
        (self.till.inbound_payment_method_line_ids).payment_account_id = self.till.default_account_id
        payment = self.env['account.payment'].create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'amount': 34.5,
            'partner_id': self.cash_customer.id, 'journal_id': self.till.id})
        payment.action_post()
        dispatch.sudo().x_cash_payment_id = payment
        self._confirm(dispatch)
        self.assertIn(payment.state, ('canceled', 'cancel'))
        self.assertFalse(dispatch.sudo().x_cash_payment_id)
        self.assertEqual(dispatch.x_cash_received, 34.5)

    def test_cancel_hands_the_cash_back(self):
        dispatch = self._cash_dispatch()
        dispatch.with_user(self.dispatch_user).action_cancel()
        self.assertEqual(dispatch.x_cash_received, 0.0)

    def test_back_to_draft_hands_it_back_and_redispatch_takes_it_again(self):
        dispatch = self._cash_dispatch()
        dispatch.with_user(self.dispatch_user).action_draft()
        self.assertEqual(dispatch.x_cash_received, 0.0)
        dispatch.with_user(self.dispatch_user).write({'entered_qty': 2.0})
        dispatch.with_user(self.dispatch_user).action_dispatch()
        self.assertEqual(dispatch.x_cash_received, 23.0)

    def test_cash_works_on_a_branch_where_drivers_issue(self):
        self.picking_type.x_issue_mode = 'driver'
        dispatch = self._cash_dispatch()
        self.assertEqual(dispatch.state, 'dispatched')

    def test_no_till_no_cash_sale(self):
        self.picking_type.x_cash_journal_id = False
        with self.assertRaises(UserError):
            self._cash_dispatch()

    def test_the_cash_customer_has_no_site_to_enforce(self):
        self.picking_type.x_location_rule = 'enforce'
        dispatch = self._cash_dispatch()
        capture = self._confirm(dispatch, gps_latitude=FAR[0], gps_longitude=FAR[1])
        self.assertEqual(capture.state, 'issued')
        self.assertFalse(capture.picking_id.x_location_exception)

    def test_the_dispatcher_fills_it_in_without_accounting_rights(self):
        self.env.invalidate_all()
        with Form(self.Dispatch.with_user(self.dispatch_user)) as form:
            form.x_is_cash = True
            form.x_collected_by = 'ours'
            self.assertEqual(form.partner_id, self.cash_customer)
            self.assertEqual(form.product_id, self.water)
            form.entered_qty = 2.0
            self.assertEqual(form.x_cash_amount, 23.0)
            form.driver_user_id = self.driver_user
        dispatch = form.record
        dispatch.action_dispatch()
        dispatch.with_user(self.dispatch_user).web_read(
            {'x_cash_received': {}, 'x_cash_invoice_ref': {}, 'x_is_cash': {}})

    # -- the dispatcher's form, as the browser drives it --------------------
    def _form(self):
        self.env.invalidate_all()
        form = Form(self.Dispatch.with_user(self.dispatch_user))
        form.x_is_cash = True
        return form

    def test_the_cash_client_is_given_not_chosen(self):
        form = self._form()
        self.assertEqual(form.partner_id, self.cash_customer)
        with self.assertRaises(AssertionError):
            form.partner_id = self.customer   # read-only on a cash sale
        self.assertEqual(form.product_id, self.water, 'the one cash product is preselected')

    def test_a_saved_cash_sale_keeps_the_branch_cash_customer(self):
        """Even if a client is sent (an RPC, an old form), a cash sale is the
        branch cash customer's."""
        dispatch = self.Dispatch.with_user(self.dispatch_user).create({
            'picking_type_id': self.picking_type.id, 'x_is_cash': True,
            'partner_id': self.customer.id, 'product_id': self.water.id,
            'driver_user_id': self.driver_user.id})
        self.assertEqual(dispatch.partner_id, self.cash_customer)

    def test_to_collect_follows_the_quantity_and_the_unit(self):
        form = self._form()
        form.x_collected_by = 'ours'
        form.entered_qty = 4.0
        self.assertEqual(form.x_cash_amount, 46.0)
        form.entered_uom = 'trip'
        self.assertEqual(form.x_cash_amount, 0.0)
        self.assertIn('Choose the driver', form.x_cash_problem)
        form.driver_user_id = self.driver_user          # tanker of 32 m3
        self.assertEqual(form.x_cash_amount, 4 * 32 * 10 * 1.15)
        self.assertFalse(form.x_cash_problem)

    def test_a_branch_without_cash_prices_says_so(self):
        self.cash_customer.specific_property_product_pricelist.item_ids.unlink()
        form = self._form()
        self.assertIn('no cash prices', form.x_cash_problem)

    def test_a_branch_not_set_up_says_so(self):
        self.picking_type.x_cash_partner_id = False
        form = self._form()
        self.assertIn('not set up for cash sales', form.x_cash_problem)

    # -- the customer collects with his own tanker --------------------------
    def test_a_pickup_is_the_default_for_cash(self):
        form = self._form()
        self.assertEqual(form.x_collected_by, 'customer')
        self.assertTrue(form.x_is_pickup)

    def test_a_pickup_is_paid_and_delivered_at_once(self):
        dispatch = self._pickup()
        self.assertEqual(dispatch.state, 'delivered')
        self.assertFalse(dispatch.driver_user_id)
        self.assertEqual(dispatch.x_cash_received, 32 * 10 * 1.15)
        note = dispatch.sudo().picking_id
        self.assertEqual(note.state, 'done')
        self.assertTrue(note.x_is_water_delivery)
        self.assertEqual(note.picking_type_id, self.picking_type)
        self.assertEqual(note.location_id, self.picking_type.default_location_src_id)
        self.assertEqual(note.move_ids.quantity, 32.0)
        self.assertEqual(note.x_signed_by, 'Saeed')
        self._no_entry(dispatch)

    def test_a_credit_client_collects_with_his_own_tanker(self):
        """BAS "Customers car 1001" on a credit note: issued at the desk, no
        driver, no cash; billed at month end like his other notes."""
        dispatch = self.Dispatch.with_user(self.dispatch_user).create({
            'picking_type_id': self.picking_type.id, 'partner_id': self.customer.id,
            'product_id': self.water.id, 'entered_qty': 32.0,
            'x_collected_by': 'customer', 'x_pickup_plate': 'XYZ 1234',
        })
        self.assertTrue(dispatch.x_is_pickup)
        dispatch.action_dispatch()
        self.assertEqual(dispatch.state, 'delivered')
        self.assertFalse(dispatch.driver_user_id)
        self.assertFalse(dispatch.x_cash_received)
        self.assertFalse(dispatch.sudo().x_cash_payment_id)
        self.assertFalse(dispatch.sudo().x_cash_invoice_id)
        note = dispatch.sudo().picking_id
        self.assertEqual(note.state, 'done')
        self.assertEqual(note.partner_id, self.customer)
        self.assertEqual(note.x_invoice_status, 'to invoice')

    def test_a_credit_dispatch_defaults_to_our_driver(self):
        dispatch = self.Dispatch.with_user(self.dispatch_user).create({
            'picking_type_id': self.picking_type.id, 'partner_id': self.customer.id,
            'product_id': self.water.id, 'entered_qty': 32.0})
        self.assertEqual(dispatch.x_collected_by, 'ours')
        self.assertFalse(dispatch.x_is_pickup)

    def test_a_pickup_needs_no_driver_and_works_on_any_branch(self):
        self.picking_type.x_issue_mode = 'driver'
        dispatch = self._pickup()
        self.assertEqual(dispatch.state, 'delivered')

    def test_a_pickup_cannot_be_in_trips(self):
        with self.assertRaises(UserError):
            self._pickup(entered_uom='trip')
        form = self._form()
        self.assertEqual(form.entered_uom, 'product')

    def test_billing_finds_month_end_billing_under_accounting(self):
        billing = self.env['res.users'].create({
            'name': 'Billing Clerk', 'login': 'billingclerk@ksw.test',
            'group_ids': [(6, 0, [self.env.ref('KSW_water_delivery.group_water_billing').id])]})
        menu = self.env.ref('KSW_water_delivery.menu_water_delivery_invoice')
        self.assertEqual(menu.parent_id, self.env.ref('account.menu_finance_receivables'))
        self.assertIn(menu.id, self.env['ir.ui.menu'].with_user(billing)._visible_menu_ids())
