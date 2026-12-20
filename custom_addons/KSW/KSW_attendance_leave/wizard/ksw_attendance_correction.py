# -*- coding: utf-8 -*-
"""Correct Attendance: the one way a person changes hr.attendance (Dec 2026).

A missed punch or a device clock error is corrected here, with a reason;
the old and new times, minutes and deduction go to the chatter. Never on
your own attendance, never in a month whose payslip is paid (the row's
`_ksw_change_denial`). SAP and Oracle keep the raw event and record a
correction with its reason the same way.
"""
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class KswAttendanceCorrection(models.TransientModel):
    _name = 'ksw.attendance.correction'
    _description = 'Correct Attendance'

    mode = fields.Selection([
        ('correct', 'Correct the times'),
        ('add', 'Add a missing day'),
        ('remove', 'Remove a duplicate row'),
    ], string='Change', required=True, default='correct')
    attendance_id = fields.Many2one('hr.attendance', string='Attendance', readonly=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
    check_in = fields.Datetime(string='Check In')
    check_out = fields.Datetime(string='Check Out')
    reason = fields.Text(string='Reason', help='Why the attendance is changed. Kept on the record.')
    current_summary = fields.Char(string='Now', compute='_compute_effect')
    effect_html = fields.Html(compute='_compute_effect', sanitize=False)

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        att = self.env['hr.attendance'].browse(self.env.context.get('default_attendance_id'))
        if att:
            vals.update({'mode': 'correct', 'employee_id': att.employee_id.id,
                         'check_in': att.check_in, 'check_out': att.check_out})
        else:
            vals['mode'] = 'add'
        return vals

    def _preview(self):
        """(late, early, absent) the new times would give, as the device download computes them."""
        self.ensure_one()
        if self.mode == 'remove' or not (self.employee_id and self.check_in and self.check_out):
            return None
        if self.check_out < self.check_in:
            return None
        data = self.env['biometric.schedule.helper'].sudo().calculate_worked_time(
            self.check_in, self.check_out, self.employee_id.sudo())
        late, early = data['late_minutes'], data['early_leave_minutes']
        if self.employee_id.sudo().resource_calendar_id.x_skip_attendance_issues:
            late = early = 0.0
        return late, early, data.get('is_absent', False)

    @api.depends('mode', 'attendance_id', 'employee_id', 'check_in', 'check_out')
    @api.depends_context('lang')
    def _compute_effect(self):
        for wiz in self:
            att = wiz.attendance_id.sudo()
            wiz.current_summary = att._ksw_summary() if att else ''
            preview = wiz._preview()
            yes, no = self.env._('Yes'), self.env._('No')
            rows = []
            if att:
                rows.append((self.env._('Late (min)'), int(att.x_net_late_minutes or 0), None))
                rows.append((self.env._('Early (min)'), int(att.x_net_early_leave_minutes or 0), None))
                rows.append((self.env._('Absent'), yes if att.x_is_absent else no, None))
            if preview:
                late, early, absent = preview
                after = {self.env._('Late (min)'): int(late), self.env._('Early (min)'): int(early),
                         self.env._('Absent'): yes if absent else no}
                rows = [(label, now, after.get(label)) for label, now, _x in rows] or [
                    (label, '', value) for label, value in after.items()]
            elif wiz.mode == 'remove' and att:
                rows = [(label, now, self.env._('removed')) for label, now, _x in rows]
            if not rows:
                wiz.effect_html = False
                continue
            body = Markup('')
            for label, now, after in rows:
                changed = after is not None and str(after) != str(now)
                body += Markup('<tr class="%(c)s"><td>%(l)s</td><td class="text-end">%(n)s</td>'
                               '<td class="text-end">%(a)s</td></tr>') % {
                    'c': 'is_changed' if changed else '', 'l': label, 'n': now,
                    'a': '' if after is None else after}
            wiz.effect_html = Markup(
                '<table class="o_ksw_plan"><thead><tr><th></th><th class="text-end">%(n)s</th>'
                '<th class="text-end">%(a)s</th></tr></thead><tbody>%(b)s</tbody></table>'
                '<div class="text-muted small mt-1">%(note)s</div>') % {
                'n': self.env._('Now'), 'a': self.env._('After'), 'b': body,
                'note': self.env._('The deduction follows these minutes when the change is saved.')}

    def action_confirm(self):
        self.ensure_one()
        reason = (self.reason or '').strip()
        if not reason:
            raise UserError(_('Write why the attendance is changed: it stays on the record.'))
        Att = self.env['hr.attendance'].sudo().with_context(ksw_attendance_system=True)
        user = self.env.user
        if self.mode == 'add':
            if not (self.check_in and self.check_out) or self.check_out < self.check_in:
                raise UserError(_('Enter a check-in and a later check-out.'))
            att = Att.create({'employee_id': self.employee_id.id, 'check_in': self.check_in,
                              'check_out': self.check_out})
            denial = att.with_env(self.env)._ksw_change_denial()
            if denial:
                raise UserError(denial)
            before = _('no attendance')
        else:
            att = self.attendance_id
            if not att:
                raise UserError(_('Choose the attendance to change.'))
            denial = att._ksw_change_denial()
            if denial:
                raise UserError(denial)
            before = att.sudo()._ksw_summary()
        if self.mode == 'remove':
            emp = att.sudo().employee_id
            day = att.sudo().check_in
            emp.message_post(body=Markup(
                '<strong>%(t)s</strong><br/><b>%(d)s</b> %(day)s · %(was)s<br/><b>%(r)s</b> %(reason)s') % {
                't': self.env._('Attendance row removed'), 'd': self.env._('Day:'),
                'day': fields.Date.to_string(day.date()) if day else '', 'was': before,
                'r': self.env._('Reason:'), 'reason': reason}, subtype_xmlid='mail.mt_note')
            att.sudo().with_context(ksw_attendance_system=True).unlink()
            return {'type': 'ir.actions.act_window_close'}
        if not (self.check_in and self.check_out) or self.check_out < self.check_in:
            raise UserError(_('Enter a check-in and a later check-out.'))
        att.sudo()._ksw_apply_times(self.check_in, self.check_out)
        after = att.sudo()._ksw_summary()
        title = self.env._('Attendance added') if self.mode == 'add' else self.env._('Attendance corrected')
        att.sudo().message_post(body=Markup(
            '<strong>%(t)s</strong><br/><b>%(by)s</b> %(user)s<br/><b>%(r)s</b> %(reason)s<br/>'
            '<b>%(w)s</b> %(before)s<br/><b>%(n)s</b> %(after)s') % {
            't': title, 'by': self.env._('By:'), 'user': user.name, 'r': self.env._('Reason:'), 'reason': reason,
            'w': self.env._('Was:'), 'before': before, 'n': self.env._('Now:'), 'after': after},
            subtype_xmlid='mail.mt_note')
        return {'type': 'ir.actions.act_window_close'}
