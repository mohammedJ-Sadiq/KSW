"""Salary Revision page (Dec 2026 UI review): who acts now in one line, and
the approvals as one steps card instead of three tabs (Deductions and Time
Off show the chain the same way). Display only: the chain is unchanged."""
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.tools import format_datetime
from odoo.tools.translate import LazyTranslate

_lt = LazyTranslate(__name__)

# (state that waits on the step, stamp user field, stamp date field, comment field, label)
REVISION_STEPS = [
    ('pending_dm', 'dm_user_id', 'dm_date', 'dm_comment', _lt('Direct Manager')),
    ('pending_hr', 'hr_user_id', 'hr_date', 'hr_comment', _lt('HR Review')),
    ('pending_gm', 'gm_user_id', 'gm_date', 'gm_comment', _lt('General Manager')),
    ('pending_acc', 'acc_user_id', 'acc_date', False, _lt('Accounting Payment')),
]
CHAIN = ['draft', 'pending_dm', 'pending_hr', 'pending_gm', 'pending_acc',
         'pending_disbursement', 'pending_bank_file', 'paid']


class KswPayslipRevisionRequestPage(models.Model):
    _inherit = 'ksw.payslip.revision.request'

    x_raised_by_id = fields.Many2one('res.users', string='Raised By', related='create_uid', readonly=True)
    x_next_text = fields.Char(string='Next', compute='_compute_revision_page')
    x_steps_html = fields.Html(string='Approval', compute='_compute_revision_page', sanitize=False)

    def _ksw_waiting_on(self):
        """Who the current step waits on, as a short name."""
        self.ensure_one()
        req = self.sudo()
        if self.state == 'pending_dm':
            return req._direct_manager_user().name or _('the direct manager')
        if self.state == 'pending_hr':
            return _('HR')
        if self.state == 'pending_gm':
            return ', '.join(req._department_gm_signer_users().mapped('name')) or _('the General Manager')
        if self.state == 'pending_acc':
            return _('Accounting')
        if self.state == 'pending_disbursement':
            return _('the Loan Disbursement Officer (cash)')
        if self.state == 'pending_bank_file':
            return _('the next revision bank file')
        return ''

    def _ksw_step_since(self):
        """When the current step started: the last stamp before it, else the request date."""
        self.ensure_one()
        stamps = [self[d] for _s, _u, d, _c, _l in REVISION_STEPS if self[d]]
        return max(stamps) if stamps else self.create_date

    @api.depends_context('uid', 'lang', 'tz')
    @api.depends('state', 'dm_user_id', 'hr_user_id', 'gm_user_id', 'acc_user_id', 'x_skipped_steps')
    def _compute_revision_page(self):
        for req in self:
            req.x_next_text = req._ksw_next_text()
            req.x_steps_html = req._ksw_steps_html()

    def _ksw_next_text(self):
        if self.state == 'draft':
            return _('Say what is wrong and attach any proof, then press Submit. '
                     'Your direct manager approves it first.')
        if self.state in ('paid', 'refused', 'cancelled'):
            return False
        who = self._ksw_waiting_on()
        since = format_datetime(self.env, self._ksw_step_since(), dt_format='d MMM y')
        if self.is_pending_my_action:
            return _('Your step (since %(since)s). Approve, or refuse with a reason.', since=since)
        return _('Waiting for %(who)s since %(since)s.', who=who, since=since)

    def _ksw_steps_html(self):
        if self.state == 'draft':
            return False
        skipped = set((self.x_skipped_steps or '').split(','))
        at = CHAIN.index(self.state) if self.state in CHAIN else -1
        rows = []
        for state, user_f, date_f, comment_f, label in REVISION_STEPS:
            if state in skipped:
                continue
            user, date = self.sudo()[user_f], self[date_f]
            current = (self.state == state or (state == 'pending_acc' and self.state in (
                'pending_acc', 'pending_disbursement', 'pending_bank_file')))
            if current:
                cls, icon, meta = 'is_current', 'fa-dot-circle-o', _('Now with %s', self._ksw_waiting_on())
            elif user or (at > CHAIN.index(state)):
                cls, icon = 'is_done', 'fa-check-circle text-success'
                meta = ' · '.join(filter(None, [user.name, date and format_datetime(self.env, date, dt_format='d MMM y, HH:mm')]))
            elif self.state == 'refused' and not rows_refused(rows):
                cls, icon, meta = 'is_refused', 'fa-times-circle text-danger', self.sudo().refused_by_id.name or ''
            else:
                cls, icon, meta = 'is_todo', 'fa-circle-o', ''
            comment = self[comment_f] if comment_f else False
            rows.append((cls, Markup(
                '<div class="o_ksw_step %(cls)s"><i class="fa %(icon)s o_ksw_step_icon" role="img" aria-label="%(label)s"></i>'
                '<div class="o_ksw_step_body"><div class="o_ksw_step_name">%(label)s</div>'
                '<div class="o_ksw_step_meta">%(meta)s</div>%(comment)s</div></div>') % {
                    'cls': cls, 'icon': icon, 'label': str(label), 'meta': meta,
                    'comment': Markup('<div class="o_ksw_step_meta fst-italic">%s</div>') % comment if comment else '',
                }))
        return Markup('').join(r for _c, r in rows)


def rows_refused(rows):
    """True once a refused step was drawn: only the first unstamped step is the refusing one."""
    return any(cls == 'is_refused' for cls, _r in rows)
