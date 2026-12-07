from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

PARAM_POOL = 'ksw_vehicle_custody_ledger.pool_account'
POOL_CODE = '2110010112'      # «تشييك سيارات متوقفه للبيع»: a vehicle with no driver
AMANAT_PREFIX = '2110010'     # «امانات السائقين», one account per driver


class KswFleetVehicle(models.Model):
    _inherit = 'ksw.fleet.vehicle'

    # Read through sudo: the account sits on the employee, readable by HR
    # only, and Accounting needs the list.
    x_custodian_amanat_missing = fields.Boolean(
        string='Custodian Without Deposits Account', compute='_compute_custodian_amanat_missing',
        compute_sudo=True, search='_search_custodian_amanat_missing')

    def _compute_custodian_amanat_missing(self):
        for vehicle in self:
            vehicle.x_custodian_amanat_missing = bool(
                vehicle.x_custodian_id and not vehicle.x_custodian_id.sudo().x_amanat_account_id)

    def _search_custodian_amanat_missing(self, operator, value):
        if operator in ('in', 'not in'):
            wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        ids = self.sudo().search([('x_custodian_id', '!=', False),
                                  ('x_custodian_id.x_amanat_account_id', '=', False)]).ids
        return [('id', 'in' if wanted else 'not in', ids)]


class KswVehicleInspection(models.Model):
    _inherit = 'ksw.vehicle.inspection'

    amanat_move_id = fields.Many2one('account.move', string='Deposits Entry (أمانات)', readonly=True, copy=False,
                                     groups='account.group_account_readonly,KSW_vehicle_custody.group_custody_accounting')
    amanat_error = fields.Char(string='Not Booked', readonly=True, copy=False)
    # Stage 1 (BAS is the source): the voucher Accounting keys in BAS, built
    # here for comparison, not posted.
    amanat_proposal = fields.Html(string='Deposits Voucher (for BAS)', readonly=True, copy=False, sanitize=False)

    def _ksw_charge(self):
        res = super()._ksw_charge()
        self.filtered(lambda i: i.charge_kind == 'clearance')._ksw_post_amanat()
        return res

    # ------------------------------------------------------------------
    def _ksw_pool_account(self):
        value = self.env['ir.config_parameter'].sudo().get_param(PARAM_POOL)
        Account = self.env['account.account'].sudo()
        account = Account.browse(int(value)).exists() if value and value.isdigit() else Account
        return account or Account.search([('code', '=', POOL_CODE)], limit=1)

    def _ksw_amanat_sides(self):
        """(outgoing employee, outgoing account), (incoming employee, incoming
        account): a side with no driver is the pool account."""
        self.ensure_one()
        handover = self.handover_id
        pool = self._ksw_pool_account()
        out_emp = handover.previous_employee_id if handover.kind != 'receive' else self.env['hr.employee']
        in_emp = handover.new_employee_id if handover.kind != 'hand_in' else self.env['hr.employee']
        out_acc = out_emp.sudo().x_amanat_account_id if out_emp else pool
        in_acc = in_emp.sudo().x_amanat_account_id if in_emp else pool
        return (out_emp, out_acc), (in_emp, in_acc)

    def _ksw_post_amanat(self):
        """Book the check as BAS does: debit the outgoing driver's أمانات with
        the total, credit the incoming driver's item by item."""
        Ledger = self.env['ksw.payroll.ledger'].sudo()
        Line = self.env['account.move.line']
        for inspection in self.sudo().filtered(lambda i: not i.amanat_move_id and i.total_value > 0):
            date = fields.Date.context_today(self)
            if not Ledger._applies(date):
                inspection.amanat_error = _('The ledger posts from %s (Settings ▸ Payroll).', Ledger._start_date() or '-')
                continue
            for employee in (inspection.handover_id.previous_employee_id, inspection.handover_id.new_employee_id):
                if employee and not employee.sudo().x_amanat_account_id:
                    employee._ksw_ensure_account('amanat')   # created as BAS names them
            (out_emp, out_acc), (in_emp, in_acc) = inspection._ksw_amanat_sides()
            if not (out_acc and in_acc):
                inspection.amanat_error = _('Set the pool account (%s), then press Book.', POOL_CODE)
                inspection._ksw_amanat_todo()
                continue
            vehicle = inspection.vehicle_id.name
            out_name = out_emp.name or _('the holding pool')
            in_name = in_emp.name or _('the holding pool')
            lines = [(out_acc, inspection.total_value,
                      _('Check %(v)s to %(t)s on %(d)s', v=vehicle, t=in_name, d=date), None,
                      Line._ksw_employee_vals(out_emp))]
            for line in inspection.line_ids.filtered('value'):
                pct = ' %g%%' % line.percent if line.line_type == 'percent' and line.percent else ''
                lines.append((in_acc, -line.value,
                              _('Check %(v)s from %(f)s %(i)s%(p)s', v=vehicle, f=out_name, i=line.name, p=pct), None,
                              Line._ksw_employee_vals(in_emp)))
            if self.env['hr.employee']._ksw_ledger_source() == 'bas':
                inspection.write({'amanat_proposal': inspection._ksw_proposal_html(lines), 'amanat_error': False})
                inspection.message_post(body=_('Deposits voucher prepared for BAS (BAS is still the source of '
                                               'the personal accounts): key it there as shown.'),
                                        subtype_xmlid='mail.mt_note')
                continue
            journal = inspection._ksw_amanat_journal(out_acc.company_ids[:1] or self.env.company)
            try:
                move = Ledger._move(journal, date, _('Check %(v)s (%(i)s)', v=vehicle, i=inspection.name), lines)
            except UserError as error:
                inspection.amanat_error = str(error)
                inspection._ksw_amanat_todo()
                continue
            inspection.write({'amanat_move_id': move.id, 'amanat_error': False})
            inspection.message_post(body=Markup(_('Booked in the drivers\' deposits (أمانات): <b>%(m)s</b>, '
                                                  '%(o)s debited %(t)s, %(n)s credited.')) % {
                'm': move.name, 'o': out_name, 'n': in_name, 't': '{:,.2f}'.format(inspection.total_value)},
                subtype_xmlid='mail.mt_note')
            inspection.activity_ids.filtered(lambda a: a.summary and a.summary.startswith('أمانات')).unlink()

    def _ksw_proposal_html(self, lines):
        rows = Markup('').join(Markup('<tr><td>%(c)s</td><td>%(n)s</td><td>%(l)s</td>'
                                      '<td class="text-end">%(d)s</td><td class="text-end">%(k)s</td></tr>') % {
            'c': account.code, 'n': account.name, 'l': label,
            'd': '{:,.2f}'.format(amount) if amount > 0 else '', 'k': '{:,.2f}'.format(-amount) if amount < 0 else ''}
            for account, amount, label, _analytic, _extra in lines)
        return Markup('<table class="table table-sm"><thead><tr><th>%(c)s</th><th>%(a)s</th><th>%(l)s</th>'
                      '<th class="text-end">%(d)s</th><th class="text-end">%(k)s</th></tr></thead><tbody>%(r)s'
                      '</tbody></table>') % {'c': _('Code'), 'a': _('Account'), 'l': _('Description'),
                                             'd': _('Debit'), 'k': _('Credit'), 'r': rows}

    def _ksw_amanat_journal(self, company):
        Journal = self.env['account.journal'].sudo()
        journal = Journal.search([('company_id', '=', company.id), ('code', '=', 'AMN')], limit=1)
        if not journal:
            journal = Journal.create({'name': "Drivers' Deposits", 'code': 'AMN', 'type': 'general',
                                      'company_id': company.id})
            if self.env['res.lang']._lang_get('ar_001'):
                journal.update_field_translations('name', {'ar_001': 'أمانات السائقين'})
        return journal

    def _ksw_amanat_todo(self):
        group = self.env.ref('KSW_vehicle_custody.group_custody_accounting')
        technical = self.env.ref('base.user_admin') | self.env.ref('base.user_root')
        for inspection in self:
            for user in group.all_user_ids.filtered(lambda u: u.active and not u.share) - technical:
                inspection.activity_schedule('mail.mail_activity_data_todo', user_id=user.id,
                                             summary='أمانات: %s' % inspection.vehicle_id.name,
                                             note=inspection.amanat_error)

    def action_book_amanat(self):
        if not (self.env.su or self.env.user.has_group('KSW_vehicle_custody.group_custody_accounting')
                or self.env.user.has_group('base.group_system')):
            raise UserError(_('Only Accounting books the deposits entry.'))
        self.filtered(lambda i: i.charge_kind == 'clearance' and i.state == 'done')._ksw_post_amanat()
        return True
