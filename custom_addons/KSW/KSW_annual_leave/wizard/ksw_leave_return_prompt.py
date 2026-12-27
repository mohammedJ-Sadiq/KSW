from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import format_date
from odoo.addons.KSW_form_guide import at_field


class KswLeaveReturnPrompt(models.TransientModel):
    """Asked of the leave manager each time he opens a vacation whose return
    is due: the day the employee came back, then Confirm Return; or Extend
    Vacation (KSW_leave_extension); or Close, to only look.

    The request's own page, so one home per decision still holds: Confirm
    Return here runs the header button's method, with its checks.
    """
    _name = 'ksw.leave.return.prompt'
    _description = 'Confirm the Return from Vacation'

    leave_id = fields.Many2one('hr.leave', required=True, readonly=True, ondelete='cascade')
    employee_name = fields.Char(string='Employee', compute='_compute_facts', compute_sudo=True)
    vacation = fields.Char(string='Vacation', compute='_compute_facts', compute_sudo=True)
    expected_back = fields.Date(string='Expected Back', compute='_compute_facts', compute_sudo=True)
    # Required in the view, not here: required= on a stored compute fails
    # create() on NOT NULL before the compute runs.
    return_date = fields.Date(
        string='Came Back On',
        compute='_compute_return_date', store=True, readonly=False,
        help='The day the employee resumed work. It may be earlier than the '
             'expected day.')

    @api.depends('leave_id')
    def _compute_facts(self):
        for wiz in self:
            leave = wiz.leave_id
            wiz.employee_name = leave.employee_id.name or ''
            wiz.vacation = '%s → %s' % (
                format_date(self.env, leave.request_date_from),
                format_date(self.env, leave.request_date_to),
            ) if leave.request_date_from and leave.request_date_to else ''
            wiz.expected_back = (leave.request_date_to + timedelta(days=1)
                                 if leave.request_date_to else False)

    @api.depends('leave_id')
    def _compute_return_date(self):
        for wiz in self:
            leave = wiz.leave_id
            wiz.return_date = leave.x_return_date or (
                leave.request_date_to + timedelta(days=1) if leave.request_date_to else False)

    def action_confirm_return(self):
        self.ensure_one()
        leave = self.leave_id
        if not self.return_date:
            raise at_field(UserError(_('Set the day the employee came back.')), self, 'return_date')
        if leave.x_return_date != self.return_date:
            leave.write({'x_return_date': self.return_date})
        leave.action_confirm_return_manager()
        return {'type': 'ir.actions.act_window_close'}
