# -*- coding: utf-8 -*-
"""A rest day says "paid" only when a payslip pays it.

KSWCO, Dec 2026: vacation paid up to Thu 3 Dec, back on Sun 6 Dec. The payslip
started on the return, so nothing paid Fri 4 and Sat 5, while the employee's
attendance said "Rest day (paid)" for both.

March 2026: vacation to Thu 5, rest days Fri 6 and Sat 7, back on Sun 8.
"""
from datetime import date, datetime

from odoo.addons.KSW_payroll.tests.test_prorated_pay_period import _ProratedCommon

LEFT, LAST = date(2026, 2, 22), date(2026, 3, 5)
FRI, SAT, SUN = date(2026, 3, 6), date(2026, 3, 7), date(2026, 3, 8)


class TestUnpaidRestDayLabel(_ProratedCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.emp = cls._employee('Rest Day Label')

    def _rest(self, day, emp=None):
        return self.env['hr.attendance'].create({
            'employee_id': (emp or self.emp).id,
            'check_in': datetime(day.year, day.month, day.day, 5, 0),
            'check_out': datetime(day.year, day.month, day.day, 13, 30),
            'x_is_weekend': True, 'x_weekend_granted': True,
        })

    def _away(self, ret_state='on_vacation', ret_date=None, **kw):
        return self._leave_sql(self.emp, LEFT, LAST, state='validate', chain='approved',
                               ret_state=ret_state, ret_date=ret_date, **kw)

    def _status(self, *rows):
        self.env.flush_all()
        self.env.invalidate_all()
        return [row.x_day_status for row in rows]

    def test_label_follows_the_return(self):
        """Granted first, return confirmed later; then moved and taken back."""
        leave = self._away()
        fri, sat, after = self._rest(FRI), self._rest(SAT), self._rest(date(2026, 3, 13))
        self.assertEqual(self._status(fri, sat, after), ['rest', 'rest', 'rest'])
        leave.sudo().write({'x_return_date': SUN, 'x_return_state': 'hr_confirmed'})
        self.assertEqual(self._status(fri, sat, after), ['rest_unpaid', 'rest_unpaid', 'rest'])
        self.assertFalse(fri.x_is_exception, 'nothing for the employee to correct')
        leave.sudo().write({'x_return_date': SAT})
        self.assertEqual(self._status(fri, sat), ['rest_unpaid', 'rest'])
        leave.sudo().write({'x_return_state': 'on_vacation'})
        self.assertEqual(self._status(fri, sat), ['rest', 'rest'])

    def test_label_when_granted_after_the_confirmation(self):
        self._away('hr_confirmed', SUN)
        self.assertEqual(self._status(self._rest(FRI), self._rest(SAT)), ['rest_unpaid'] * 2)

    def test_rest_day_inside_the_vacation_stays_paid(self):
        """The vacation balance pays its rest days."""
        self._away('hr_confirmed', SUN)
        self.assertEqual(self._status(self._rest(date(2026, 2, 27))), ['rest'])

    def test_somebody_else_is_not_touched(self):
        self._away('hr_confirmed', SUN)
        self.assertEqual(self._status(self._rest(FRI, self._employee('Rest Day Other'))), ['rest'])

    def test_label_and_payslip_agree(self):
        """Every return date from the day after the leave: the days the payslip
        leaves out after the leave are exactly those said not paid."""
        first, last = date(2026, 3, 1), date(2026, 3, 31)
        for back in (FRI, SAT, SUN):
            emp = self.emp = self._employee('Rest Day %s' % back)
            self._away('hr_confirmed', back)
            rests = [self._rest(FRI), self._rest(SAT)]
            self._attend(emp, SUN, last)
            slip = self._slip(emp, first, last)
            slip.compute_sheet()
            unpaid = self._status(*rests).count('rest_unpaid')
            off = sum(self._wd(slip, 'OFF_PERIOD').mapped('number_of_days'))
            self.assertEqual(off, LAST.day + unpaid, 'back on %s' % back)
            self.assertFalse(self._wd(slip, 'ATT_ABS'), 'back on %s' % back)

    def test_return_in_a_later_month_is_paid(self):
        """The leave ended in February, back on Sun 8 March: March's payslip
        does not overlap the leave, reads the rest day and pays it."""
        self._leave_sql(self.emp, date(2026, 2, 1), date(2026, 2, 28), state='validate',
                        chain='approved', ret_state='hr_confirmed', ret_date=SUN)
        self.assertEqual(self._status(self._rest(FRI)), ['rest'])
        slip = self._slip(self.emp, date(2026, 3, 1), date(2026, 3, 31))
        slip.compute_sheet()
        self.assertFalse(self._wd(slip, 'OFF_PERIOD'))
