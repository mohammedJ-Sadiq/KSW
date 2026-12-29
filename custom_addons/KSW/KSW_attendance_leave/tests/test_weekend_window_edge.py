# -*- coding: utf-8 -*-
"""A weekend is judged whole, wherever the checked period starts or ends.

The nightly job re-checks a sliding period of days.  When that period began
on the Saturday of a 40h week (Friday and Saturday off), the job saw
"Saturday alone", took Friday for the workday before it, and deleted the
granted Saturday of anybody absent on Sunday, although Thursday was worked
(KSWCO, Sat 12 Dec 2026).

Weekend block Fri 6 + Sat 7 Mar 2026; workdays around it Thu 5 and Sun 8.
"""
from datetime import date, datetime as dt

from odoo.tests.common import TransactionCase

THU, FRI, SAT, SUN = (date(2026, 3, d) for d in (5, 6, 7, 8))


class TestWeekendWindowEdge(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sync = cls.env['biometric.attendance.sync']
        cls.emp_40 = cls._employee('Edge 40', ['0', '1', '2', '3', '6'])
        cls.emp_48 = cls._employee('Edge 48', ['0', '1', '2', '3', '5', '6'])

    @classmethod
    def _employee(cls, name, workdays):
        group = cls.env['resource.calendar.group'].create({'name': name})
        cls.env['resource.calendar.group.line'].create([{
            'name': 'W%s' % day, 'calendar_group_id': group.id,
            'dayofweek': day, 'day_period': 'full_day',
            'hour_from': 8.0, 'hour_to': 16.0,
        } for day in workdays])
        calendar = cls.env['resource.calendar'].create({
            'name': name, 'tz': 'Asia/Riyadh',
            'calendar_group_ids': [(4, group.id)],
        })
        return cls.env['hr.employee'].create({
            'name': name, 'resource_calendar_id': calendar.id,
            'main_calendar_id': calendar.id,
        })

    def _punch(self, emp, *days):
        for day in days:
            self.env['hr.attendance'].create({
                'employee_id': emp.id,
                'check_in': dt(day.year, day.month, day.day, 5, 0),
                'check_out': dt(day.year, day.month, day.day, 13, 0),
            })

    def _run(self, emp, first, last, **kw):
        return self.sync._generate_weekend_records(
            emp, first, last, commit=False, **kw)

    def _granted(self, emp):
        return {a.check_in.date() for a in self.env['hr.attendance'].search([
            ('employee_id', '=', emp.id), ('x_is_weekend', '=', True)])}

    def test_period_starting_on_saturday_keeps_it(self):
        """Thursday worked, Sunday absent: Saturday stays."""
        self._punch(self.emp_40, THU)
        self._run(self.emp_40, THU, SUN)
        self.assertEqual(self._granted(self.emp_40), {FRI, SAT})
        result = self._run(self.emp_40, SAT, date(2026, 3, 14))
        self.assertEqual(result['revoked'], 0)
        self.assertEqual(self._granted(self.emp_40), {FRI, SAT})

    def test_period_starting_on_saturday_grants_it(self):
        """Thursday's proof arrived late: Saturday alone can still be granted,
        and the days outside the checked period are left alone."""
        self._punch(self.emp_40, THU)
        self._run(self.emp_40, SAT, SUN)
        self.assertEqual(self._granted(self.emp_40), {SAT})

    def test_period_ending_on_friday_keeps_it(self):
        """The mirror: Thursday absent, Sunday worked: Friday stays."""
        self._punch(self.emp_40, SUN)
        self._run(self.emp_40, THU, SUN)
        self.assertEqual(self._granted(self.emp_40), {FRI, SAT})
        result = self._run(self.emp_40, date(2026, 3, 1), FRI)
        self.assertEqual(result['revoked'], 0)
        self.assertEqual(self._granted(self.emp_40), {FRI, SAT})

    def test_any_period_gives_the_same_answer(self):
        """Every start and end around the weekend, each proof of work."""
        starts = [date(2026, 3, d) for d in range(2, 8)]
        ends = [date(2026, 3, d) for d in range(6, 13)]
        for proof, expected in (((THU,), {FRI, SAT}), ((SUN,), {FRI, SAT}),
                                ((date(2026, 3, 4),), set())):
            emp = self._employee('Edge %s' % proof, ['0', '1', '2', '3', '6'])
            self._punch(emp, *proof)
            self._run(emp, THU, SUN)
            self.assertEqual(self._granted(emp), expected)
            for first in starts:
                for last in ends:
                    if first <= last:
                        # Up to the Friday after, which has its own workdays.
                        result = self._run(emp, first, last, dry_run=True)
                        self.assertEqual(
                            result, {'created': 0, 'revoked': 0},
                            '%s to %s, worked %s' % (first, last, proof))

    def test_unearned_weekend_still_lost(self):
        """Both workdays missed: no grant, and a stale one is removed."""
        self._punch(self.emp_40, THU)
        self._run(self.emp_40, THU, SUN)
        self.env['hr.attendance'].search([
            ('employee_id', '=', self.emp_40.id),
            ('x_is_weekend', '=', False)]).unlink()
        self._run(self.emp_40, SAT, SUN)
        self.assertEqual(self._granted(self.emp_40), {FRI})
        self._run(self.emp_40, THU, SUN)
        self.assertFalse(self._granted(self.emp_40))

    def test_one_day_weekend_unchanged(self):
        """48h week: Friday between a worked Saturday and an absent Thursday."""
        self._punch(self.emp_48, SAT)
        self._run(self.emp_48, FRI, SAT)
        self.assertEqual(self._granted(self.emp_48), {FRI})

    def test_employee_without_workdays(self):
        """No workday on the schedule: the search for one ends."""
        emp = self._employee('Edge none', [])
        self.assertEqual(self._run(emp, FRI, SUN), {'created': 0, 'revoked': 0})
