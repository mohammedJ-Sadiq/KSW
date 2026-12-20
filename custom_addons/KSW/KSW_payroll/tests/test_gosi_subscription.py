import importlib.util
import os

from odoo.exceptions import ValidationError
from odoo.tests import Form, TransactionCase, tagged

_MIGRATION = os.path.join(os.path.dirname(__file__), '..', 'migrations', '19.0.1.36.0', 'post-migrate.py')


@tagged('post_install', '-at_install')
class TestGosiSubscription(TransactionCase):
    """GOSI Subscribed replaces the empty nationality (Dec 2026)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sa = cls.env.ref('base.sa')
        cls.eg = cls.env.ref('base.eg')
        cls.rule = cls.env.ref('KSW_payroll.hr_rule_gosi')
        cls.Employee = cls.env['hr.employee'].with_context(tracking_disable=True)

    def _gosi_rule_applies(self, employee):
        localdict = {'employee': employee, 'payslip': self.env['hr.payslip']}
        return bool(self.rule._satisfy_condition(localdict))

    def test_saudi_subscribed_is_deducted(self):
        emp = self.Employee.create({'name': 'GOSI Saudi', 'country_id': self.sa.id})
        self.assertTrue(emp.x_gosi_subscribed, "subscribed by default")
        self.assertTrue(emp.x_gosi_applies)
        self.assertTrue(self._gosi_rule_applies(emp))

    def test_saudi_not_subscribed_keeps_nationality_and_is_not_deducted(self):
        emp = self.Employee.create({'name': 'GOSI Saudi Off', 'country_id': self.sa.id,
                                    'x_gosi_subscribed': False})
        self.assertEqual(emp.country_id, self.sa)
        self.assertFalse(emp.x_gosi_applies)
        self.assertFalse(self._gosi_rule_applies(emp))

    def test_non_saudi_is_never_deducted(self):
        emp = self.Employee.create({'name': 'GOSI Expat', 'country_id': self.eg.id})
        self.assertFalse(emp.x_gosi_applies)
        self.assertFalse(self._gosi_rule_applies(emp))

    def test_migration_keeps_payroll_unchanged(self):
        blank_id = self.Employee.create({'name': 'GOSI Blank National', 'ssnid': '1099887766'})
        blank_iqama = self.Employee.create({'name': 'GOSI Blank Iqama', 'ssnid': '2099887766'})
        saudi = self.Employee.create({'name': 'GOSI Set Saudi', 'country_id': self.sa.id})
        before = {e: self._gosi_rule_applies(e) for e in blank_id | blank_iqama | saudi}
        spec = importlib.util.spec_from_file_location('ksw_gosi_migration', _MIGRATION)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(self.env.cr, '19.0.1.35.0')
        self.env.invalidate_all()
        self.assertEqual(blank_id.country_id, self.sa, "a National ID (starts with 1) is a Saudi")
        self.assertFalse(blank_id.x_gosi_subscribed)
        self.assertFalse(blank_iqama.country_id, "an Iqama holder stays on the Missing Nationality list")
        self.assertTrue(saudi.x_gosi_subscribed, "an employee with a nationality is untouched")
        for emp, applied in before.items():
            self.assertEqual(self._gosi_rule_applies(emp), applied, emp.name)

    def test_picking_saudi_ticks_gosi_and_hr_may_untick(self):
        emp = self.Employee.create({'name': 'GOSI Picked', 'x_gosi_subscribed': False})
        with Form(emp) as form:
            form.country_id = self.sa
            self.assertTrue(form.x_gosi_subscribed, "picking Saudi ticks GOSI Subscribed")
            form.x_gosi_subscribed = False
        self.assertEqual(emp.country_id, self.sa)
        self.assertFalse(emp.x_gosi_subscribed, "HR's untick is kept")
        self.assertFalse(self._gosi_rule_applies(emp))
        with Form(emp) as form:
            form.country_id = self.eg
            self.assertFalse(form.x_gosi_subscribed, "another nationality leaves the box alone")


@tagged('post_install', '-at_install')
class TestUniqueEmployeeNo(TransactionCase):

    def test_employee_no_is_unique_among_active(self):
        Employee = self.env['hr.employee'].with_context(tracking_disable=True)
        first = Employee.create({'name': 'No Owner', 'x_employee_no': 'T-90611'})
        with self.assertRaises(ValidationError):
            Employee.create({'name': 'No Clash', 'x_employee_no': 'T-90611'})
        first.active = False
        Employee.create({'name': 'No Reuse', 'x_employee_no': 'T-90611'})
