"""Only vacations, end of service, unpaid leave and extensions print the form
that is signed and filed. An excuse prints its minutes, sick leave its days
(Dec 2026, KSWCO request 5264: 1 h 55 min late, printed as "Days away 0.24"
with five signature boxes)."""
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

REPORT = 'KSW_annual_leave.action_report_leave_request'


@tagged('post_install', '-at_install')
class TestTimeOffPrint(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, leave_skip_state_check=True))
        calendar = cls.env['resource.calendar'].create({'name': 'Print Calendar', 'tz': 'Asia/Riyadh'})
        cls.manager = cls.env['hr.employee'].create({'name': 'Print Manager'})
        cls.hr = cls.env['hr.employee'].create({'name': 'Print HR'})
        cls.employee = cls.env['hr.employee'].create({
            'name': 'Print Driver', 'resource_calendar_id': calendar.id, 'tz': 'Asia/Riyadh'})
        cls.sick = cls._type('Print Sick (إجازة اختبار)', 'day')
        cls.hourly = cls._type('Print Hours', 'hour')

    @classmethod
    def _type(cls, name, unit):
        return cls.env['hr.leave.type'].create({
            'name': name, 'requires_allocation': False, 'leave_validation_type': 'both', 'request_unit': unit})

    def _leave(self, leave_type, date_from, date_to, **vals):
        return self.env['hr.leave'].sudo().create(dict({
            'employee_id': self.employee.id, 'holiday_status_id': leave_type.id,
            'request_date_from': date_from, 'request_date_to': date_to}, **vals))

    def _excuse(self, *lines):
        leave = self._leave(self.hourly, '2031-03-02', '2031-03-02', request_unit_hours=True,
                            request_hour_from=8, request_hour_to=10)
        self.env['hr.leave.attendance.line'].sudo().create([{
            'leave_id': leave.id, 'issue_type': kind, 'date': day, 'hour_from': start, 'hour_to': end,
            'accepted_minutes': accepted} for kind, day, start, end, accepted in lines])
        return leave

    def _html(self, leaves):
        return self.env['ir.actions.report']._render_qweb_html(REPORT, leaves.ids)[0].decode()

    def test_an_excuse_prints_its_minutes(self):
        leave = self._excuse(('late', '2031-03-02', 8, 8 + 115 / 60, 30))
        self.assertEqual(leave._ksw_time_off_measure(), 'minutes')
        data = leave._ksw_time_off_print_data()
        self.assertEqual(data['title_en'], 'Late Arrival Excuse')
        self.assertEqual((data['lines'][0]['from'], data['lines'][0]['to']), ('08:00', '09:55'))
        self.assertEqual((data['missed']['en'], data['excused']['en'], data['left']['en']),
                         ('1 h 55 min', '30 min', '1 h 25 min'))
        html = self._html(leave)
        self.assertIn('1 h 55 min', html)
        # Until it is approved the minutes are asked for, not excused.
        self.assertIn('Asked to excuse', html)
        self.assertNotIn('Not excused', html)
        for vacation_only in ('o_ksw_sign_block', 'Acknowledgement', 'Back at work', 'Balance', 'Days away'):
            self.assertNotIn(vacation_only, html)

    def test_an_approved_excuse_says_what_is_left_and_who_approved(self):
        leave = self._excuse(('late', '2031-03-02', 8, 9, 60), ('early_leave', '2031-03-04', 15.5, 16.5, 20))
        leave.sudo().write({'state': 'validate', 'first_approver_id': self.manager.id,
                            'second_approver_id': self.hr.id})
        html = self._html(leave)
        for text in ('Late Arrival and Early Leave Excuse', 'Not excused', '40 min', 'Print Manager', 'Print HR',
                     'No signature is needed'):
            self.assertIn(text, html)

    def test_a_night_shift_hour_is_a_clock_time(self):
        leave = self._excuse(('early_leave', '2031-03-02', 23.5, 1, 90))
        line = leave._ksw_time_off_print_data()['lines'][0]
        self.assertEqual((line['from'], line['to'], line['missed']), ('23:30', '01:00', '1 h 30 min'))

    def test_hours_print_from_and_to(self):
        leave = self._leave(self.hourly, '2031-03-03', '2031-03-03', request_unit_hours=True,
                            request_hour_from=9, request_hour_to=11.5)
        data = leave._ksw_time_off_print_data()
        self.assertEqual((data['measure'], data['hour_from'], data['hour_to']), ('hours', '09:00', '11:30'))
        self.assertIn('Time Off in Hours', self._html(leave))

    def test_days_print_under_the_type_in_both_languages(self):
        leave = self._leave(self.sick, '2031-03-09', '2031-03-11')
        data = leave._ksw_time_off_print_data()
        self.assertEqual((data['measure'], data['title_en'], data['title_ar']), ('days', 'Print Sick', 'إجازة اختبار'))
        html = self._html(leave)
        self.assertIn('Duration in days', html)
        self.assertNotIn('o_ksw_sign_block', html)

    def test_the_refuser_is_named(self):
        leave = self._leave(self.sick, '2031-03-16', '2031-03-16')
        leave.sudo().write({'state': 'refuse', 'second_approver_id': self.hr.id})
        html = self._html(leave)
        self.assertIn('Refused by', html)
        self.assertNotIn('Approved in the system', html)

    def test_vacations_keep_the_signed_form(self):
        annual = self.env['hr.leave.type'].search([('leave_validation_type', '=', 'annual_multi')], limit=1)
        vacation = annual and self.env['hr.leave'].sudo().search(
            [('x_request_kind', '=', 'vacation'), ('employee_id', '!=', False)], limit=1)
        if not vacation:
            self.skipTest('no vacation in this database')
        html = self._html(vacation)
        self.assertIn('o_ksw_sign_block', html)
        self.assertNotIn('o_ksw_time_off_doc', html)
        # Printed together, each keeps its own page.
        both = self._html(vacation | self._leave(self.sick, '2031-03-23', '2031-03-23'))
        self.assertIn('o_ksw_sign_block', both)
        self.assertIn('o_ksw_time_off_doc', both)

    def test_head_of_the_form_speaks_minutes(self):
        leave = self._excuse(('late', '2031-03-02', 8, 8.5, 30))
        head = str(leave.with_context(lang='en_US').x_summary_html)
        self.assertIn('<span>Time Missed</span><b>30 min</b>', head)
        self.assertNotIn('Back at Work', head)
