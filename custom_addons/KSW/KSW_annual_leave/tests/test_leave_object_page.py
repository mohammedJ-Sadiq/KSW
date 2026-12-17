"""The request as one object page (Dec 2026): the tabs from six modules
become sections on one page, the statusbars and ribbons give way to the next
line and the step track, and a section's figures show only when they have a
value or it is that section's step."""
from lxml import etree

from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestLeaveObjectPage(TransactionCase):

    def _arch(self):
        views = self.env['hr.leave'].get_views([(False, 'form')])
        return etree.fromstring(views['views']['form']['arch'])

    def test_tabs_become_sections(self):
        arch = self._arch()
        self.assertFalse(arch.xpath("//page[@name='hr_review']"), 'No tab is left to scroll sideways to.')
        names = arch.xpath("//div[hasclass('o_ksw_leave_section')]/@name")
        # decision_support is HR / Accounting / GM only (groups=), so not listed here.
        for name in ('hr_review', 'accounting_page', 'attachments_page'):
            self.assertIn(name, names)
        # Folded into the balance card and the step track.
        for name in ('balance_calculation', 'approval_trail'):
            section = arch.xpath("//div[hasclass('o_ksw_leave_section')][@name='%s']" % name)[0]
            self.assertEqual(section.get('invisible'), '1')

    def test_statusbars_and_ribbons_give_way(self):
        arch = self._arch()
        for bar in arch.xpath("//header/field[@widget='statusbar']"):
            self.assertTrue(bar.get('invisible', '').endswith('or id'))
        shown = [r for r in arch.xpath("//widget[@name='web_ribbon']") if r.get('invisible') != '1']
        self.assertEqual(len(shown), 1, 'Only the core Cancelled ribbon stays.')
        for button in arch.xpath('//header//button[@string]'):
            self.assertTrue(button.get('string')[0].isalnum(), button.get('string'))

    def test_empty_figures_hide_outside_their_step(self):
        arch = self._arch()
        penalty = arch.xpath("//div[@name='hr_review']//field[@name='x_penalty_amount']")[0]
        self.assertIn('not x_penalty_amount', penalty.get('invisible'))
        self.assertIn("'pending_hr'", penalty.get('invisible'))
        ticket = arch.xpath("//div[@name='accounting_page']//field[@name='x_flight_ticket_amount']")[0]
        self.assertIn("'pending_acc'", ticket.get('invisible'))

    def test_print_lists_every_entered_figure(self):
        """The Time Off Request is the reference for later revisions: every
        figure the approvers entered is on it, signed as it reaches the pay."""
        leave = self.env['hr.leave'].search([('x_annual_approval_state', '!=', False)], limit=1)
        if not leave:
            self.skipTest('no chain request in this database')
        leave.sudo().write({'x_penalty_amount': 125.0, 'x_penalty_description': 'Late return',
                            'x_flight_ticket_amount': 900.0})
        items = leave._ksw_request_print_data()['items']
        amounts = {(i['label'].split(' · ')[0], i['amount']) for i in items}
        self.assertIn(('Penalty', -125.0), amounts)
        self.assertIn(('Flight ticket', 900.0), amounts)
        self.env['ir.actions.report']._render_qweb_html('KSW_annual_leave.action_report_leave_request', leave.ids)

    def test_head_shows_nationality_on_any_request(self):
        """Not only annual / EOS: every request's head says the employee's
        nationality, and a blank one shows as a gap."""
        calendar = self.env['resource.calendar'].create({'name': 'Head Calendar', 'tz': 'Asia/Riyadh'})
        employee = self.env['hr.employee'].create({
            'name': 'Head Nationality Driver', 'resource_calendar_id': calendar.id,
            'tz': 'Asia/Riyadh', 'country_id': self.env.ref('base.in').id})
        sick = self.env['hr.leave.type'].create({
            'name': 'Head Sick Leave', 'requires_allocation': False,
            'leave_validation_type': 'no_validation', 'request_unit': 'day'})
        leave = self.env['hr.leave'].with_context(tracking_disable=True).create({
            'employee_id': employee.id, 'holiday_status_id': sick.id,
            'request_date_from': '2031-03-02', 'request_date_to': '2031-03-03'})
        self.assertIn('Nationality: India', str(leave.x_summary_html))
        employee.sudo().write({'country_id': False})
        leave.invalidate_recordset()
        self.assertIn('Nationality: —', str(leave.x_summary_html))
