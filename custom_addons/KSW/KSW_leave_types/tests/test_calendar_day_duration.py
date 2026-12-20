from datetime import date

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCalendarDayDuration(TransactionCase):
    """Every day-based type counts its weekends, like annual leave."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        LeaveType = cls.env['hr.leave.type']
        # Standard 40 h calendar: Saturday and Sunday are off.
        calendar = cls.env.ref('resource.resource_calendar_std')
        cls.employee = cls.env['hr.employee'].create({
            'name': 'Calendar Days Emp', 'resource_calendar_id': calendar.id,
        })
        cls.marriage = LeaveType.create({
            'name': 'Test Marriage', 'requires_allocation': False,
            'request_unit': 'day',
        })
        cls.working_days = LeaveType.create({
            'name': 'Test Fingerprint', 'requires_allocation': False,
            'request_unit': 'day', 'x_counts_calendar_days': False,
        })

    def _leave(self, leave_type, start, end):
        return self.env['hr.leave'].sudo().create({
            'employee_id': self.employee.id,
            'holiday_status_id': leave_type.id,
            'request_date_from': start,
            'request_date_to': end,
        })

    def test_new_type_counts_calendar_days_by_default(self):
        self.assertTrue(self.marriage.x_counts_calendar_days)

    def test_weekend_inside_the_request_is_counted(self):
        """Mon 7 → Sun 13 Dec 2027: 7 calendar days, 5 working days."""
        leave = self._leave(self.marriage, date(2027, 12, 6), date(2027, 12, 12))
        self.assertEqual(leave.number_of_days, 7)
        self.assertGreater(leave.number_of_hours, 0)

    def test_unticked_type_keeps_working_days(self):
        leave = self._leave(
            self.working_days, date(2027, 12, 6), date(2027, 12, 12))
        self.assertEqual(leave.number_of_days, 5)

    def test_date_change_recounts(self):
        leave = self._leave(self.marriage, date(2027, 12, 6), date(2027, 12, 8))
        self.assertEqual(leave.number_of_days, 3)
        leave.write({'request_date_to': date(2027, 12, 12)})
        self.assertEqual(leave.number_of_days, 7)

    def test_get_durations_agrees_with_stored_days(self):
        """Core's 'expected to work N days' warning reads _get_durations."""
        leave = self._leave(self.marriage, date(2027, 12, 6), date(2027, 12, 12))
        self.assertEqual(leave._get_durations()[leave.id][0], 7)
        self.assertFalse(leave.leave_type_increases_duration)

    def test_own_rule_types_are_left_alone(self):
        LeaveType = self.env['hr.leave.type']
        annual = LeaveType.create({
            'name': 'Test Annual Rule', 'is_annual_leave': True,
            'requires_allocation': False,
        })
        attendance = LeaveType.create({
            'name': 'Test Attendance Rule', 'is_attendance_issue': True,
            'requires_allocation': False,
        })
        self.assertTrue(LeaveType._fields['x_counts_calendar_days'].default)
        Leave = self.env['hr.leave']
        self.assertTrue(Leave._has_own_duration_rule(annual))
        self.assertTrue(Leave._has_own_duration_rule(attendance))
        self.assertFalse(Leave._has_own_duration_rule(self.marriage))
