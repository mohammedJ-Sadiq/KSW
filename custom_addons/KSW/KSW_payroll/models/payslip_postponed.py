"""A salary left out of this transfer (Dec 2026).

The bank file of a batch carried every payslip in it. When one employee is
not to be paid with the others (his account is being changed, he has not
come back, a dispute), the only ways out were to delete his payslip or to
edit the file by hand, and either way the batch no longer said that his
salary was still owed.

Postponing is a state on the payslip, with a reason. The payslip stays in
its batch, so the right stays: the BAS journal still credits his net to
salaries payable. What changes is that it is not payable *now*:

* no bank file carries it (``_drop_unpayable_slips``, the export dialog);
* Mark As Done does not confirm it (``_ksw_payable_now``);
* the batch stays in draft until it is paid with a later file.

One rule, ``hr.payslip.run._ksw_payable_now``, is read by the bank file, by
Mark As Done and by the totals. A tick in the export dialog alone would have
left Mark As Done, which works by paying account, confirming him as paid.

A postponed payslip is a live draft: it is not frozen, so what changes for
him while he waits is applied. It is computed again when it is taken off the
list, because the later file must carry today's figures: an installment that
his next salary collected in the meantime must not be deducted twice.

Postponing a payslip that already left in a bank text file says the bank did
not pay it. That is the statement of Release from the bank freeze, so it
asks for the same tick. Both are the Payroll Manager's, like confirming.
"""
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain

from .payslip_bank_freeze import _check_manager

PAYROLL_MANAGER_GROUP = 'om_hr_payroll.group_hr_payroll_manager'
# Who reads why a salary is held: payroll, and the reviewers of payroll.
REASON_GROUPS = ('om_hr_payroll.group_hr_payroll_user,'
                 'KSW_payroll.group_hr_payroll_reviewer')


def _names(slips, limit=8):
    names = slips.sudo().mapped('employee_id.name')
    more = len(names) - limit
    text = ', '.join(names[:limit])
    # env._, not _: a plain function has no `self` to read the language from.
    return text + (slips.env._(' and %(n)s more', n=more) if more > 0 else '')


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    x_payment_postponed = fields.Boolean(
        string='Payment Postponed', readonly=True, copy=False, index=True,
        help='This salary is not paid with the batch\'s bank file. The '
             'payslip stays, the salary is still owed, and it is paid with a '
             'later file once it is taken off Postponed Payments.')
    x_postpone_reason = fields.Char(
        string='Why Postponed', readonly=True, copy=False,
        groups=REASON_GROUPS)
    x_postponed_by = fields.Many2one(
        'res.users', string='Postponed By', readonly=True, copy=False)
    x_postponed_date = fields.Datetime(
        string='Postponed On', readonly=True, copy=False)

    def _ksw_is_postponed(self):
        """Still waiting to be paid: flagged, and neither paid nor cancelled."""
        self.ensure_one()
        return bool(self.x_payment_postponed) and self.state not in (
            'done', 'cancel')

    def action_payslip_done(self):
        # At this shop a confirmed payslip is a paid one, so every route
        # into `done` passes here: a postponed payslip is not paid.
        held = self.sudo().filtered(lambda s: s._ksw_is_postponed())
        if held:
            raise UserError(_(
                'The payment of these payslips is postponed, so they cannot '
                'be confirmed as paid: %(names)s.\nTo pay them, open Export '
                'Bank File on the batch, take them off Postponed Payments, '
                'send the new file, then Mark As Done.', names=_names(held)))
        return super().action_payslip_done()

    def unlink(self):
        if not self.env.su:
            held = self.sudo().filtered(lambda s: s._ksw_is_postponed())
            if held:
                raise UserError(_(
                    'The payment of these payslips is postponed: the salary '
                    'is still owed, so they cannot be deleted: %(names)s.\n'
                    'Take them off Postponed Payments first (Export Bank '
                    'File on the batch).', names=_names(held)))
        return super().unlink()

    def action_open_postponed_batch(self):
        """The one place a postponement is changed: the batch."""
        self.ensure_one()
        run = self.payslip_run_id
        if not run:
            raise UserError(_('This payslip is in no batch.'))
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'hr.payslip.run',
            'res_id': run.id,
            'view_mode': 'form',
            'target': 'current',
        }


class HrPayslipRun(models.Model):
    _inherit = 'hr.payslip.run'

    x_postponed_count = fields.Integer(
        string='Postponed Payments', compute='_compute_postponed')
    x_postponed_names = fields.Char(compute='_compute_postponed')
    x_postponed_net = fields.Float(
        string='Postponed NET', digits=(16, 2), compute='_compute_postponed')
    x_is_pending_my_action = fields.Boolean(
        string='Waiting for Me', compute='_compute_is_pending_my_action',
        search='_search_is_pending_my_action')

    # ------------------------------------------------------------------
    # The rule
    # ------------------------------------------------------------------
    def _ksw_postponed_slips(self):
        return self.slip_ids.filtered(lambda s: s._ksw_is_postponed())

    def _ksw_payable_now(self, slips=None):
        """The payslips a transfer made now pays: not paid yet, not
        cancelled and not postponed. The bank file, Mark As Done and the
        totals all read it, so they cannot disagree on who is paid."""
        slips = self.slip_ids if slips is None else slips & self.slip_ids
        return slips.filtered(
            lambda s: s.state not in ('done', 'cancel')
            and not s.x_payment_postponed)

    @api.depends('slip_ids.x_payment_postponed', 'slip_ids.state')
    def _compute_postponed(self):
        for run in self:
            held = run.sudo()._ksw_postponed_slips() if run.id else run.slip_ids.browse()
            run.x_postponed_count = len(held)
            run.x_postponed_names = _names(held) if held else False
            # Not mapped(): on an empty set it calls the function with the set.
            run.x_postponed_net = sum(s._ksw_net_amount() for s in held)

    # ------------------------------------------------------------------
    # Home, Waiting for you
    # ------------------------------------------------------------------
    @api.model
    def _pending_domain(self):
        """A postponed salary is owed until somebody pays it, and only the
        Payroll Manager can: the batch waits for him while one is left."""
        if not self.env.user.has_group(PAYROLL_MANAGER_GROUP):
            return Domain.FALSE
        return Domain('state', '=', 'draft') & Domain('slip_ids', 'any', [
            ('x_payment_postponed', '=', True), ('state', '=', 'draft')])

    @api.depends_context('uid')
    @api.depends('state', 'slip_ids.x_payment_postponed', 'slip_ids.state')
    def _compute_is_pending_my_action(self):
        domain = self._pending_domain()
        mine = (self.sudo().filtered('id').filtered_domain(domain)
                if not domain.is_false() else self.browse())
        for run in self:
            run.x_is_pending_my_action = run.id in mine.ids

    def _search_is_pending_my_action(self, operator, value):
        # Odoo 19 hands `=` over as `in` with a set of values (pitfall 24).
        if operator in ('in', 'not in'):
            positive = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            positive = (operator == '=') == bool(value)
        else:
            return NotImplemented
        domain = self._pending_domain()
        return domain if positive else ~domain

    # ------------------------------------------------------------------
    # Postpone and resume
    # ------------------------------------------------------------------
    def _ksw_postpone_slips(self, slips, reason, confirm_not_paid=False):
        """Leave ``slips`` out of the transfers of this batch until resumed."""
        self.ensure_one()
        _check_manager(self.env, _('postpone a salary payment'))
        slips = (slips & self.slip_ids).sudo()
        reason = (reason or '').strip()
        if self.state != 'draft':
            raise UserError(_(
                'This batch is confirmed: every payslip in it is paid, so '
                'none can be postponed.'))
        paid = slips.filtered(lambda s: s.state != 'draft')
        if paid:
            raise UserError(_(
                'Only a payslip not paid yet can be postponed: %(names)s.',
                names=_names(paid)))
        slips = slips.filtered(lambda s: not s.x_payment_postponed)
        if not slips:
            return slips
        if not reason:
            raise UserError(_('Say why these payments are postponed.'))
        sent = slips.filtered(lambda s: s._ksw_is_bank_frozen())
        if sent:
            if not confirm_not_paid:
                raise UserError(_(
                    'These payslips already left in a bank text file: '
                    '%(names)s.\nPostponing them says the bank did not pay '
                    'them. Confirm it, and make sure the file you upload '
                    'does not carry them.', names=_names(sent)))
            # The same act as Release from the bank freeze, by the same rule.
            sent._ksw_release_bank_freeze(
                _('Payment postponed: %(reason)s', reason=reason))
        slips.with_context(_ksw_skip_bank_refresh=True).write({
            'x_payment_postponed': True,
            'x_postpone_reason': reason,
            'x_postponed_by': self.env.uid,
            'x_postponed_date': fields.Datetime.now(),
        })
        note = Markup(
            '<strong>&#9208; %(title)s</strong><br/>'
            '<b>By:</b> %(user)s<br/><b>Reason:</b> %(reason)s')
        for slip in slips:
            slip.message_post(body=note % {
                'title': _('Payment postponed'),
                'user': self.env.user.name, 'reason': reason,
            }, subtype_xmlid='mail.mt_note')
        body = (note + Markup('<ul>%(rows)s</ul>%(tail)s')) % {
            'title': _('%(n)s payment(s) postponed', n=len(slips)),
            'user': self.env.user.name, 'reason': reason,
            'rows': Markup('').join(
                Markup('<li>%(emp)s: %(net)s</li>') % {
                    'emp': s.employee_id.name,
                    'net': '{:,.2f}'.format(s._ksw_net_amount())}
                for s in slips),
            'tail': _('Their payslips stay in this batch and the salary is '
                      'still owed. No bank file carries them and Mark As '
                      'Done leaves them until they are taken off the list.'),
        }
        if sent:
            body += Markup('<br/><b>%(warn)s</b> %(names)s') % {
                'warn': _('Already in a bank text file exported before '
                          'this, which is now out of date:'),
                'names': _names(sent)}
        self.sudo().message_post(body=body, subtype_xmlid='mail.mt_note')
        self._refresh_bank_totals()
        return slips

    def _ksw_resume_slips(self, slips):
        """Take ``slips`` off the list: the next bank file carries them."""
        self.ensure_one()
        _check_manager(self.env, _('resume a postponed salary payment'))
        slips = (slips & self.slip_ids).sudo().filtered('x_payment_postponed')
        if not slips:
            return slips
        slips.with_context(_ksw_skip_bank_refresh=True).write({
            'x_payment_postponed': False,
            'x_postpone_reason': False,
            'x_postponed_by': False,
            'x_postponed_date': False,
        })
        rows = []
        for slip in slips.filtered(lambda s: s.state == 'draft'):
            before = slip._ksw_net_amount()
            try:
                # Today's figures, not the ones of the day he was left out:
                # authority was checked above, and the computation reads
                # contract fields a manager need not hold rights to.
                slip.compute_sheet()
            except UserError as error:
                raise UserError(_(
                    '%(emp)s cannot be paid yet, his payslip does not '
                    'compute:\n%(error)s', emp=slip.employee_id.name,
                    error=str(error))) from error
            after = slip._ksw_net_amount()
            rows.append((slip.employee_id.name, before, after))
            slip.message_post(body=Markup(
                '<strong>&#9654; %(title)s</strong><br/><b>By:</b> %(user)s'
                '<br/>%(net)s'
            ) % {
                'title': _('Postponed payment resumed'),
                'user': self.env.user.name,
                'net': _('Net %(before)s → %(after)s',
                         before='{:,.2f}'.format(before),
                         after='{:,.2f}'.format(after))
                if round(after - before, 2) else
                _('Net %(net)s', net='{:,.2f}'.format(after)),
            }, subtype_xmlid='mail.mt_note')
        self.sudo().message_post(body=Markup(
            '<strong>&#9654; %(title)s</strong><br/><b>By:</b> %(user)s'
            '<ul>%(rows)s</ul>%(tail)s'
        ) % {
            'title': _('%(n)s postponed payment(s) resumed', n=len(slips)),
            'user': self.env.user.name,
            'rows': Markup('').join(
                Markup('<li>%(emp)s: %(net)s</li>') % {
                    'emp': emp,
                    'net': '{:,.2f}'.format(after)
                    if not round(after - before, 2) else
                    '%s → %s' % ('{:,.2f}'.format(before),
                                 '{:,.2f}'.format(after))}
                for emp, before, after in rows),
            'tail': _('Computed again on today\'s figures. The next bank '
                      'file carries them.'),
        }, subtype_xmlid='mail.mt_note')
        self._refresh_bank_totals()
        return slips
