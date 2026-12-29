# -*- coding: utf-8 -*-
"""What each page says before anything else (Dec 2026 UI review).

The batch, the department month and the month each opened on up to six
banners, written when the flow was shorter (one still said "Sent to the
General Manager" while the rows waited on Accounting). Each page now has one
line on what happens now and who does it, "Your step" when it is the viewer's
(the SAP / Oracle approval inbox sentence), and the department and the month
a track of their rows: entering, with Accounting, with the GM, approved, paid.
Exceptions (vacation holds, a possible double payment, rows returned or not
imported) keep their own banners: those are the alerts the reviewer works.
"""
from markupsafe import Markup

from odoo import api, fields, models
from odoo.tools.misc import formatLang


def _line(cls, icon, text):
    return Markup('<div class="o_ksw_next %(c)s"><i class="fa %(i)s"/>'
                  '<span class="o_ksw_next_text">%(t)s</span></div>') % {'c': cls, 'i': icon, 't': text}


def _track(steps):
    """steps: [(label, count, state)] with state done / current / todo."""
    icons = {'done': 'fa-check-circle', 'current': 'fa-hand-o-right', 'todo': 'fa-circle-o'}
    rows = Markup('')
    for label, meta, state in steps:
        rows += Markup('<div class="o_ksw_track_step is_%(s)s"><i class="fa %(i)s"/>'
                       '<div><b>%(l)s</b><span>%(m)s</span></div></div>') % {
            's': state, 'i': icons[state], 'l': label, 'm': meta}
    return Markup('<div class="o_ksw_track">%s</div>') % rows


class KswPayEntryPipeline(models.AbstractModel):
    """Where a set of rows stands, shared by the department and the month."""
    _name = 'ksw.pay.pipeline'
    _description = 'Commission Rows by Step'

    @api.model
    def _ksw_pipeline(self, entries, paid=False):
        """{step: (count, amount)} for entering / returned / accounting / gm / approved / paid."""
        out = {k: [0, 0.0] for k in ('entering', 'returned', 'accounting', 'gm', 'approved', 'paid')}
        paid_out = entries.sudo()._is_paid_out()
        for e in entries.sudo():
            if e.state == 'draft':
                key = 'returned' if e.x_return_reason else 'entering'
            elif e.state == 'submitted':
                key = 'gm' if e.x_acc_checked_by else 'accounting'
            elif e.state == 'approved':
                key = 'paid' if paid or e in paid_out else 'approved'
            else:
                continue
            out[key][0] += 1
            out[key][1] += e.amount
        return out

    @api.model
    def _ksw_rows_brief(self, entries):
        """Which rows, in the words a reader checks: per component, the
        employee when it is one, else how many. "Overtime: ISHFAQ AHMED"
        says what a bare "Returned" never could (Workshop, Nov 2026: 22
        of 71 rows, one man's overtime)."""
        parts = []
        for component in entries.component_id.sorted(lambda c: (c.sequence, c.id)):
            people = entries.filtered(lambda e, c=component: e.component_id == c).employee_id
            who = people.name if len(people) == 1 else self.env._('%(n)s employees', n=len(people))
            parts.append('%s: %s' % (component.name, who))
        return '; '.join(parts)

    @api.model
    def _ksw_pipeline_track(self, pipe, approved_note=''):
        """A step with rows waiting is current; an empty step before the
        first waiting one is done, after it still to come."""
        env = self.env
        money = lambda a: formatLang(env, a, digits=2)
        # Rows sent back sit with the supervisor: say so, not "Entering".
        first_label = env._('Back with Supervisor') if pipe['returned'][0] else env._('Entering')
        order = [('entering', first_label), ('accounting', env._('With Accounting')),
                 ('gm', env._('With the GM')), ('approved', env._('Approved')), ('paid', env._('Paid'))]
        counts = dict(pipe)
        counts['entering'] = [pipe['entering'][0] + pipe['returned'][0], pipe['entering'][1] + pipe['returned'][1]]
        waiting = [k for k in ('entering', 'accounting', 'gm') if counts[k][0]]
        first = [k for k, __ in order].index(waiting[0]) if waiting else 3
        steps = []
        for idx, (key, label) in enumerate(order):
            count, amount = counts[key]
            meta = env._('%(n)s rows · %(a)s', n=count, a=money(amount)) if count else ''
            if key == 'entering' and pipe['returned'][0]:
                meta += ' · ' + env._('%(n)s returned', n=pipe['returned'][0])
            elif key == 'approved' and count and approved_note:
                meta += ' · ' + approved_note
            if key in ('approved', 'paid'):
                state = 'done' if count else 'todo'
            elif count:
                state = 'current'
            else:
                state = 'done' if idx < first else 'todo'
            steps.append((label, meta, state))
        return _track(steps)


class KswPaySubmission(models.Model):
    _inherit = 'ksw.pay.submission'

    x_next_html = fields.Html(compute='_compute_ksw_page', sanitize=False, string='What Happens Now')
    x_track_html = fields.Html(compute='_compute_ksw_page', sanitize=False, string='Rows by Step')
    x_period_label = fields.Char(compute='_compute_ksw_period_label', string='Month')
    # The state names the step the batch waits at, which is the earliest
    # step any row is at; on its own it read as if every row were there
    # (Dec 2026: Disouky "With Accounting" with 5,212 of 8,663 approved
    # early; Workshop "Returned for Correction" for 22 of 71 rows). The
    # lists show these three instead.
    x_status_label = fields.Char(compute='_compute_ksw_status', string='Status')
    x_approved_amount = fields.Monetary(compute='_compute_ksw_status', string='Approved')
    x_open_summary = fields.Char(compute='_compute_ksw_status', string='Still Open')

    @api.depends('period')
    @api.depends_context('lang')
    def _compute_ksw_period_label(self):
        for rec in self:
            rec.x_period_label = rec._ksw_month_name(rec.period) if rec.period else False

    #: The rows the state is about: where the batch waits.
    _KSW_STATE_STEPS = {
        'draft': ('entering', 'returned'), 'returned': ('entering', 'returned'),
        'checking': ('accounting',), 'submitted': ('gm',), 'approved': ('approved', 'paid'),
    }

    @api.depends_context('lang')
    @api.depends('state', 'entry_count', 'acc_entry_count', 'pending_entry_count',
                 'approved_entry_count', 'x_returned_entry_count', 'run_id.state')
    def _compute_ksw_status(self):
        Pipe = self.env['ksw.pay.pipeline']
        labels = dict(self._fields['state']._description_selection(self.env))
        others = [('entering', self.env._('%(n)s being entered')),
                  ('returned', self.env._('%(n)s back with supervisor')),
                  ('accounting', self.env._('%(n)s with Accounting')),
                  ('gm', self.env._('%(n)s with the GM')),
                  ('approved', self.env._('%(n)s approved')),
                  ('paid', self.env._('%(n)s paid'))]
        for rec in self:
            entries = rec.sudo().batch_ids.entry_ids
            pipe = Pipe._ksw_pipeline(entries, paid=rec.sudo().run_id.state == 'paid')
            steps = self._KSW_STATE_STEPS.get(rec.state, ())
            total = sum(v[0] for v in pipe.values())
            here = sum(pipe[k][0] for k in steps)
            label = labels.get(rec.state, '')
            if total and here and here != total:
                label = self.env._('%(state)s: %(n)s of %(t)s rows', state=label, n=here, t=total)
                label += ''.join(' · ' + text % {'n': pipe[k][0]}
                                 for k, text in others if k not in steps and pipe[k][0])
            rec.x_status_label = label
            rec.x_approved_amount = pipe['approved'][1] + pipe['paid'][1]
            rec.x_open_summary = Pipe._ksw_rows_brief(
                entries.filtered(lambda e: e.state in ('draft', 'submitted'))) or False

    def _ksw_early_note(self, entries):
        """Approved early in a sub-batch: name them, or the GM cannot tell
        that part of the month is already decided."""
        subs = entries.filtered(lambda e: e.state == 'approved').x_sub_batch_id
        return self.env._('early: %(names)s', names=', '.join(subs.mapped('name'))) if subs else ''

    def _ksw_month_name(self, period):
        from babel.dates import format_date as babel_format
        lang = (self.env.lang or 'en_US').split('_')[0] if (self.env.lang or '').endswith('_001') \
            else (self.env.lang or 'en_US')
        try:
            return babel_format(period, 'MMMM y', locale=lang)
        except Exception:  # noqa: BLE001
            return period.strftime('%B %Y')

    @api.depends_context('uid', 'lang')
    @api.depends('state', 'acc_entry_count', 'pending_entry_count', 'x_returned_entry_count',
                 'approved_entry_count', 'entry_count', 'run_id.state')
    def _compute_ksw_page(self):
        Pipe = self.env['ksw.pay.pipeline']
        money = lambda a: formatLang(self.env, a, digits=2)
        for rec in self:
            if not rec.id:
                rec.x_next_html = rec.x_track_html = False
                continue
            sudo = rec.sudo()
            entries = sudo.batch_ids.entry_ids
            pipe = Pipe._ksw_pipeline(entries, paid=sudo.run_id.state == 'paid')
            supervisor = sudo.department_id.manager_id.name or self.env._('the supervisor')
            gm = sudo.gm_id.name or self.env._('the General Manager')
            accountants = ', '.join(sudo._accountant_users().mapped('name')) or self.env._('Accounting')
            mine = Markup('<b>%s</b> ') % self.env._('Your step:')
            if rec.x_can_acc_check:
                text = mine + self.env._('check %(n)s rows (%(a)s), then press Checked: Send to GM.',
                                         n=pipe['accounting'][0], a=money(pipe['accounting'][1]))
                html = _line('o_ksw_next_me', 'fa-hand-o-right', text)
            elif rec.x_can_approve:
                text = mine + self.env._('review %(n)s rows (%(a)s) with Review and Approve…, then approve '
                                         'or return each one.', n=pipe['gm'][0], a=money(pipe['gm'][1]))
                html = _line('o_ksw_next_me', 'fa-hand-o-right', text)
            elif rec.x_can_submit and pipe['returned'][0]:
                text = mine + self.env._('%(n)s rows came back for correction: fix them in their component and '
                                         'send them again.', n=pipe['returned'][0])
                html = _line('o_ksw_next_me', 'fa-undo', text)
            elif rec.x_can_submit:
                text = mine + self.env._('enter the month in its components; each component you Submit goes to '
                                         'Accounting. When the month is complete, press Confirm Month Complete.')
                html = _line('o_ksw_next_me', 'fa-hand-o-right', text)
            else:
                parts = []
                if pipe['accounting'][0]:
                    parts.append(self.env._('%(n)s rows with Accounting (%(who)s)', n=pipe['accounting'][0],
                                            who=accountants))
                if pipe['gm'][0]:
                    parts.append(self.env._('%(n)s rows with the General Manager, %(who)s', n=pipe['gm'][0], who=gm))
                if pipe['returned'][0]:
                    parts.append(self.env._('%(n)s rows back with %(who)s for correction (%(what)s)',
                                            n=pipe['returned'][0], who=supervisor,
                                            what=Pipe._ksw_rows_brief(entries.filtered(
                                                lambda e: e.state == 'draft' and e.x_return_reason))))
                if pipe['entering'][0]:
                    parts.append(self.env._('%(n)s rows still being entered by %(who)s',
                                            n=pipe['entering'][0], who=supervisor))
                if parts and pipe['approved'][0]:
                    parts.append(self.env._('%(n)s rows already approved (%(a)s)',
                                            n=pipe['approved'][0], a=money(pipe['approved'][1])))
                if not parts and pipe['paid'][0]:
                    parts.append(self.env._('Approved and paid'))
                elif not parts and pipe['approved'][0]:
                    parts.append(self.env._('Approved; paid with the month'))
                html = _line('', 'fa-info-circle', '; '.join(parts) + '.') if parts else False
            rec.x_next_html = html
            rec.x_track_html = Pipe._ksw_pipeline_track(
                pipe, approved_note=rec._ksw_early_note(entries)) if entries else False


class KswPayRun(models.Model):
    _inherit = 'ksw.pay.run'

    x_next_html = fields.Html(compute='_compute_ksw_page', sanitize=False, string='What Happens Now')
    x_track_html = fields.Html(compute='_compute_ksw_page', sanitize=False, string='Rows by Step')
    x_period_label = fields.Char(compute='_compute_ksw_period_label', string='Month')

    @api.depends('period')
    @api.depends_context('lang')
    def _compute_ksw_period_label(self):
        Sub = self.env['ksw.pay.submission']
        for rec in self:
            rec.x_period_label = Sub._ksw_month_name(rec.period) if rec.period else False

    @api.depends_context('uid', 'lang')
    @api.depends('state', 'submission_ids.state')
    def _compute_ksw_page(self):
        Pipe = self.env['ksw.pay.pipeline']
        money = lambda a: formatLang(self.env, a, digits=2)
        for rec in self:
            if not rec.id:
                rec.x_next_html = rec.x_track_html = False
                continue
            visible = rec.x_visible_submission_ids
            entries = visible.sudo().batch_ids.entry_ids
            pipe = Pipe._ksw_pipeline(entries, paid=rec.state == 'paid')
            mine = Markup('<b>%s</b> ') % self.env._('Your step:')
            waiting_me = rec.x_gm_submission_ids
            if waiting_me:
                text = mine + self.env._('%(n)s batch(es) wait for your approval: %(names)s. Open one and '
                                         'press Review and Approve….', n=len(waiting_me),
                                         names=', '.join(waiting_me.sudo().mapped('department_id.name')))
                html = _line('o_ksw_next_me', 'fa-hand-o-right', text)
            elif rec.x_can_close_month:
                html = _line('o_ksw_next_me', 'fa-hand-o-right', mine + self.env._(
                    'every approved batch is ready: press Finalise & Send to Accounting.'))
            elif rec.x_can_export and rec.state == 'approved':
                html = _line('o_ksw_next_me', 'fa-hand-o-right', mine + self.env._(
                    'export the bank file (%(a)s), then Mark Paid once the bank has paid it.',
                    a=money(rec.total_payable)))
            elif rec.x_can_submit_mine:
                html = _line('o_ksw_next_me', 'fa-hand-o-right', mine + self.env._(
                    'your batches are still being entered: Confirm My Month Complete when they are done.'))
            elif rec.state == 'paid':
                paid = rec.sudo().line_ids.filtered('x_paid_date').sorted('x_paid_date')[-1:]
                html = _line('', 'fa-check-circle', self.env._(
                    'Paid on %(d)s by %(who)s.', d=fields.Date.to_string(paid.x_paid_date.date()) if paid else '',
                    who=paid.x_paid_by.name or ''))
            elif rec.state == 'approved':
                html = _line('', 'fa-check-circle', self.env._('Approved; with Accounting for payment.'))
            else:
                parts = []
                for key, text in (('accounting', self.env._('%(n)s rows with Accounting')),
                                  ('gm', self.env._('%(n)s rows with the General Manager')),
                                  ('entering', self.env._('%(n)s rows still being entered')),
                                  ('approved', self.env._('%(n)s rows approved'))):
                    if pipe[key][0]:
                        parts.append(text % {'n': pipe[key][0]})
                html = _line('', 'fa-info-circle', '; '.join(parts) + '.') if parts else False
            rec.x_next_html = html
            rec.x_track_html = Pipe._ksw_pipeline_track(pipe) if entries else False


class KswPayBatch(models.Model):
    _inherit = 'ksw.pay.batch'

    x_next_html = fields.Html(compute='_compute_ksw_page', sanitize=False, string='What Happens Now')
    x_period_label = fields.Char(compute='_compute_ksw_period_label', string='Month')

    @api.depends('period')
    @api.depends_context('lang')
    def _compute_ksw_period_label(self):
        Sub = self.env['ksw.pay.submission']
        for rec in self:
            rec.x_period_label = Sub._ksw_month_name(rec.period) if rec.period else False

    @api.depends_context('uid', 'lang')
    @api.depends('state', 'entry_ids.state', 'entry_ids.x_acc_checked_by')
    def _compute_ksw_page(self):
        Pipe = self.env['ksw.pay.pipeline']
        for rec in self:
            if not rec.id or not rec.entry_ids:
                rec.x_next_html = False
                continue
            pipe = Pipe._ksw_pipeline(rec.entry_ids)
            parts = []  # only once rows have left the supervisor
            if pipe['accounting'][0]:
                parts.append(self.env._('%(n)s rows with Accounting for checking', n=pipe['accounting'][0]))
            if pipe['gm'][0]:
                parts.append(self.env._('%(n)s rows with the General Manager', n=pipe['gm'][0]))
            if pipe['approved'][0] or pipe['paid'][0]:
                parts.append(self.env._('%(n)s rows approved', n=pipe['approved'][0] + pipe['paid'][0]))
            rec.x_next_html = _line('', 'fa-info-circle', '; '.join(parts) + '.') if parts else False


class KswPaySubmissionSheet(models.Model):
    """The Department Commission Sheet (Dec 2026 UI review): the paper of a
    department's month, what the supervisor, Accounting and the GM sign, in
    the place of Oracle's signed payroll register. One section per component,
    one line per employee, the total, and the three signatures with the QR."""
    _inherit = 'ksw.pay.submission'

    def _ksw_sheet_print_data(self):
        self.ensure_one()
        rec = self.sudo()
        en = rec.with_context(lang='en_US')
        ar = rec.with_context(lang='ar_001')
        entries = rec.batch_ids.entry_ids.filtered(lambda e: e.state in ('submitted', 'approved'))
        status = {'submitted': ('Waiting', 'قيد الاعتماد'), 'approved': ('Approved', 'معتمد')}
        sections = []
        for component in entries.component_id.sorted(lambda c: (c.sequence, c.id)):
            rows = entries.filtered(lambda e, c=component: e.component_id == c)
            lines = []
            for employee in rows.employee_id.sorted('name'):
                mine = rows.filtered(lambda e, emp=employee: e.employee_id == emp)
                qty = sum(mine.mapped('quantity'))
                states = set(mine.mapped('state'))
                st = status['approved'] if states == {'approved'} else status['submitted']
                lines.append({
                    'employee': employee.name, 'no': getattr(employee, 'x_employee_no', '') or '',
                    'qty': ('%s %s' % (formatLang(self.env, qty, digits=2), component.qty_label or '')).strip()
                    if component.calculation != 'fixed' else '',
                    'what': '; '.join(dict.fromkeys(r for r in mine.mapped('reason') if r))[:120],
                    'check': '; '.join(dict.fromkeys(c for c in mine.mapped('x_claim_check') if c)),
                    'amount': sum(mine.mapped('amount')), 'status_en': st[0], 'status_ar': st[1],
                })
            sections.append({'en': component.with_context(lang='en_US').name,
                             'ar': component.with_context(lang='ar_001').name,
                             'lines': lines, 'total': sum(rows.mapped('amount'))})
        checked_by = entries.mapped('x_acc_checked_by')
        supervisor = rec.submitted_by or rec.department_id.manager_id.user_id
        month_en = en._ksw_month_name(rec.period) if rec.period else ''
        month_ar = ar._ksw_month_name(rec.period) if rec.period else ''
        approved = entries and all(e.state == 'approved' for e in entries)
        return {
            'rec': rec, 'sections': sections, 'total': sum(entries.mapped('amount')),
            'employees': len(entries.employee_id), 'rows': len(entries),
            'month_en': month_en, 'month_ar': month_ar,
            'department': rec.department_id.name, 'gm': rec.gm_id.name or '',
            'stage_en': 'Approved' if approved else 'Waiting for approval',
            'stage_ar': 'معتمد' if approved else 'قيد الاعتماد',
            'tone': 'ok' if approved else 'open',
            'left_out': len(rec.batch_ids.entry_ids.filtered(lambda e: e.state == 'draft')),
            'signatures': [
                {'en': 'Prepared by (Supervisor)', 'ar': 'أعدّه (المشرف)', 'name': supervisor.name or rec.department_id.manager_id.name or ''},
                {'en': 'Checked by (Accounting)', 'ar': 'دققه (المحاسبة)', 'name': ', '.join(checked_by.mapped('name'))},
                {'en': 'Approved by (General Manager)', 'ar': 'اعتمده (المدير العام)', 'name': rec.gm_id.name or ''},
            ],
        }

    def action_print_sheet(self):
        return self.env.ref('KSW_commissions.action_report_department_sheet').report_action(self)


class KswPayEntryMonth(models.Model):
    _inherit = 'ksw.pay.entry'

    x_period_label = fields.Char(compute='_compute_ksw_period_label', string='Month')

    @api.depends('period')
    @api.depends_context('lang')
    def _compute_ksw_period_label(self):
        Sub = self.env['ksw.pay.submission']
        for rec in self:
            rec.x_period_label = Sub._ksw_month_name(rec.period) if rec.period else False


class KswPayRunLineMonth(models.Model):
    _inherit = 'ksw.pay.run.line'

    x_period_label = fields.Char(compute='_compute_ksw_period_label', string='Month')

    @api.depends('period')
    @api.depends_context('lang')
    def _compute_ksw_period_label(self):
        Sub = self.env['ksw.pay.submission']
        for rec in self:
            rec.x_period_label = Sub._ksw_month_name(rec.period) if rec.period else False
