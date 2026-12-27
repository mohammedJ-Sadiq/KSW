from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.addons.KSW_form_guide import at_field


class KswPayRunReturnWizard(models.TransientModel):
    """Returned Transfers: the bank sent some of a month's transfers back.

    The ticked employees become unpaid again and their BAS transfer is
    reversed; the next bank file carries only the unpaid employees.
    """
    _name = 'ksw.pay.run.return.wizard'
    _description = 'Commission Transfers Returned by the Bank'

    run_id = fields.Many2one('ksw.pay.run', required=True, readonly=True,
                             ondelete='cascade')
    paid_line_ids = fields.Many2many(
        'ksw.pay.run.line', 'ksw_pay_run_return_wizard_paid_rel',
        compute='_compute_paid_line_ids')
    line_ids = fields.Many2many(
        'ksw.pay.run.line', 'ksw_pay_run_return_wizard_line_rel',
        string='Returned Transfers',
        domain="[('id', 'in', paid_line_ids)]")
    total = fields.Float(string='Total Returned', compute='_compute_total',
                         digits=(16, 2))
    return_date = fields.Date(
        string='Returned On', required=True,
        default=fields.Date.context_today,
        help='The day the money came back to the account: the date of the '
             'BAS reversal voucher.')
    reason = fields.Char(required=True, default=lambda s: _(
        'Returned by the bank'))
    journal_number = fields.Char(
        string='BAS Journal Number',
        help='The voucher number reserved in BAS for the reversal.')

    @api.depends('run_id')
    def _compute_paid_line_ids(self):
        for wiz in self:
            wiz.paid_line_ids = wiz.run_id.sudo().line_ids.filtered('x_paid')

    @api.depends('line_ids')
    def _compute_total(self):
        for wiz in self:
            wiz.total = sum(wiz.line_ids.mapped('net_payable'))

    def action_confirm(self):
        self.ensure_one()
        if not self.line_ids:
            raise at_field(UserError(_('Select the employees whose transfer came back.')), self, 'line_ids')
        voucher = self.run_id._return_lines(
            self.line_ids, self.reason, return_date=self.return_date,
            journal_number=self.journal_number)
        if voucher:
            return voucher._open_form()
        return {'type': 'ir.actions.act_window_close'}
