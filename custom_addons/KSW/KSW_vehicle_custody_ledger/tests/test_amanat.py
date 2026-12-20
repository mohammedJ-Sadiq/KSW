from datetime import date, timedelta

from odoo.tests import tagged

from odoo.addons.KSW_vehicle_custody.tests.test_vehicle_custody import TestVehicleCustody


@tagged('post_install', '-at_install')
class TestAmanat(TestVehicleCustody):
    """An Isuzu check is booked as Accounting books it in BAS: the driver
    handing over is debited the total in his أمانات, the driver receiving it
    is credited item by item; holding is the pool account."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_param(
            'ksw_payroll_ledger.start_date', str(date.today() - timedelta(days=30)))
        Account = cls.env['account.account']

        def account(code, name):
            return Account.search([('code', '=', code)], limit=1) or Account.create(
                {'code': code, 'name': name, 'account_type': 'liability_current'})
        cls.acc_ahmed = account('2110019901', 'امانات VC Ahmed')
        cls.acc_khalid = account('2110019902', 'امانات VC Khalid')
        cls.pool = account('2110010112', 'تشييك سيارات متوقفه للبيع')
        cls.env['ir.config_parameter'].sudo().set_param('ksw_vehicle_custody_ledger.pool_account', str(cls.pool.id))
        cls.ahmed.sudo().x_amanat_account_id = cls.acc_ahmed
        cls.env['ir.config_parameter'].sudo().set_param('ksw_employee_ledger.source', 'odoo')  # Stage 2

    def _valued(self, receipt, values):
        """The workshop receives and inspects the vehicle; Accounting values it."""
        self._receive(receipt)
        inspection = receipt.x_inspection_id
        lines = inspection.line_ids
        self._values(inspection, values={lines[i].name: v for i, v in values.items()})
        return inspection.sudo()

    def test_driver_change_moves_the_wear_between_the_two_drivers(self):
        inspection = self._valued(self._change(self.khalid), {0: 300, 6: 1250})
        # Khalid had no account: created as BAS names them, Accounting told to open it in BAS.
        acc_khalid = self.khalid.sudo().x_amanat_account_id
        self.assertTrue(acc_khalid.code.startswith('2110010'))
        self.assertIn('VC Khalid', acc_khalid.name)
        self.assertTrue(self.khalid.activity_ids.filtered(lambda a: a.user_id == self.accounting))
        self.acc_khalid = acc_khalid
        move = inspection.amanat_move_id
        self.assertEqual(move.state, 'posted')
        debit = move.line_ids.filtered(lambda l: l.account_id == self.acc_ahmed)
        credits = move.line_ids.filtered(lambda l: l.account_id == self.acc_khalid)
        self.assertEqual((debit.debit, debit.x_employee_id), (1550, self.ahmed))
        self.assertEqual(sorted(credits.mapped('credit')), [300, 1250])
        self.assertTrue(all(c.x_employee_id == self.khalid for c in credits))
        self.assertIn('Clutch', ' '.join(credits.mapped('name')))
        self.assertFalse(inspection.amanat_error)

    def test_stage_one_prepares_the_voucher_for_bas(self):
        self.env['ir.config_parameter'].sudo().set_param('ksw_employee_ledger.source', 'bas')
        request, receipt = self._release('holding')
        inspection = self._valued(receipt, {0: 400})
        self.assertFalse(inspection.amanat_move_id)   # BAS is the source: nothing posted
        self.assertIn('2110019901', inspection.amanat_proposal)
        self.assertIn('400.00', inspection.amanat_proposal)

    def test_hand_in_credits_the_pool(self):
        request, receipt = self._release('holding')
        inspection = self._valued(receipt, {0: 400})
        move = inspection.amanat_move_id
        self.assertEqual(move.line_ids.filtered(lambda l: l.account_id == self.pool).credit, 400)
        self.assertEqual(move.line_ids.filtered(lambda l: l.account_id == self.acc_ahmed).debit, 400)

    def test_nothing_booked_before_the_ledger_start(self):
        self.env['ir.config_parameter'].sudo().set_param(
            'ksw_payroll_ledger.start_date', str(date.today() + timedelta(days=5)))
        request, receipt = self._release('holding')
        inspection = self._valued(receipt, {0: 400})
        self.assertFalse(inspection.amanat_move_id)
        self.assertIn('ledger posts from', inspection.amanat_error)


for _name in [n for n in dir(TestVehicleCustody) if n.startswith('test_')]:
    if _name not in TestAmanat.__dict__:
        setattr(TestAmanat, _name, None)
