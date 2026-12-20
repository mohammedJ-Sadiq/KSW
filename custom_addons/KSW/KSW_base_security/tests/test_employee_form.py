from lxml import etree

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestEmployeeForm(TransactionCase):
    """Employees revision (Dec 2026): one Iqama per person and a form that reads by role."""

    def _form(self):
        arch = self.env['hr.employee'].get_views([(False, 'form')])['views']['form']['arch']
        return etree.fromstring(arch)

    def test_iqama_is_unique_among_active(self):
        Employee = self.env['hr.employee'].with_context(tracking_disable=True)
        first = Employee.create({'name': 'Iqama Owner', 'ssnid': '2999000111'})
        with self.assertRaises(ValidationError):
            Employee.create({'name': 'Iqama Clash', 'ssnid': '2999000111'})
        first.active = False
        Employee.create({'name': 'Iqama Reuse', 'ssnid': '2999000111'})

    def test_form_has_accounting_and_attendance_pages(self):
        form = self._form()
        accounting = form.xpath("//page[@name='ksw_accounting']")
        attendance = form.xpath("//page[@name='ksw_attendance']")
        self.assertTrue(accounting and attendance)
        if 'x_posting_group_id' in self.env['hr.employee']._fields:
            self.assertTrue(accounting[0].xpath(".//field[@name='x_posting_group_id']"))
        if 'x_is_attendance_sheet' in self.env['hr.employee']._fields:
            self.assertTrue(attendance[0].xpath(".//field[@name='x_is_attendance_sheet']"))

    def test_job_position_required_for_new_employee(self):
        job = self._form().xpath("//field[@name='job_id']")
        self.assertTrue(job)
        self.assertEqual(job[0].get('required'), 'not id')

    def test_unused_features_hidden(self):
        form = self._form()
        for name in ('resume', 'certification', 'received_badges'):
            for page in form.xpath("//page[@name='%s']" % name):
                self.assertEqual(page.get('invisible'), '1', name)
        menu = self.env.ref('hr_skills.hr_skill_learning_menu', raise_if_not_found=False)
        if menu:
            self.assertEqual(menu.group_ids, self.env.ref('base.group_no_one'))
