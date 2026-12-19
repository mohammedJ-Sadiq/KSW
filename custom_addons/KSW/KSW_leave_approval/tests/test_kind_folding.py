"""Grouped by Kind, the HR Manager sees other time off open and vacations
folded; everyone else keeps the list's default (Dec 2026)."""
from datetime import date

from odoo.service.model import call_kw
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestKindFolding(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.hr_manager = cls.env['res.users'].create({
            'name': 'Kind Folding HR Manager', 'login': 'kind_folding_hr_manager',
            'group_ids': [(6, 0, [cls.env.ref('base.group_user').id])]})
        cls.other = cls.env['res.users'].create({
            'name': 'Kind Folding Supervisor', 'login': 'kind_folding_supervisor',
            'group_ids': [(6, 0, [cls.env.ref('base.group_user').id])]})
        cls.env.company.sudo().x_hr_leave_manager_id = cls.hr_manager
        employee = cls.env['hr.employee'].create({'name': 'Kind Folding Driver'})
        sick = cls.env['hr.leave.type'].create({
            'name': 'Kind Folding Sick', 'requires_allocation': False,
            'leave_validation_type': 'both', 'request_unit': 'day'})
        cls.sick_leave = cls.env['hr.leave'].sudo().create({
            'employee_id': employee.id, 'holiday_status_id': sick.id,
            'request_date_from': date(2031, 4, 1), 'request_date_to': date(2031, 4, 2)})

    def _groups(self, user):
        # sudo after with_user: the uid decides, record rules are not under test.
        return self.env['hr.leave'].with_user(user).sudo().web_read_group(
            [('id', 'in', self.sick_leave.ids)], ['x_request_kind'],
            unfold_read_specification={'display_name': {}})['groups']

    def test_hr_manager_gets_other_time_off_open(self):
        group = next(g for g in self._groups(self.hr_manager) if g['x_request_kind'] == 'time_off')
        self.assertIn('__records', group, 'Other time off opens for the HR Manager.')
        self.assertTrue(self.env['hr.leave'].with_user(self.hr_manager)._ksw_folds_vacations())

    def test_others_get_their_groups_open(self):
        """Mojtaba's Waiting for Me came up as one folded Vacation group."""
        group = next(g for g in self._groups(self.other) if g['x_request_kind'] == 'time_off')
        self.assertIn('__records', group)
        self.assertFalse(self.env['hr.leave'].with_user(self.other)._ksw_folds_vacations())
        groups = self.env['hr.leave'].with_user(self.other).with_context(
            ksw_kind_groups=True, ksw_fold_vacations=False).sudo().formatted_read_group([], ['x_request_kind'])
        self.assertFalse(any(g.get('__fold') for g in groups), 'Nothing folded for anyone else.')

    def test_vacations_fold_for_the_hr_manager(self):
        groups = self.env['hr.leave'].with_user(self.hr_manager).with_context(
            ksw_kind_groups=True, ksw_fold_vacations=True).sudo().formatted_read_group([], ['x_request_kind'])
        fold = {g['x_request_kind']: g.get('__fold') for g in groups}
        if 'vacation' in fold:
            self.assertTrue(fold['vacation'])
        self.assertFalse(fold.get('time_off', False))

    def test_rpc_call_as_the_web_client_makes_it(self):
        """The client sends keyword arguments only: the override must stay a
        model method (KSWCO 2026-12-17: every grouped time-off list crashed)."""
        Leave = self.env['hr.leave'].with_user(self.hr_manager).sudo()
        result = call_kw(Leave, 'web_read_group', [], {
            'domain': [('id', 'in', self.sick_leave.ids)], 'groupby': ['x_request_kind'],
            'unfold_read_specification': {'display_name': {}}})
        self.assertTrue(result['groups'])
        result = call_kw(Leave, 'formatted_read_group', [], {
            'domain': [('id', 'in', self.sick_leave.ids)], 'groupby': ['x_request_kind']})
        self.assertTrue(result)
