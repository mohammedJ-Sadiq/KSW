from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCustomerReps(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Employee = cls.env['hr.employee']
        cls.user_a = cls.env['res.users'].create({'name': 'ZZ Rep A', 'login': 'zz_rep_a'})
        cls.rep_a = Employee.create({'name': 'ZZ Rep A', 'user_id': cls.user_a.id})
        cls.rep_b = Employee.create({'name': 'ZZ Rep B (no login)'})
        Rep = cls.env['ksw.bas.sales.rep'].sudo()
        Rep.create({'code': '9901', 'bas_name': 'ZZ A', 'employee_id': cls.rep_a.id})
        Rep.create({'code': '9902', 'bas_name': 'ZZ B', 'employee_id': cls.rep_b.id})
        Rep.create({'code': '9903', 'bas_name': 'ZZ House', 'is_house': True})
        Rep.create({'code': '9904', 'bas_name': 'ZZ unmapped'})
        cls.partner = cls.env['res.partner'].create({'name': 'ZZ Customer', 'ref': '129999901'})
        cls.customer = cls.env['ksw.bas.customer'].sudo().create({
            'bas_code': '129999901', 'name_ar': 'ZZ Customer', 'partner_id': cls.partner.id,
            'seller_code': '9901', 'collector_code': '9902'})

    def _sync(self):
        self.customer._recompute_effective_reps()

    def test_follows_bas_mapping(self):
        self._sync()
        self.assertEqual(self.partner.user_id, self.user_a)
        self.assertEqual(self.partner.x_collection_rep_id, self.rep_b)
        # BAS reassigns: the contact follows.
        self.customer.write({'seller_code': '9902', 'collector_code': '9901'})
        self._sync()
        self.assertFalse(self.partner.user_id, 'a rep with no login cannot be Salesperson')
        self.assertEqual(self.partner.x_collection_rep_id, self.rep_a)
        # House and unmapped codes give no rep.
        self.customer.write({'seller_code': '9903', 'collector_code': '9904'})
        self._sync()
        self.assertFalse(self.partner.user_id)
        self.assertFalse(self.partner.x_collection_rep_id)

    def test_hand_choice_wins_until_handed_back(self):
        self._sync()
        other = self.env['res.users'].create({'name': 'ZZ Other', 'login': 'zz_rep_other'})
        self.partner.user_id = other
        self.assertFalse(self.partner.x_sales_rep_from_bas)
        self.partner.x_collection_rep_id = False  # cleared by hand: stays cleared
        self._sync()
        self.assertEqual(self.partner.user_id, other)
        self.assertFalse(self.partner.x_collection_rep_id)
        self.partner.write({'x_sales_rep_from_bas': True, 'x_collector_from_bas': True})
        self.assertEqual(self.partner.user_id, self.user_a, 'ticking the box applies BAS at once')
        self.assertEqual(self.partner.x_collection_rep_id, self.rep_b)

    def test_mapping_change_reaches_contacts(self):
        self._sync()
        rep = self.env['ksw.bas.sales.rep'].sudo().search([('code', '=', '9902')])
        rep.employee_id = self.rep_a
        self.assertEqual(self.partner.x_collection_rep_id, self.rep_a)
        rep.is_house = True
        self.assertFalse(self.partner.x_collection_rep_id)

    def test_install_keeps_existing_hand_values(self):
        other = self.env['res.users'].create({'name': 'ZZ Old', 'login': 'zz_rep_old'})
        # A value that was there before (flags on by default, as after install).
        self.partner.with_context(ksw_bas_reps=True).write({'user_id': other.id})
        self.customer._apply_reps_to_partners(adopt=True)
        self.assertEqual(self.partner.user_id, other)
        self.assertFalse(self.partner.x_sales_rep_from_bas)
        self.assertEqual(self.partner.x_collection_rep_id, self.rep_b)
        self.assertTrue(self.partner.x_collector_from_bas)

    def test_every_contact_with_the_account_and_no_tills(self):
        twin = self.env['res.partner'].create({'name': 'ZZ Customer (import)', 'ref': '129999901'})
        till = self.env['res.partner'].create({'name': 'ZZ Till', 'ref': '1201999901'})
        till.with_context(ksw_bas_reps=True).write({'user_id': self.user_a.id})
        self._sync()
        self.assertEqual(twin.user_id, self.user_a)
        self.assertFalse(till.user_id, 'a till never has a salesperson')

    def test_new_contact_created_with_a_rep_is_hand_set(self):
        p = self.env['res.partner'].create({'name': 'ZZ New', 'user_id': self.user_a.id})
        self.assertFalse(p.x_sales_rep_from_bas)
        self.assertTrue(p.x_collector_from_bas)

    def test_documents_never_take_the_clerk(self):
        self._sync()
        clerk = self.env['res.users'].create({
            'name': 'ZZ Clerk', 'login': 'zz_clerk',
            'group_ids': [(4, self.env.ref('sales_team.group_sale_salesman_all_leads').id),
                          (4, self.env.ref('account.group_account_invoice').id)]})
        product = self.env['product.product'].create({'name': 'ZZ Water', 'list_price': 10})
        Order = self.env['sale.order'].with_user(clerk)
        order = Order.create({'partner_id': self.partner.id,
                              'order_line': [(0, 0, {'product_id': product.id})]})
        self.assertEqual(order.user_id, self.user_a, "credit customer: the customer's salesperson")
        till = self.env['res.partner'].create({'name': 'ZZ Till 2', 'ref': '1201999902'})
        cash = Order.create({'partner_id': till.id, 'order_line': [(0, 0, {'product_id': product.id})]})
        self.assertFalse(cash.user_id, 'cash: nobody, not the clerk')
        income = self.env['account.account'].search([('account_type', '=', 'income')], limit=1)
        move = self.env['account.move'].with_user(clerk).create({
            'move_type': 'out_invoice', 'partner_id': till.id,
            'invoice_line_ids': [(0, 0, {'name': 'x', 'quantity': 1, 'price_unit': 5, 'account_id': income.id})]})
        self.assertFalse(move.invoice_user_id)
        other = self.env['res.partner'].create({'name': 'ZZ Walk-in (not BAS)'})
        plain = Order.create({'partner_id': other.id, 'order_line': [(0, 0, {'product_id': product.id})]})
        self.assertEqual(plain.user_id, clerk, 'non-BAS contacts keep the Odoo default')
