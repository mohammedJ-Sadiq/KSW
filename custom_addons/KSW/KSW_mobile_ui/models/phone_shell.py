"""The phone shell (Dec 2026, second design): Home, Search and Me.

Tapping a "Waiting for you" row on a phone opens that source's waiting list
(`ksw_todo_items(source_id)`), the records behind the counter as the user sees
them. A row may offer swipe actions through `_ksw_todo_actions`; anything else
opens the record, where the step's buttons sit in the bottom bar. A swipe
action is re-checked here (the record must still be waiting for this user and
offer that method) and then runs the model's own method, so every server-side
guard still applies.
"""
import logging

from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain
from odoo.tools.safe_eval import safe_eval

_logger = logging.getLogger(__name__)

TODO_LIMIT = 30


class KswTodoBase(models.AbstractModel):
    _inherit = 'base'

    def _ksw_todo_actions(self):
        """{record id: [{'method', 'label', 'danger'}]}: actions safe to run from
        a swipe on a waiting row (no figures to review first). None by default.
        A `danger` action is confirmed on the phone before it runs."""
        return {}

    def _ksw_todo_subtitle(self):
        """Where the record stands: the chip on a waiting row, and the toast after a swipe."""
        self.ensure_one()
        for name in ('x_next_text', 'x_status_text'):
            if name in self._fields and self[name]:
                return str(self[name])
        if 'state' in self._fields and self._fields['state'].type == 'selection' and self.state:
            return dict(self._fields['state']._description_selection(self.env)).get(self.state, '')
        return ''

    def _ksw_has_outcome(self):
        """True on a model that says its outcome in words (`_ksw_outcome`)."""
        return False

    def _ksw_request_kind(self):
        """What My requests calls this kind of record: the model's name, unless
        the model has a better word for it."""
        return self.env['ir.model']._get(self._name).name or self._description

    def _ksw_outcome(self):
        """What is being decided, in one line a phone reads at a glance:
        "Annual Vacation · 13 days · 3 Sep – 15 Sep · balance after 9 days".
        The waiting row, My requests and the push all print the same line.
        A chain says it by overriding this and `_ksw_has_outcome`."""
        self.ensure_one()
        return self.display_name or ''

    def _ksw_todo_row(self):
        """A waiting row: {title, subtitle, chip}. The person the record is
        about, then what is being decided, then where it stands."""
        self.ensure_one()
        employee = self.employee_id.sudo().name if 'employee_id' in self._fields and self.employee_id else ''
        name = self.display_name or ''
        if self._ksw_has_outcome():
            title, subtitle = employee or name, self._ksw_outcome()
        elif employee and employee != name:
            title = employee
            subtitle = name.replace(employee, '').strip(' :-·,') or name
        else:
            title, subtitle = name, ''
        return {'title': title, 'subtitle': subtitle, 'chip': self._ksw_todo_subtitle()}


class KswHomeInboxSource(models.Model):
    _inherit = 'ksw.home.inbox.source'

    @api.model
    def ksw_todo_items(self, source_id=None):
        """[{source, name, icon, count, items: [{id, model, title, subtitle, chip, days, actions}]}]
        for every source, or only `source_id` (the row tapped on Home)."""
        groups = []
        today = fields.Datetime.now()
        sources = self.browse(int(source_id)).exists() if source_id else self.search([])
        for source in sources._visible_to_user():
            Model = self.env.get(source.model_name)
            if Model is None or not Model.has_access('read'):
                continue
            try:
                domain = safe_eval(source.domain, source._eval_context())
                count = Model.search_count(domain)
                if not count:
                    continue
                records = Model.search(domain, limit=TODO_LIMIT)
                actions = records._ksw_todo_actions()
            except Exception:  # noqa: BLE001 - one bad source must not empty To-Do
                _logger.warning('To-Do source %s (%s) failed', source.id, source.model_name, exc_info=True)
                continue
            items = []
            for rec in records:
                since = rec.write_date or rec.create_date
                items.append({
                    'id': rec.id,
                    'model': rec._name,
                    **rec._ksw_todo_row(),
                    'days': (today - since).days if since else 0,
                    'actions': actions.get(rec.id, []),
                })
            groups.append({'source': source.id, 'name': source.name, 'icon': source.icon or 'fa-inbox',
                           'count': count, 'items': items,
                           'app_id': self._app_for_model(source.model_name)})
        return groups

    @api.model
    def ksw_todo_run(self, model, res_id, method):
        """Run one swipe action, re-checked: still waiting for me, still offered.
        Returns the action the method opened, or where the record now stands."""
        Model = self.env.get(model)
        if Model is None:
            raise UserError(_('This record is no longer available.'))
        record = Model.browse(int(res_id)).exists()
        if not record or ('x_is_pending_my_action' in record._fields and not record.x_is_pending_my_action):
            raise UserError(_('This is no longer waiting for you.'))
        offered = [a['method'] for a in record._ksw_todo_actions().get(record.id, [])]
        if method not in offered:
            raise UserError(_('Open the record to do this.'))
        result = getattr(record, method)()
        if isinstance(result, dict) and result.get('type'):
            return result
        try:
            now = record._ksw_todo_subtitle()
        except Exception:  # noqa: BLE001 - the user may no longer read it after their step
            now = ''
        return {'now': now}


class ResUsers(models.Model):
    _inherit = 'res.users'

    # What people ask for from a phone: (key, icon, how to open). A spec is a
    # model (a new form) or an action xml id, optionally opened on a new form.
    _KSW_LAUNCHERS = [
        ('time_off', 'fa-plane', {'model': 'hr.leave'}),
        ('loan', 'fa-money', {'xmlid': 'KSW_deduction.action_ksw_loan_request'}),
        ('it', 'fa-laptop', {'xmlid': 'KSW_helpdesk.action_it_catalogue'}),
        ('hr', 'fa-id-badge', {'xmlid': 'KSW_hr_helpdesk.action_hr_catalogue'}),
        ('workshop', 'fa-wrench', {'model': 'ksw.workshop.request'}),
        ('vehicles', 'fa-truck', {'xmlid': 'KSW_fleet_allocation.action_ksw_fleet_request_addition', 'form': True}),
        ('employees', 'fa-users', {'xmlid': 'KSW_employee_transfer.action_ksw_employee_addition', 'form': True}),
    ]

    @api.model
    def ksw_mobile_launchers(self):
        """The New sheet, grouped like Jisr's request catalogue: each entry the
        user can actually use, as a ready action, with a short label for the
        quick actions on Home."""
        labels = {
            'time_off': (_('Time off'), _('Time off')),
            'loan': (_('A loan or an advance'), _('Loan')),
            'it': (_('IT help'), _('IT help')),
            'hr': (_('HR: a certificate, a question, a change'), _('HR request')),
            'workshop': (_('Workshop: a vehicle problem'), _('Workshop')),
            'vehicles': (_('Vehicles for my department'), _('Vehicles')),
            'employees': (_('Employees for my department'), _('Employees')),
        }
        groups = {
            'time_off': _('Time and HR'), 'hr': _('Time and HR'), 'employees': _('Time and HR'),
            'loan': _('Money'),
            'workshop': _('Vehicles'), 'vehicles': _('Vehicles'),
            'it': _('IT'),
        }
        result = []
        for key, icon, spec in self._KSW_LAUNCHERS:
            action = self._ksw_launcher_action(spec)
            if action:
                label, short = labels[key]
                action['name'] = label
                result.append({'key': key, 'label': label, 'short': short, 'group': groups[key],
                               'icon': icon, 'action': action})
        return result

    @api.model
    def _ksw_launcher_action(self, spec):
        if spec.get('model'):
            Model = self.env.get(spec['model'])
            if Model is None or not Model.has_access('create'):
                return False
            return {'type': 'ir.actions.act_window', 'res_model': spec['model'],
                    'views': [[False, 'form']], 'target': 'current'}
        if not self.env.ref(spec['xmlid'], raise_if_not_found=False):
            return False
        try:
            action = self.env['ir.actions.act_window']._for_xml_id(spec['xmlid'])
        except Exception:  # noqa: BLE001 - an action the user cannot read is not offered
            return False
        Model = self.env.get(action.get('res_model') or '')
        if Model is None or not Model.has_access('read'):
            return False
        if spec.get('form'):
            if not Model.has_access('create'):
                return False
            action.update(views=[[False, 'form']], view_mode='form', res_id=False)
        return action

    # My requests (Jisr's "Your requests", Dec 2026): what the user asked for,
    # across apps, with where each one stands and who it waits on. Per model:
    # who asked (any of these fields is the user), states that end it badly,
    # states that end it well, extra domain, icon.
    _KSW_MY_REQUESTS = [
        ('hr.leave', ['employee_id'], ('refuse', 'cancel'), ('validate',), [], 'fa-plane'),
        ('ksw.deduction', ['employee_id'], ('cancelled',), ('active', 'completed'), [('is_loan', '=', True)], 'fa-money'),
        ('helpdesk.ticket', ['raised_by_id', 'employee_id'], ('cancelled', 'refused'), ('resolved', 'closed'), [], 'fa-laptop'),
        ('ksw.hr.ticket', ['raised_by_id', 'employee_id'], ('withdrawn', 'refused'), ('resolved',), [], 'fa-id-badge'),
        ('ksw.workshop.request', ['employee_id'], ('rejected',), ('completed',), [], 'fa-wrench'),
        ('ksw.fleet.request', ['user_id'], ('cancelled',), ('done',), [], 'fa-truck'),
        ('ksw.document.request', ['requested_by_id', 'employee_id'], ('cancelled',), ('done',), [], 'fa-file-text-o'),
        ('ksw.employee.request', ['requested_by_id'], ('cancelled',), ('done',), [], 'fa-users'),
        ('purchase.request', ['requested_by'], ('rejected',), ('approved', 'in_progress', 'done'), [], 'fa-shopping-cart'),
    ]
    _KSW_MY_REQUESTS_DAYS = 30

    @api.model
    def _ksw_annual_balance(self):
        """The user's annual leave balance today, in days, or None."""
        employee = self.env.user.employee_id
        if not employee or 'ksw.annual.leave' not in self.env:
            return None
        record = self.env['ksw.annual.leave'].sudo().search([('employee_id', '=', employee.id)], limit=1)
        if not record:
            return None
        return round(record.total_accrued_days - record._annual_days_taken(), 2)

    @api.model
    def ksw_my_requests(self, limit=20):
        """{balance, open, rows: [{model, id, icon, title, kind, status, tone, waiting, date}]}:
        the user's open requests first, then those decided in the last 30 days."""
        uid = self.env.uid
        since = fields.Datetime.now() - timedelta(days=self._KSW_MY_REQUESTS_DAYS)
        open_rows, done_rows = [], []
        for model, people, bad, good, extra, icon in self._KSW_MY_REQUESTS:
            Model = self.env.get(model)
            if Model is None or not Model.has_access('read'):
                continue
            mine = []
            for name in people:
                field = Model._fields.get(name)
                if field is None or field.type != 'many2one':
                    continue
                path = name if field.comodel_name == 'res.users' else f'{name}.user_id'
                mine.append([(path, '=', uid)])
            if not mine:
                continue
            ended = list(bad) + list(good)
            domain = Domain.OR(mine) & Domain(extra) & (
                Domain('state', 'not in', ended) | Domain('write_date', '>=', since))
            try:
                records = Model.search(domain, order='write_date desc', limit=limit)
                labels = dict(Model._fields['state']._description_selection(self.env))
                for rec in records:
                    state = rec.state
                    tone = 'bad' if state in bad else 'ok' if state in good else 'open'
                    status = rec._ksw_todo_subtitle() if tone == 'open' else labels.get(state, '')
                    title = rec._ksw_outcome() if rec._ksw_has_outcome() else rec.display_name
                    waiting = ''
                    if tone == 'open' and 'x_waiting_on' in rec._fields:
                        waiting = rec.x_waiting_on or ''
                        field = rec._fields['x_waiting_on']
                        if waiting and field.type == 'selection':
                            # A Selection holds a key: a vehicle receipt read "arrival".
                            waiting = dict(field._description_selection(self.env)).get(waiting, '')
                    row = {
                        'model': model, 'id': rec.id, 'icon': icon, 'kind': rec._ksw_request_kind(),
                        'title': title, 'status': status or labels.get(state, ''), 'tone': tone,
                        'waiting': waiting,
                        'date': fields.Date.to_string((rec.create_date or rec.write_date).date()),
                        'sort': rec.write_date,
                    }
                    (open_rows if tone == 'open' else done_rows).append(row)
            except Exception:  # noqa: BLE001 - one app's failure must not empty My requests
                _logger.warning('My requests: %s failed', model, exc_info=True)
        open_rows.sort(key=lambda r: r['sort'], reverse=True)
        done_rows.sort(key=lambda r: r['sort'], reverse=True)
        rows = (open_rows + done_rows)[:limit]
        for row in rows:
            row.pop('sort')
        return {'balance': self._ksw_annual_balance(), 'open': len(open_rows), 'rows': rows}

    @api.model
    def ksw_me_data(self):
        """The Me tab: who I am, my own screens, and the other language."""
        user = self.env.user
        employee = user.employee_id.sudo()
        langs = self.env['res.lang'].get_installed()
        other = [(code, name) for code, name in langs if code != user.lang][:1]
        links = [{'key': 'messages', 'icon': 'fa-comments', 'label': _('Messages'),
                  'action': 'mail.action_discuss'}]
        time_off = self._ksw_launcher_action({'xmlid': 'hr_holidays.hr_leave_action_my'})
        if time_off:
            time_off['name'] = _('My time off')
            balance = self._ksw_annual_balance()
            links.append({'key': 'time_off', 'icon': 'fa-plane', 'label': _('My time off'), 'action': time_off,
                          'value': _('%s days left', ('%.2f' % balance).rstrip('0').rstrip('.') or '0')
                          if balance is not None else ''})
        return {
            'name': user.name,
            'job': employee.job_title or '',
            'department': employee.department_id.name or '',
            'lang': dict(langs).get(user.lang, user.lang),
            'other_lang': {'code': other[0][0], 'name': other[0][1].split(' / ')[-1]} if other else False,
            'links': links,
        }

    @api.model
    def ksw_passkey_offer(self):
        """Offer Face ID / fingerprint sign-in (KSW Mobile Blueprint) when Odoo's
        passkeys are installed and the user has none yet."""
        if 'auth_passkey_key_ids' not in self._fields:
            return False
        return not self.env.user.sudo().auth_passkey_key_ids

    @api.model
    def ksw_set_lang(self, code):
        """Switch my own language to another installed one."""
        if code not in dict(self.env['res.lang'].get_installed()):
            raise UserError(_('This language is not installed.'))
        self.env.user.sudo().write({'lang': code})
        return True
