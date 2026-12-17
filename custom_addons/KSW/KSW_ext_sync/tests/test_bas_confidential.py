"""BAS data is finance-only (Dec 2026).

Every internal user could read the BAS mirror: on KSWCO 62 of 65 logins could open 366,259
sales invoices, 29,800 payments, the customer ledger and the chart of accounts by URL or RPC,
although no menu showed them. Raw BAS is now read by accounting roles and Settings
administrators only; other apps get BAS figures computed on the server.
"""
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged

BAS_MODELS = ('ksw.bas.invoice', 'ksw.bas.payment', 'ksw.bas.ledger.line', 'ksw.bas.customer',
              'ksw.bas.customer.month', 'ksw.bas.account')


@tagged('post_install', '-at_install')
class TestBasConfidential(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)

        def _user(login, *groups):
            return Users.create({'name': login, 'login': login, 'email': f'{login}@bas.test',
                                 'group_ids': [(6, 0, [cls.env.ref(g).id for g in ('base.group_user',) + groups])]})
        cls.plain = _user('bas_plain')
        cls.hr_officer = _user('bas_hr', 'hr.group_hr_user')
        cls.accountant = _user('bas_acc', 'account.group_account_readonly')
        cls.billing = _user('bas_billing', 'account.group_account_invoice')
        cls.invoice = cls.env['ksw.bas.invoice'].sudo().create({
            'bas_key': 'TEST-CONF-1', 'number': 'CONF-1', 'from_account': '120300001', 'subtotal': 1000.0})

    def test_non_finance_users_cannot_read_bas(self):
        for user in (self.plain, self.hr_officer):
            for model in BAS_MODELS:
                with self.subTest(user=user.login, model=model):
                    self.assertFalse(self.env[model].with_user(user).has_access('read'))
            with self.assertRaises(AccessError):
                self.invoice.with_user(user).read(['total'])

    def test_finance_users_read_bas(self):
        for user in (self.accountant, self.billing):
            for model in BAS_MODELS:
                with self.subTest(user=user.login, model=model):
                    self.assertTrue(self.env[model].with_user(user).has_access('read'))
            self.assertEqual(self.invoice.with_user(user).total, 1000.0)
            self.assertFalse(self.env['ksw.bas.invoice'].with_user(user).has_access('write'))

    def test_no_bas_table_is_open_to_every_user(self):
        """Guards the regression itself: no ACL row on a BAS financial model without a group."""
        group_user = self.env.ref('base.group_user')
        rows = self.env['ir.model.access'].sudo().search([
            ('model_id.model', 'in', BAS_MODELS + ('ksw.bas.document.type',)),
            ('perm_read', '=', True), '|', ('group_id', '=', False), ('group_id', '=', group_user.id)])
        self.assertFalse(rows, 'BAS data must not be readable by every user: %s' % rows.mapped('name'))
