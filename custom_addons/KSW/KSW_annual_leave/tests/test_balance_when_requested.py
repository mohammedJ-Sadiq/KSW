"""Balance when requested on an approved vacation that has not started
(KSWCO leave 5436, Dec 2026): the panel read 48.19 for a 24.62 balance.

KSWCO's Odoo build counts an approved leave as taken only once it starts
(``hr.leave.allocation._compute_leaves`` with ``ignore_future=True``); the
dev tree's does not, so these tests run with production's compute patched in.
"""
from datetime import date, timedelta

from odoo import fields
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


def _prod_compute_leaves(self):
    """hr.leave.allocation._compute_leaves as KSWCO's Odoo build has it."""
    date_from = fields.Date.today()
    consumed = self.employee_id._get_consumed_leaves(
        self.holiday_status_id, date_from, ignore_future=True)[0]
    for allocation in self:
        origin = allocation._origin
        data = consumed[origin.employee_id][origin.holiday_status_id][origin]
        allocation.max_leaves = data['max_leaves']
        allocation.leaves_taken = data['leaves_taken']
        allocation.virtual_remaining_leaves = data['virtual_remaining_leaves']


@tagged('post_install', '-at_install')
class TestBalanceWhenRequested(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.employee = cls.env['hr.employee'].create({'name': 'Balance Snapshot Driver'})
        cls.employee.current_version_id.write({
            'date_version': date(2025, 1, 1),
            'contract_date_start': date(2025, 1, 1),
            'wage': 2700.0,
        })
        cls.employee._compute_current_version_id()
        # The type ksw.annual.leave._sync_allocations allocates (KSWCO: 77,
        # which requires an allocation).
        cls.annual = cls.env['hr.leave.type'].search([('is_annual_leave', '=', True)], limit=1)
        cls.rec = cls.env['ksw.annual.leave'].sudo().create({'employee_id': cls.employee.id})
        cls.rec._refresh_accrual()

    def setUp(self):
        super().setUp()
        if not self.annual.requires_allocation:
            self.skipTest('the annual type here needs no allocation')

    def _as_on_kswco(self):
        # After the request exists: dev's create-time validity check is not
        # KSWCO's, only the balance reads are under test.
        self.patch(type(self.env['hr.leave.allocation']), '_compute_leaves', _prod_compute_leaves)

    def _leave(self, start, days, excess=False):
        vals = {
            'employee_id': self.employee.id,
            'holiday_status_id': self.annual.id,
            'request_date_from': start,
            'request_date_to': start + timedelta(days=days - 1),
        }
        if excess:
            vals['x_excess_days_accepted'] = True
        return self.env['hr.leave'].sudo().create(vals)

    def _approve(self, leave):
        self._as_on_kswco()
        leave.sudo().write({'state': 'validate'})
        self.env.invalidate_all()
        self.rec._refresh_accrual()

    def test_approved_vacation_not_started_reads_its_own_balance(self):
        balance = self.rec.remaining_balance
        self.assertGreater(balance, 10, 'Fixture needs a balance.')
        start = fields.Date.today() + timedelta(days=20)
        leave = self._leave(start, int(balance) + 20, excess=True)
        self.assertAlmostEqual(leave.x_annual_portion_days, balance, places=2)
        self.assertAlmostEqual(leave.x_balance_snapshot, balance, places=2)
        self._approve(leave)

        self.assertAlmostEqual(self.rec.leaves_taken, leave.number_of_days, places=2,
                               msg='Taken from approval, not from its first day.')
        self.assertAlmostEqual(leave.x_balance_at_request, balance, places=2,
                               msg='Not today\'s balance plus the request again.')
        self.assertIn('<span>Balance After</span><b>0</b>', str(leave.x_summary_html))

        second = self.env['hr.leave'].new({
            'employee_id': self.employee.id, 'holiday_status_id': self.annual.id,
            'request_date_from': start + timedelta(days=90),
            'request_date_to': start + timedelta(days=92)})
        self.assertLess(second._get_remaining_balance(second), 1,
                        'A second request is not offered the approved vacation again.')

    def test_unpaid_days_ahead_do_not_cut_the_accrual(self):
        accrued = self.rec.total_accrued_days
        start = fields.Date.today() + timedelta(days=20)
        leave = self._leave(start, int(self.rec.remaining_balance) + 20, excess=True)
        self.assertGreater(leave.x_unpaid_portion_days, 0)
        self._approve(leave)
        self.assertAlmostEqual(self.rec.total_accrued_days, accrued, places=4,
                               msg='The unpaid days have not happened yet.')
        Annual = self.env['ksw.annual.leave']
        last_day = leave.request_date_to
        self.assertAlmostEqual(Annual._unpaid_days_of(leave, last_day),
                               leave.x_unpaid_portion_days, places=4)
        self.assertEqual(Annual._unpaid_days_of(leave, start), 0)
