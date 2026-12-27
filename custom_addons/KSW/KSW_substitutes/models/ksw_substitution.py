"""One absence of an approver nobody else can replace, and who stands in.

* ``to_name``: somebody must be named (waits on the HR approvers' Home);
* ``to_confirm``: named outside the leave's own approval, so the absent
  person's manager (or the GM) confirms it. A substitute named on the request
  was already seen by every approver of the leave: no second confirmation;
* ``planned``: agreed, starts on the first day away;
* ``active``: the duties were given; ``grant_ids`` holds what was given, and
  only that is taken back;
* ``ended`` / ``cancelled``.

``_ksw_sync`` compares what should be with what is, and may be called any
number of times: from the leave's own steps, and every hour by the cron.
"""
import logging
from collections import defaultdict
from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import format_date
from odoo.addons.KSW_form_guide import at_field

_logger = logging.getLogger(__name__)

# Marks the writes that move duties; compared with `is`, an RPC caller cannot send it.
SUBSTITUTION = object()
HR_APPROVER = 'KSW_annual_leave.group_annual_leave_hr'
_OPEN = ('to_name', 'to_confirm', 'planned', 'active')


class KswSubstitution(models.Model):
    _name = 'ksw.substitution'
    _description = 'Substitute for an Approver'
    _inherit = ['mail.thread']
    _order = 'date_from desc, id desc'

    employee_id = fields.Many2one('hr.employee', string='Away', required=True, ondelete='cascade', index=True)
    user_id = fields.Many2one('res.users', string='Login Away', readonly=True, index=True,
                              help='Kept when the employee leaves the company and the login is closed.')
    leave_id = fields.Many2one('hr.leave', string='Time Off Request', readonly=True, ondelete='set null', index=True)
    company_id = fields.Many2one('res.company', related='employee_id.company_id', store=True)
    date_from = fields.Date(string='From', required=True)
    date_to = fields.Date(string='Until', help='The last day away. The duties go back when the return is confirmed.')
    is_leaving = fields.Boolean(
        string='Leaves the Company', readonly=True,
        help='End of service: there is no return. The substitute keeps the duties until HR makes it permanent or '
             'names somebody else in the apps.')
    reason = fields.Char(string='Reason', help='For an absence with no time off request.')
    line_ids = fields.One2many('ksw.substitution.line', 'substitution_id', string='Duties')
    grant_ids = fields.One2many('ksw.substitution.grant', 'substitution_id', string='What Was Given', readonly=True)
    state = fields.Selection([
        ('to_name', 'Name a Substitute'), ('to_confirm', 'To Confirm'), ('planned', 'Planned'),
        ('active', 'Standing In'), ('ended', 'Ended'), ('cancelled', 'Cancelled')],
        default='to_name', required=True, readonly=True, copy=False, index=True, tracking=True)
    named_by_id = fields.Many2one('res.users', string='Named By', readonly=True, copy=False)
    confirmed_by_id = fields.Many2one('res.users', string='Confirmed By', readonly=True, copy=False)
    confirmed_date = fields.Datetime(string='Confirmed On', readonly=True, copy=False)
    started_on = fields.Datetime(readonly=True, copy=False)
    ended_on = fields.Datetime(readonly=True, copy=False)
    confirmer_ids = fields.Many2many(
        'res.users', 'ksw_substitution_confirmer_rel', 'substitution_id', 'user_id', string='Who Confirms',
        readonly=True, copy=False)
    one_substitute_id = fields.Many2one(
        'res.users', string='Same Person for All', compute='_compute_one_substitute',
        inverse='_inverse_one_substitute', help='Or choose somebody else on one of the duties below.')
    candidate_ids = fields.Many2many('res.users', compute='_compute_candidate_ids')
    substitute_names = fields.Char(string='Substitute', compute='_compute_substitute_names')
    x_is_pending_my_action = fields.Boolean(
        string='Waiting for Me', compute='_compute_is_pending_my_action', search='_search_is_pending_my_action')

    @api.depends('employee_id', 'date_from')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = _('%(name)s, from %(date)s', name=rec.employee_id.sudo().name or '',
                                 date=format_date(self.env, rec.date_from) if rec.date_from else '')

    @api.depends('line_ids.substitute_id')
    def _compute_substitute_names(self):
        for rec in self:
            rec.substitute_names = ', '.join(rec.sudo().line_ids.substitute_id.mapped('name'))

    @api.depends('line_ids.substitute_id')
    def _compute_one_substitute(self):
        for rec in self:
            named = rec.line_ids.substitute_id
            rec.one_substitute_id = named if len(named) == 1 and all(
                line.substitute_id for line in rec.line_ids) else False

    def _inverse_one_substitute(self):
        for rec in self.filtered('one_substitute_id'):
            rec.line_ids.write({'substitute_id': rec.one_substitute_id.id})

    @api.depends('employee_id')
    def _compute_candidate_ids(self):
        for rec in self:
            rec.candidate_ids = self.env['hr.leave']._ksw_substitute_candidates(rec.employee_id)

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for rec in self:
            if rec.date_to and rec.date_to < rec.date_from:
                raise ValidationError(_('The last day away is before the first one.'))
            if not rec.date_to and not rec.is_leaving:
                raise at_field(ValidationError(_('Enter the last day away.')), rec, 'date_to')

    # ------------------------------------------------------------------
    # Waiting for you
    # ------------------------------------------------------------------
    @api.model
    def _pending_domain(self):
        mine = [('state', '=', 'to_confirm'), ('confirmer_ids', 'in', self.env.uid)]
        if self.env.user.has_group(HR_APPROVER):
            return ['|', '&', ('state', '=', 'to_name'), ('user_id', '!=', self.env.uid), '&'] + mine
        return mine

    @api.depends_context('uid')
    @api.depends('state', 'confirmer_ids')
    def _compute_is_pending_my_action(self):
        pending = self.sudo().filtered_domain(self._pending_domain())
        for rec in self:
            rec.x_is_pending_my_action = rec in pending

    def _search_is_pending_my_action(self, operator, value):
        if operator in ('in', 'not in'):
            positive = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            positive = (operator == '=') == bool(value)
        else:
            return NotImplemented
        ids = self.sudo().search(self._pending_domain()).ids
        return [('id', 'in' if positive else 'not in', ids)]

    # ------------------------------------------------------------------
    # Creating one by hand (HR: an absence with no request)
    # ------------------------------------------------------------------
    def _check_hr(self):
        if not self.env.su and not self.env.user.has_group(HR_APPROVER):
            raise UserError(_('Only an HR approver names substitutes here.'))

    @api.model_create_multi
    def create(self, vals_list):
        self._check_hr()
        for vals in vals_list:
            if not self.env.su:
                # The duties and the status are worked out, never typed.
                for key in ('line_ids', 'state', 'grant_ids', 'confirmed_by_id', 'confirmed_date', 'named_by_id',
                            'confirmer_ids', 'leave_id', 'is_leaving', 'started_on', 'ended_on', 'user_id'):
                    vals.pop(key, None)
            vals['user_id'] = self.env['hr.employee'].sudo().browse(vals.get('employee_id')).user_id.id
        records = super().create(vals_list)
        for rec in records.sudo().filtered(lambda r: not r.line_ids):
            rec._ksw_build_lines()
            if not self.env.su and not rec.line_ids:
                raise UserError(_('%s has no approval step that waits for them alone: nobody needs to stand in.',
                                  rec.employee_id.name))
        return records

    def write(self, vals):
        if not self.env.su:
            keys = {k for k in vals if not k.startswith(('message_', 'activity_'))}
            if keys:
                self._check_hr()
                if keys - {'line_ids', 'date_from', 'date_to', 'reason', 'one_substitute_id'}:
                    raise UserError(_('The status changes only with its buttons.'))
                if any(r.state not in _OPEN for r in self.sudo()):
                    raise UserError(_('This one is closed.'))
                if keys & {'date_from', 'date_to'} and any(r.leave_id for r in self.sudo()):
                    raise UserError(_('The dates follow the time off request.'))
        res = super().write(vals)
        if not self.env.su and {'date_from', 'date_to'} & set(vals):
            self.sudo()._ksw_sync()
        return res

    def unlink(self):
        if any(r.grant_ids for r in self.sudo()):
            raise UserError(_('End it first: the substitute still holds the duties.'))
        if not self.env.su:
            self._check_hr()
        return super().unlink()

    def _ksw_last_day(self):
        self.ensure_one()
        return self.date_to or self.date_from + timedelta(days=3650)

    def _ksw_build_lines(self, substitute=None):
        """The duties only this person holds in the period, one line each."""
        self.ensure_one()
        rows = self.env['ksw.approval.duty']._ksw_scan(self.employee_id, self.date_from, self._ksw_last_day())
        self.env['ksw.substitution.line'].sudo().create([{
            'substitution_id': self.id, 'duty_id': row['duty'].id, 'description': row['label'],
            'targets': row['targets'], 'substitute_id': substitute.id if substitute else False,
        } for row in rows])

    # ------------------------------------------------------------------
    # Who confirms a name given outside the leave's approval
    # ------------------------------------------------------------------
    def _ksw_find_confirmers(self):
        """The absent person's manager; never the substitute, nor who named
        him. Else the GM; else another HR approver."""
        self.ensure_one()
        never = self.line_ids.substitute_id | self.named_by_id | self.user_id
        emp = self.employee_id
        for users in (emp.leave_manager_id or emp.parent_id.user_id, emp._ksw_gm_signer_users(),
                      self.env.ref(HR_APPROVER).sudo().user_ids):
            users = users.filtered('active') - never
            if users:
                return users
        return self.env['res.users']

    def _ksw_named(self):
        """After a name was given or changed on this page."""
        for rec in self.sudo():
            rec.write({'named_by_id': self.env.uid, 'confirmed_by_id': False, 'confirmed_date': False})
            manager = rec.employee_id.leave_manager_id or rec.employee_id.parent_id.user_id
            if manager == self.env.user and self.env.user not in rec.line_ids.substitute_id:
                # He is the one who would confirm it.
                rec.write({'confirmed_by_id': self.env.uid, 'confirmed_date': fields.Datetime.now()})
            rec._ksw_sync()

    def action_confirm(self):
        for rec in self.sudo():
            if rec.state != 'to_confirm':
                raise UserError(_('Nothing is waiting for a confirmation here.'))
            if not self.env.su and self.env.user not in rec.confirmer_ids:
                raise UserError(_('Only %s can confirm this.', ', '.join(rec.confirmer_ids.mapped('name'))))
            rec.write({'confirmed_by_id': self.env.uid, 'confirmed_date': fields.Datetime.now()})
            rec._ksw_sync()
        return True

    def action_send_back(self):
        for rec in self.sudo():
            if rec.state != 'to_confirm' or (not self.env.su and self.env.user not in rec.confirmer_ids):
                raise UserError(_('Only %s can send this back.', ', '.join(rec.confirmer_ids.mapped('name'))))
            rec.message_post(body=_('%(who)s asked for another substitute than %(names)s.', who=self.env.user.name,
                                    names=rec.substitute_names))
            rec.line_ids.with_context(ksw_substitution=SUBSTITUTION).write({'substitute_id': False})
            rec._ksw_sync()
        return True

    def action_end_now(self):
        """HR: the duties go back today, whatever the leave says."""
        self._check_hr()
        for rec in self.sudo():
            if rec.state in _OPEN:
                rec._ksw_close('ended' if rec.state == 'active' else 'cancelled',
                               _('Ended by %s.', self.env.user.name))
        return True

    def action_make_permanent(self):
        """The absent person has left: the substitute keeps the duties."""
        self._check_hr()
        for rec in self.sudo():
            if not rec.is_leaving or rec.state != 'active':
                raise UserError(_('Only for somebody who has left the company.'))
            if self.env.user in rec.line_ids.substitute_id and not self.env.su:
                raise UserError(_('Another HR approver decides this: you are the substitute.'))
            rec.grant_ids.unlink()
            rec.write({'state': 'ended', 'ended_on': fields.Datetime.now()})
            rec.message_post(body=_('%(who)s made it permanent: %(names)s keeps these duties.',
                                    who=self.env.user.name, names=rec.substitute_names))
        return True

    # ------------------------------------------------------------------
    # The one rule
    # ------------------------------------------------------------------
    @api.model
    def _ksw_today(self):
        return fields.Date.context_today(self.with_context(tz='Asia/Riyadh'))

    def _ksw_finished(self, today):
        """(status, reason) when it must close, else None."""
        self.ensure_one()
        leave = self.leave_id
        if not leave:
            if self.date_to and self.date_to < today and not self.is_leaving:
                return 'ended', _('The last day away has passed.')
            return None
        if leave.state in ('refuse', 'cancel', 'draft') or not leave._is_past_gm_final():
            return 'cancelled', _('The time off request is no longer approved.')
        if self.is_leaving:
            return None
        if leave.x_return_state == 'hr_confirmed':
            if not leave.x_return_date or leave.x_return_date <= today:
                return 'ended', _('The return was confirmed.')
        elif leave.x_return_state == 'not_applicable' and self.date_to and self.date_to < today:
            return 'ended', _('The last day away has passed.')
        return None

    def _ksw_sync(self):
        today = self._ksw_today()
        for rec in self.sudo():
            if rec.state not in _OPEN:
                continue
            leave = rec.leave_id
            if leave and not rec.is_leaving and leave.x_return_state not in ('extended', 'hr_confirmed') \
                    and (rec.date_from, rec.date_to) != (leave.request_date_from, leave.request_date_to):
                rec.write({'date_from': leave.request_date_from, 'date_to': leave.request_date_to})
            closing = rec._ksw_finished(today)
            if closing:
                rec._ksw_close(*closing)
                continue
            rec._ksw_drop_unavailable(today)
            if any(not line.substitute_id for line in rec.line_ids):
                rec._ksw_set_state('to_name')
            elif not rec.confirmed_by_id:
                rec._ksw_set_state('to_confirm')
            elif rec.date_from > today:
                rec._ksw_set_state('planned')
            elif rec.state != 'active' or rec.line_ids.filtered(lambda l: not l.is_given):
                rec._ksw_start()

    def _ksw_set_state(self, state):
        self.ensure_one()
        if self.state == state:
            return
        vals = {'state': state, 'confirmer_ids': [(5,)]}
        if state == 'to_confirm':
            vals['confirmer_ids'] = [(6, 0, self._ksw_find_confirmers().ids)]
        self.write(vals)
        if state == 'to_name':
            self._ksw_ask()
            return
        if state == 'to_confirm':
            partners = self.confirmer_ids.partner_id
            text = _('%(who)s named %(names)s to stand in for %(name)s. Please confirm.', who=self.named_by_id.name,
                     names=self.substitute_names, name=self.employee_id.name)
        else:
            return
        self._ksw_tell(partners, text)

    def _ksw_ask(self):
        self.ensure_one()
        hr = self.env.ref(HR_APPROVER).sudo().user_ids.filtered('active') - self.user_id
        self._ksw_tell(hr.partner_id, _(
            '%(name)s is away from %(date)s and is the only one for the duties below. Name a substitute.',
            name=self.employee_id.name, date=format_date(self.env, self.date_from)))

    def _ksw_tell(self, partners, text):
        self.ensure_one()
        body = Markup('<p>%s</p><ul>') % text
        for line in self.line_ids:
            body += Markup('<li>%s</li>') % line.description
        body += Markup('</ul>')
        self.message_post(body=body, partner_ids=partners.ids, subtype_xmlid='mail.mt_comment')

    def _ksw_drop_unavailable(self, today):
        """A substitute who left, or is on leave himself today, cannot act."""
        self.ensure_one()
        Duty = self.env['ksw.approval.duty']
        if self.date_from > today:
            return
        named = self.line_ids.substitute_id
        gone = named - Duty._ksw_available(named, today, today)
        lines = self.line_ids.filtered(lambda l: l.substitute_id in gone)
        if lines:
            self.message_post(body=_('%s is not available: another substitute is needed.',
                                     ', '.join(gone.mapped('name'))))
            lines.with_context(ksw_substitution=SUBSTITUTION).write({'substitute_id': False})
            self.write({'confirmed_by_id': False, 'confirmed_date': False})

    def _ksw_start(self):
        self.ensure_one()
        for line in self.line_ids.filtered(lambda l: not l.is_given):
            line._ksw_give()
        first = not self.started_on
        self.write({'state': 'active', 'confirmer_ids': [(5,)],
                    'started_on': self.started_on or fields.Datetime.now()})
        until = _('until the return is confirmed') if self.leave_id and not self.is_leaving else (
            _('until %s', format_date(self.env, self.date_to)) if self.date_to else _('until HR ends it'))
        self._ksw_tell(
            self.line_ids.substitute_id.partner_id | (self.user_id.partner_id if first else self.env['res.partner']),
            _('%(names)s stands in for %(name)s from today, %(until)s.', names=self.substitute_names,
              name=self.employee_id.name, until=until))

    def _ksw_close(self, state, reason):
        self.ensure_one()
        was_active = bool(self.grant_ids)
        self.line_ids._ksw_take_back()
        self.write({'state': state, 'ended_on': fields.Datetime.now(), 'confirmer_ids': [(5,)]})
        if was_active:
            self._ksw_tell(self.line_ids.substitute_id.partner_id | self.user_id.partner_id,
                           _('%(reason)s %(name)s has these duties again.', reason=reason, name=self.employee_id.name))
        else:
            self.message_post(body=reason)

    @api.model
    def _cron_sync(self):
        """Starts, ends, and catches approved leaves that slipped through (a
        type without the multi-step chain, a leave approved before this app)."""
        self.env['hr.leave'].sudo()._ksw_catch_up_substitutions()
        for rec in self.sudo().search([('state', 'in', _OPEN)]):
            try:
                with self.env.cr.savepoint():
                    rec._ksw_sync()
            except Exception:  # noqa: BLE001 - one bad record must not stop the others
                _logger.exception('Substitution %s could not be updated', rec.id)


class KswSubstitutionLine(models.Model):
    _name = 'ksw.substitution.line'
    _description = 'Duty of a Substitute'
    _order = 'substitution_id, id'
    _rec_name = 'description'

    substitution_id = fields.Many2one('ksw.substitution', required=True, ondelete='cascade', index=True)
    duty_id = fields.Many2one('ksw.approval.duty', required=True, readonly=True, ondelete='restrict')
    description = fields.Char(string='What It Covers', readonly=True)
    substitute_id = fields.Many2one('res.users', string='Substitute', index=True)
    candidate_ids = fields.Many2many('res.users', compute='_compute_candidate_ids')
    targets = fields.Json(readonly=True)
    is_given = fields.Boolean(string='Given', readonly=True)

    @api.depends('substitution_id.employee_id')
    def _compute_candidate_ids(self):
        for line in self:
            sub = line.substitution_id.sudo()
            line.candidate_ids = self.env['hr.leave']._ksw_substitute_candidates(sub.employee_id)

    @api.constrains('substitute_id')
    def _check_substitute(self):
        for line in self.sudo().filtered('substitute_id'):
            sub = line.substitution_id
            self.env['hr.leave']._ksw_check_can_stand_in(line.substitute_id, sub.employee_id, sub.date_from,
                                                         sub._ksw_last_day() if sub.date_to else sub.date_from)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise UserError(_('The duties are worked out by the system.'))
        return super().create(vals_list)

    def unlink(self):
        if not self.env.su:
            raise UserError(_('The duties are worked out by the system.'))
        return super().unlink()

    def write(self, vals):
        internal = self.env.context.get('ksw_substitution') is SUBSTITUTION
        if not self.env.su and not internal:
            self.env['ksw.substitution']._check_hr()
            if set(vals) - {'substitute_id'}:
                raise UserError(_('Only the substitute can be changed.'))
            if any(l.substitution_id.state not in _OPEN for l in self.sudo()):
                raise UserError(_('This one is closed.'))
        changed = self.browse()
        if 'substitute_id' in vals:
            changed = self.filtered(lambda l: l.substitute_id.id != (vals['substitute_id'] or False))
            changed.sudo()._ksw_take_back()
        res = super().write(vals)
        if changed and not internal:
            changed.substitution_id._ksw_named()
        return res

    # ------------------------------------------------------------------
    # Giving and taking back
    # ------------------------------------------------------------------
    def _ksw_current_targets(self):
        """Worked out again on the day: people joined or left the team since.
        A closed login (end of service) keeps what was recorded."""
        self.ensure_one()
        sub = self.substitution_id
        if sub.user_id.active and sub.employee_id.active:
            today = sub._ksw_today()
            for row in self.env['ksw.approval.duty']._ksw_scan(sub.employee_id, min(sub.date_from, today),
                                                               max(sub._ksw_last_day(), today)):
                if row['duty'] == self.duty_id:
                    self.write({'targets': row['targets'], 'description': row['label']})
                    return row['targets']
        return self.targets or []

    def _ksw_give(self):
        self.ensure_one()
        sub = self.substitution_id
        targets = self._ksw_current_targets()
        user = self.substitute_id.sudo()
        person = self.env['ksw.approval.duty']._ksw_employee_of(user)
        Grant = self.env['ksw.substitution.grant'].sudo()
        reason = _('Substitute for %s', sub.employee_id.name)
        ctx = {'ksw_substitution': SUBSTITUTION, 'ksw_access_reason': reason}
        rows = []
        # Rights first: naming a GM or an accountant grants them for good when
        # they are missing (_ksw_grant_capability), and then nobody takes them back.
        gids = {t['group'] for t in targets if t['kind'] == 'group'}
        shared = {g.res_id for g in Grant.search([('kind', '=', 'group'), ('new_id', '=', user.id)])}
        give = [gid for gid in sorted(gids) if gid not in user.group_ids.ids or gid in shared]
        # The user form holds one level per app and rewrites it on every save:
        # remember his own level, or saving his form meanwhile loses it.
        own = {g.privilege_id.id: g.id for g in user.group_ids if g.privilege_id and g.id not in shared}
        Groups = self.env['res.groups'].sudo()
        rows += [{'kind': 'group', 'res_id': gid, 'new_id': user.id,
                  'old_id': own.get(Groups.browse(gid).privilege_id.id, 0)} for gid in give]
        missing = [gid for gid in give if gid not in user.group_ids.ids]
        if missing:
            user.with_context(**ctx).write({'group_ids': [(4, gid) for gid in missing]})
        for target in targets:
            if target['kind'] == 'scope':
                have = set(user[target['field']].ids)
                for rid in target['ids']:
                    if rid not in have or Grant.search_count([
                            ('kind', '=', 'scope'), ('field', '=', target['field']), ('res_id', '=', rid),
                            ('new_id', '=', user.id)]):
                        rows.append({'kind': 'scope', 'field': target['field'], 'res_id': rid, 'new_id': user.id})
                user.with_context(**ctx).write({target['field']: [(4, rid) for rid in target['ids'] if rid not in have]})
            elif target['kind'] == 'add':
                rec = self.env[target['model']].sudo().browse(target['id']).exists()
                if not rec:
                    continue
                value = person if rec._fields[target['field']].comodel_name == 'hr.employee' else user
                key = {'kind': 'add', 'model': target['model'], 'field': target['field'], 'res_id': rec.id,
                       'new_id': value.id}
                if value not in rec[target['field']]:
                    rec.with_context(**ctx).write({target['field']: [(4, value.id)]})
                    rows.append(key)
                elif Grant.search_count([(k, '=', v) for k, v in key.items()]):
                    rows.append(key)
        rows += self._ksw_replace([t for t in targets if t['kind'] == 'set'], person, user, ctx)
        Grant.create([dict(row, substitution_id=sub.id, line_id=self.id) for row in rows])
        self.write({'is_given': True})
        self._ksw_refresh_rights()

    def _ksw_replace(self, targets, person, user, ctx):
        """Point the records at the substitute: his team, his departments. The
        substitute never becomes his own manager, nor the manager of somebody
        above him: they answer to the absent manager's own manager meanwhile."""
        away = self.substitution_id.employee_id
        above = self.env['hr.employee'].sudo()
        boss = person
        while boss and boss not in above:
            above |= boss
            boss = boss.parent_id
        rows, by_vals = [], defaultdict(lambda: defaultdict(list))
        wanted = defaultdict(dict)
        for target in targets:
            Model = self.env[target['model']].sudo().with_context(active_test=False)
            field = Model._fields[target['field']]
            old = away if field.comodel_name == 'hr.employee' else self.substitution_id.user_id
            new = person if field.comodel_name == 'hr.employee' else user
            for rec in Model.browse(target['ids']).exists():
                if rec[target['field']] != old:
                    continue
                value = new
                if target['model'] == 'hr.employee' and rec in above:
                    value = away.parent_id if field.comodel_name == 'hr.employee' else away.parent_id.user_id
                    if not value or value == rec or value == rec.user_id:
                        continue
                wanted[rec][target['field']] = value.id
                rows.append({'kind': 'set', 'model': target['model'], 'field': target['field'], 'res_id': rec.id,
                             'old_id': old.id, 'new_id': value.id})
        for rec, vals in wanted.items():
            by_vals[rec._name][tuple(sorted(self._ksw_employee_vals(rec, vals).items()))].append(rec.id)
        self._ksw_write_groups(by_vals, ctx)
        return rows

    @api.model
    def _ksw_employee_vals(self, rec, vals):
        """Changing the manager moves the time off approver with it (core):
        say what the approver must be, so nothing changes by itself."""
        if rec._name == 'hr.employee' and 'parent_id' in vals:
            for fname in ('leave_manager_id',):
                vals.setdefault(fname, rec[fname].id)
        return vals

    @api.model
    def _ksw_write_groups(self, by_vals, ctx):
        # Employees before departments (hr.department moves its people itself).
        for model in sorted(by_vals, key=lambda m: m != 'hr.employee'):
            for vals, ids in by_vals[model].items():
                self.env[model].sudo().with_context(**ctx).browse(ids).write(dict(vals))

    def _ksw_take_back(self):
        """Undo exactly the recorded grants; what somebody changed since stays."""
        ctx = {'ksw_substitution': SUBSTITUTION}
        Grant = self.env['ksw.substitution.grant'].sudo()
        for line in self.sudo():
            grants = Grant.search([('line_id', '=', line.id)])
            if not grants:
                line.write({'is_given': False})
                continue
            wanted = defaultdict(dict)
            later = []
            for grant in grants:
                key = [('kind', '=', grant.kind), ('model', '=', grant.model), ('field', '=', grant.field),
                       ('res_id', '=', grant.res_id), ('new_id', '=', grant.new_id), ('id', 'not in', grants.ids)]
                if grant.kind != 'set':
                    if not Grant.search_count(key):   # somebody else's absence still needs it
                        later.append((grant.kind, grant.model, grant.field, grant.res_id, grant.new_id, grant.old_id))
                    continue
                rec = self.env[grant.model].sudo().with_context(active_test=False).browse(grant.res_id).exists()
                if rec and rec[grant.field].id == grant.new_id:
                    wanted[rec][grant.field] = grant.old_id
            grants.unlink()
            by_vals = defaultdict(lambda: defaultdict(list))
            for rec, vals in wanted.items():
                by_vals[rec._name][tuple(sorted(self._ksw_employee_vals(rec, vals).items()))].append(rec.id)
            self._ksw_write_groups(by_vals, ctx)
            # Named lists first, rights last (the reverse of giving).
            for kind, model, field, res_id, new_id, old_id in sorted(later, key=lambda r: r[0] == 'group'):
                if kind == 'add':
                    self.env[model].sudo().with_context(**ctx).browse(res_id).exists().write({field: [(3, new_id)]})
                elif kind == 'scope':
                    self.env['res.users'].sudo().with_context(**ctx).browse(new_id).write({field: [(3, res_id)]})
                else:
                    user = self.env['res.users'].sudo().browse(new_id)
                    if res_id not in user.x_role_ids.group_ids.ids:   # a role gave it since: it stays
                        user.with_context(**ctx).write({'group_ids': [(3, res_id)]})
                        level = self.env['res.groups'].sudo().browse(old_id).exists()
                        if level and level.privilege_id not in user.group_ids.privilege_id:
                            user.with_context(**ctx).write({'group_ids': [(4, level.id)]})
            line.write({'is_given': False})
        self._ksw_refresh_rights()

    @api.model
    def _ksw_refresh_rights(self):
        """Record rules cache the id lists they get from the user's helpers."""
        self.env.flush_all()
        self.env.registry.clear_cache()


class KswSubstitutionGrant(models.Model):
    """What a substitute was given, so exactly that is taken back."""
    _name = 'ksw.substitution.grant'
    _description = 'Right Given to a Substitute'

    substitution_id = fields.Many2one('ksw.substitution', required=True, ondelete='cascade', index=True)
    line_id = fields.Many2one('ksw.substitution.line', required=True, ondelete='cascade', index=True)
    kind = fields.Selection([('group', 'Access right'), ('add', 'Added to a list'), ('set', 'Replaced'),
                             ('scope', 'Added to the login')], required=True)
    model = fields.Char()
    field = fields.Char()
    res_id = fields.Integer(required=True)
    old_id = fields.Integer()
    new_id = fields.Integer(required=True, index=True)
    summary = fields.Char(compute='_compute_summary', string='What')

    @api.depends('kind', 'model', 'field', 'res_id')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = rec.summary

    @api.depends('kind', 'model', 'field', 'res_id')
    def _compute_summary(self):
        for rec in self.sudo():
            if rec.kind == 'group':
                rec.summary = self.env['res.groups'].sudo().browse(rec.res_id).exists().display_name or ''
                continue
            model = 'res.users' if rec.kind == 'scope' else rec.model
            field = self.env[model]._fields.get(rec.field) if model in self.env else None
            if field is None:
                rec.summary = rec.field
                continue
            target = field.comodel_name if rec.kind == 'scope' else model
            record = self.env[target].sudo().with_context(active_test=False).browse(rec.res_id).exists()
            rec.summary = '%s: %s' % (field._description_string(self.env), record.display_name or '')

    @api.model
    def _ksw_borrowed(self, user):
        """What `user` only holds because he stands in for somebody: not his to
        pass on (HR names another substitute for that person instead)."""
        person = self.env['ksw.approval.duty']._ksw_employee_of(user)
        keys = set()
        for grant in self.sudo().search([('new_id', 'in', [user.id, person.id])]):
            if grant.kind == 'group' and grant.new_id == user.id:
                keys.add(('group', grant.res_id))
            elif grant.kind == 'scope' and grant.new_id == user.id:
                keys.add(('scope', grant.field, grant.res_id))
            elif grant.kind in ('add', 'set'):
                comodel = self.env[grant.model]._fields[grant.field].comodel_name
                if grant.new_id == (person.id if comodel == 'hr.employee' else user.id):
                    keys.add((grant.model, grant.field, grant.res_id))
        return keys
