from odoo import _, models
from odoo.tools import format_date


class HrLeave(models.Model):
    _inherit = 'hr.leave'

    # The step's own gate and method, as on the phone Time Off cards
    # (views/hr_leave_views.xml): one of them at most is true for a user.
    _KSW_STEP_APPROVE = [
        ('x_can_dm_approve', 'action_dm_approve'),
        ('x_can_hr_approve', 'action_hr_approve'),
        ('x_can_gm_initial_approve', 'action_gm_initial_approve'),
        ('x_can_acc_approve', 'action_acc_approve'),
        ('x_can_gm_final_approve', 'action_gm_final_approve'),
    ]

    def _ksw_todo_actions(self):
        """Swipe actions: the step's approve, and Refuse where the user may refuse
        (`can_refuse` already follows the KSW step and finalised-leave guards)."""
        result = {}
        for leave in self:
            for flag, method in self._KSW_STEP_APPROVE:
                if flag in leave._fields and leave[flag]:
                    actions = [{'method': method, 'label': _('Approve'), 'danger': False}]
                    if leave.can_refuse:
                        actions.insert(0, {'method': 'action_refuse', 'label': _('Refuse'), 'danger': True})
                    result[leave.id] = actions
                    break
        return result

    def _ksw_todo_subtitle(self):
        """Where the request stands in its chain."""
        self.ensure_one()
        field = self._fields.get('x_annual_approval_state')
        if field and self.x_annual_approval_state:
            return dict(field._description_selection(self.env)).get(self.x_annual_approval_state, '')
        return super()._ksw_todo_subtitle()

    def _ksw_has_outcome(self):
        return True

    def _ksw_outcome(self):
        """Type, days away, dates, and for annual leave the balance left after:
        "Annual Vacation · 13 days · 3 Sep – 15 Sep · balance after 9 days"."""
        self.ensure_one()
        start, end = self.request_date_from, self.request_date_to or self.request_date_from
        day = lambda d: format_date(self.env, d, date_format='d MMM')  # noqa: E731
        parts = [self.holiday_status_id.name, self.duration_display,
                 start and (day(start) if start == end else '%s – %s' % (day(start), day(end)))]
        if self._is_annual_leave(self) and 'x_balance_at_request' in self._fields:
            after = max(self.x_balance_at_request - self.number_of_days, 0.0)
            parts.append(_('balance after %s days', ('%.2f' % after).rstrip('0').rstrip('.') or '0'))
        return ' · '.join(p for p in parts if p)
