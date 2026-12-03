"""A salary-derived component counts hours or days.

The divisor is what makes one unit worth something, so the unit proposes it
and a check refuses a pair that disagrees: a day priced at an hour's
divisor would pay one eighth of a day.
"""
from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form

from .test_pay_entry import PayEntryCommon


class TestWageUnit(PayEntryCommon):

    def _day_component(self, **vals):
        return self.env['ksw.pay.component'].sudo().create(dict({
            'name': 'Day of Salary', 'code': 'TEST_DAY',
            'calculation': 'wage_rate', 'wage_unit': 'day',
            'divisor': 30.0, 'factor': 1.0, 'qty_label': 'Days',
        }, **vals))

    def test_01_overtime_stays_in_hours(self):
        self.assertEqual(self.c_overtime.wage_unit, 'hour')

    def test_02_days_pay_a_day_of_salary(self):
        """7200 / 30 x 1.0 x 2 days = 480."""
        entry = self._entry(self._batch(component=self._day_component()),
                            quantity=2.0)
        self.assertAlmostEqual(entry.rate, 240.0, places=4)
        self.assertAlmostEqual(entry.amount, 480.0, places=2)

    def test_03_explanation_speaks_in_days(self):
        entry = self._entry(self._batch(component=self._day_component()),
                            quantity=2.0)
        self.assertIn('daily rate', entry.explanation)
        self.assertNotIn('hourly', entry.explanation)

    def test_04_unit_proposes_divisor_and_label(self):
        with Form(self.env['ksw.pay.component'].sudo()) as form:
            form.name = 'Form Day'
            form.code = 'TEST_FORM_DAY'
            form.calculation = 'wage_rate'
            form.wage_unit = 'day'
            self.assertEqual(form.divisor, 30.0)
            self.assertEqual(form.qty_label, 'Days')
            form.qty_label = 'Working Days'
            form.wage_unit = 'hour'
            self.assertEqual(form.divisor, 240.0)
            # A label somebody typed is not replaced.
            self.assertEqual(form.qty_label, 'Working Days')
            form.wage_unit = 'day'

    def test_05_day_unit_with_hour_divisor_is_refused(self):
        with self.assertRaises(ValidationError):
            self._day_component(divisor=240.0)

    def test_06_hour_unit_with_day_divisor_is_refused(self):
        with self.assertRaises(ValidationError):
            self._day_component(wage_unit='hour', divisor=30.0)

    def test_07_used_component_keeps_its_unit(self):
        self._entry(self._batch(), quantity=4.0)
        with self.assertRaises(UserError):
            self.c_overtime.write({'wage_unit': 'day', 'divisor': 30.0})

    def test_08_unused_component_may_change_unit(self):
        comp = self._day_component()
        comp.write({'wage_unit': 'hour', 'divisor': 240.0})
        self.assertEqual(comp.wage_unit, 'hour')
