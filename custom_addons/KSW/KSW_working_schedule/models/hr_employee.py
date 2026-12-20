from datetime import timedelta

from odoo import api, fields, models


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    main_calendar_id = fields.Many2one(
        'resource.calendar',
        string='Main Work Schedule',
        groups='hr.group_hr_user',
        domain="[('is_temp_schedule', '=', False)]",
        help='The main work schedule for the employee, used for attendance analysis',
    )

    temp_calendar_id = fields.Many2one(
        'resource.calendar',
        string='Temporary Work Schedule',
        groups='hr.group_hr_user',
        domain="[('is_temp_schedule', '=', True)]",
        help='The temporary work schedule for the employee, used for attendance analysis',
    )

    # ------------------------------------------------------------------
    # General working-schedule infrastructure:
    # Override _get_calendar_attendances to fall back to
    # resource.calendar.group.line when standard attendance_ids are empty.
    # This bridges calendar_group_ids into the standard Odoo API so that
    # _get_consumed_leaves, _attendance_intervals_batch, and any other
    # internal that relies on resource.calendar.attendance still works
    # correctly for our custom schedule setup.
    # ------------------------------------------------------------------

    def _get_calendar_attendances(self, date_from, date_to):
        """Fall back to calendar_group_ids when attendance_ids is empty."""
        result = super()._get_calendar_attendances(date_from, date_to)

        # If the standard method returned something meaningful, keep it.
        if result.get('days', 0) > 0 or result.get('hours', 0) > 0:
            return result

        # Standard attendance_ids are empty — compute from group lines
        self.ensure_one()
        calendar = self.resource_calendar_id or self.company_id.resource_calendar_id
        if not calendar or not calendar.calendar_group_ids:
            return result

        all_lines = calendar.calendar_group_ids.mapped('line_ids').filtered(
            lambda l: l.day_period != 'break'
        )
        if not all_lines:
            return result

        break_lines = calendar.calendar_group_ids.mapped('line_ids').filtered(
            lambda l: l.day_period == 'break'
        )
        work_weekdays = set(int(d) for d in all_lines.mapped('dayofweek'))

        start = date_from.date() if hasattr(date_from, 'date') else date_from
        end = date_to.date() if hasattr(date_to, 'date') else date_to

        total_days = 0
        total_hours = 0.0
        current = start
        while current <= end:
            if current.weekday() in work_weekdays:
                day_lines = all_lines.filtered(
                    lambda l, d=current: (not l.start_date or l.start_date <= d)
                                         and (not l.end_date or l.end_date >= d)
                                         and l.dayofweek == str(d.weekday())
                )
                if day_lines:
                    day_work = day_lines._duration_hours()
                    day_break_lines = break_lines.filtered(
                        lambda l, d=current: (not l.start_date or l.start_date <= d)
                                             and (not l.end_date or l.end_date >= d)
                                             and l.dayofweek == str(d.weekday())
                    )
                    day_break = day_break_lines._duration_hours()
                    total_days += 1
                    total_hours += day_work - day_break
            current += timedelta(days=1)

        return {'days': total_days, 'hours': total_hours}

    # ------------------------------------------------------------------
    # Sync main_calendar_id → resource_calendar_id (Working Schedule)
    # ------------------------------------------------------------------

    # The two must stay one value: attendance reads main_calendar_id, time off
    # reads the contract's resource_calendar_id.  When they differ, attendance
    # charges a day that no time off can cover — a Saturday on the 44 h
    # schedule counted 0 days on the 40 h one and core refused to validate the
    # leave (KSWCO leave 5406, Dec 2026).  The server cannot tell a contract
    # schedule the user chose from the one the form fills in by default, so
    # the main schedule wins whenever it is given.

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('main_calendar_id'):
                vals['resource_calendar_id'] = vals['main_calendar_id']
        employees = super().create(vals_list)
        return employees

    def write(self, vals):
        if vals.get('main_calendar_id'):
            vals['resource_calendar_id'] = vals['main_calendar_id']
        elif 'main_calendar_id' in vals and 'resource_calendar_id' not in vals:
            vals['resource_calendar_id'] = False
        res = super().write(vals)
        if vals.get('resource_calendar_id') and 'main_calendar_id' not in vals:
            # The contract schedule edited on its own: carry it to the main
            # schedule of employees that use one, or the two drift apart.
            followers = self.sudo().filtered(
                lambda e: e.main_calendar_id
                and e.main_calendar_id.id != vals['resource_calendar_id'])
            if followers:
                followers.write({'main_calendar_id': vals['resource_calendar_id']})
        return res

    @api.model
    def _ksw_repair_contract_schedules(self):
        """Put the main schedule on every contract that drifted from it, and
        recount the open time off of those employees on the corrected
        schedule.  Returns ``(employees, leaves)`` repaired.

        Annual and end-of-service requests are left alone: their duration is
        stamped from the balance at request time (Odoo 19 Pitfalls #33).
        Approved requests are left alone too: they are history.
        """
        employees = self.sudo().search([('main_calendar_id', '!=', False)]).filtered(
            lambda e: e.resource_calendar_id != e.main_calendar_id)
        Leave = self.env.get('hr.leave')
        leaves = Leave.browse() if Leave is not None else None
        if not employees:
            return employees, leaves
        for employee in employees:
            employee.write({'resource_calendar_id': employee.main_calendar_id.id})
        if Leave is not None:
            leaves = Leave.sudo().search([
                ('employee_id', 'in', employees.ids),
                ('state', 'in', ['draft', 'confirm', 'validate1']),
            ]).filtered(lambda l: not any(
                flag in l.holiday_status_id._fields and l.holiday_status_id[flag]
                for flag in ('is_annual_leave', 'is_eos_leave')))
            if leaves:
                # A leave's calendar, hours and duration are stored computes
                # that depend on employee_id, not on the contract; say the
                # employee changed so the whole chain is recomputed.
                leaves.modified(['employee_id'])
                self.env.flush_all()
        return employees, leaves

    def _compute_leave_status(self):
        """Override to fall back to the leave's date_to when
        _get_first_working_interval returns None (no attendance_ids)."""
        super()._compute_leave_status()
        for employee in self:
            if employee.is_absent and not employee.leave_date_to:
                # Find the current validated leave
                holiday = self.env['hr.leave'].sudo().search([
                    ('employee_id', '=', employee.id),
                    ('date_from', '<=', fields.Datetime.now()),
                    ('date_to', '>=', fields.Datetime.now()),
                    ('holiday_status_id.time_type', '=', 'leave'),
                    ('state', '=', 'validate'),
                ], limit=1)
                if holiday:
                    employee.leave_date_to = holiday.date_to.date()
