from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.addons.KSW_form_guide import at_field


class KswLoanStepReview(models.TransientModel):
    """HR's or Accounting's approval of a loan, through its checks.

    The step's checks are listed; every one that needs attention is ticked as
    seen, one by one, then the step's own attestation, then Approve. What was
    shown, what was ticked and the note go to the loan's chatter with the
    approver's name, so nobody can later say he never saw a line."""
    _name = 'ksw.loan.step.review'
    _description = 'Loan Step Review'

    deduction_id = fields.Many2one('ksw.deduction', required=True, readonly=True)
    step = fields.Selection([('pending_hr', 'HR'), ('pending_acc', 'Accounting')], required=True, readonly=True)
    line_ids = fields.One2many('ksw.loan.step.review.line', 'review_id', string='Checks')
    attest_label = fields.Char(compute='_compute_attest_label')
    attested = fields.Boolean(string='I confirm')
    note = fields.Text(string='Note for the next approver')
    unseen_count = fields.Integer(compute='_compute_unseen_count')

    @api.depends('step')
    def _compute_attest_label(self):
        # What each step attests beyond its checks (user, Dec 2026).
        for review in self:
            if review.step == 'pending_hr':
                review.attest_label = self.env._('No penalty is pending outside the system for this employee.')
            elif review.step == 'pending_acc':
                review.attest_label = self.env._('Nothing this employee owes is missing from the system.')
            else:
                review.attest_label = ''

    @api.depends('line_ids.needs_ack', 'line_ids.acknowledged')
    def _compute_unseen_count(self):
        for review in self:
            review.unseen_count = len(review.line_ids.filtered(lambda l: l.needs_ack and not l.acknowledged))

    @api.model
    def _lines_for(self, deduction, step):
        checks = deduction._ksw_hr_checks() if step == 'pending_hr' else deduction._ksw_acc_checks()
        return [(0, 0, {'sequence': i, 'label': c['label'], 'status': c['status'], 'detail': c['detail']})
                for i, c in enumerate(checks)]

    def action_approve(self):
        self.ensure_one()
        deduction = self.deduction_id
        if deduction.approval_state != self.step:
            raise UserError(_('This loan is no longer at this step.'))
        unseen = self.line_ids.filtered(lambda l: l.needs_ack and not l.acknowledged)
        if unseen:
            raise UserError(_('Tick every check that needs attention to confirm you have read it: %s',
                              ', '.join(unseen.mapped('label'))))
        if not self.attested:
            raise at_field(
                UserError(_('Confirm the last statement before approving: %s', self.attest_label)),
                self, 'attested')
        review = {
            'checks': [{'label': l.label, 'status': l.status, 'detail': l.detail, 'acknowledged': l.acknowledged}
                       for l in self.line_ids.sorted('sequence')],
            'attestation': self.attest_label,
            'note': self.note or '',
        }
        method = 'action_hr_approve' if self.step == 'pending_hr' else 'action_acc_approve'
        getattr(deduction.with_context(ksw_step_review=review), method)()
        return {'type': 'ir.actions.act_window_close'}


class KswLoanStepReviewLine(models.TransientModel):
    _name = 'ksw.loan.step.review.line'
    _description = 'Loan Step Review Check'
    _order = 'sequence, id'

    review_id = fields.Many2one('ksw.loan.step.review', required=True, ondelete='cascade')
    sequence = fields.Integer()
    label = fields.Char(readonly=True)
    status = fields.Selection([('ok', 'OK'), ('warn', 'Attention'), ('missing', 'Missing'), ('info', 'Info')],
                              readonly=True)
    detail = fields.Char(readonly=True)
    needs_ack = fields.Boolean(compute='_compute_needs_ack')
    acknowledged = fields.Boolean(string='Seen')

    @api.depends('status')
    def _compute_needs_ack(self):
        for line in self:
            line.needs_ack = line.status in ('warn', 'missing')

