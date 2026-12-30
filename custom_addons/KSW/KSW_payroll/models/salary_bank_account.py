"""Who changes the account a salary is paid into (Dec 2026, audit H2).

Every HR tier could add or change any employee's IBAN. One duty now owns it:
the **Payroll Administrator** (``om_hr_payroll.group_hr_payroll_manager``), the
access of the person who runs payroll. No name in the code: giving or taking
the access moves the duty.

* The guard sits on the data, not on a button: the employee's accounts
  (``bank_account_ids``, ``salary_distribution``) and the account record itself.
* Settings, Payroll, "Salary bank accounts are confirmed by" is empty by
  default: the administrator changes accounts directly. Name somebody there and
  a change becomes a request (``ksw.salary.bank.request``) that waits on that
  person's Home; salaries go to the old account until it is confirmed.
"""
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.addons.KSW_form_guide import at_field

from .hr_payslip import PAYROLL_MANAGER_GROUP

# Saving these does not change where the money goes.
_BANK_FREE_FIELDS = frozenset({'color', 'sequence', 'note'})


class ResCompany(models.Model):
    _inherit = 'res.company'

    x_salary_bank_confirmer_ids = fields.Many2many(
        'res.users', 'ksw_company_salary_bank_confirmer_rel', 'company_id', 'user_id',
        string='Salary Bank Accounts Are Confirmed By', domain=[('share', '=', False)],
        help='Empty: a Payroll Administrator changes the account an employee is paid into directly. '
             'With people named here, a change waits until one of them confirms it, and salaries go to '
             'the old account until then.')


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    x_salary_bank_confirmer_ids = fields.Many2many(
        related='company_id.x_salary_bank_confirmer_ids', readonly=False)


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _ksw_may_change_salary_bank(self):
        self.ensure_one()
        return self.has_group(PAYROLL_MANAGER_GROUP)


def _check_salary_bank_right(env, employees):
    """Refuse a direct change of these employees' salary accounts."""
    if env.su or not employees:
        return
    names = ', '.join(employees.sudo().mapped('name')[:3])
    if not env.user._ksw_may_change_salary_bank():
        raise UserError(_(
            'Only a Payroll Administrator can change the bank account a salary is paid into (%(names)s).',
            names=names))
    if employees.sudo().company_id.x_salary_bank_confirmer_ids or env.company.sudo().x_salary_bank_confirmer_ids:
        raise UserError(_(
            'A salary bank account changes only once it is confirmed. Open the employee (%(names)s) and '
            'use "Change Salary Bank Account".', names=names))


class ResPartnerBank(models.Model):
    _inherit = 'res.partner.bank'

    def _ksw_salary_employees(self):
        """Employees paid into these accounts. Read from the employee's own
        link: `employee_id` only knows accounts whose holder is the employee's
        contact, and most KSW accounts belong to a separate contact."""
        if not self.ids:
            return self.env['hr.employee']
        Employee = self.env['hr.employee'].sudo().with_context(active_test=False)
        return Employee.search([('bank_account_ids', 'in', self.ids)])

    def write(self, vals):
        if not self.env.su:
            keys = [k for k in vals if k in self._fields and k not in _BANK_FREE_FIELDS]
            changed = self.browse()
            for bank in self.sudo() if keys else self.browse():
                for key in keys:
                    field = bank._fields[key]
                    new = field.convert_to_record(field.convert_to_cache(vals[key], bank), bank)
                    if new != bank[key]:
                        changed |= bank
                        break
            _check_salary_bank_right(self.env, changed._ksw_salary_employees())
        return super().write(vals)

    def unlink(self):
        _check_salary_bank_right(self.env, self._ksw_salary_employees())
        return super().unlink()


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    # Not group-gated: the form's readonly= reads it for every HR tier (#31).
    x_can_edit_salary_bank = fields.Boolean(compute='_compute_salary_bank_rights')
    x_can_request_salary_bank = fields.Boolean(compute='_compute_salary_bank_rights')

    @api.depends_context('uid')
    @api.depends('company_id')
    def _compute_salary_bank_rights(self):
        may = self.env.user._ksw_may_change_salary_bank()
        for emp in self:
            company = emp.sudo().company_id or self.env.company.sudo()
            confirmed = bool(company.x_salary_bank_confirmer_ids)
            emp.x_can_edit_salary_bank = may and not confirmed
            emp.x_can_request_salary_bank = may and confirmed and bool(emp.id)

    @staticmethod
    def _ksw_m2m_changes(current_ids, value):
        """Would these x2many commands change the set of linked records?
        An inline edit (1, id, vals) reaches the account's own write()."""
        current = set(current_ids)
        for cmd in value or ():
            if isinstance(cmd, int):
                return set(value) != current
            op = cmd[0]
            if op == 0:
                return True
            if op in (2, 3) and cmd[1] in current:
                return True
            if op == 4 and cmd[1] not in current:
                return True
            if op == 5 and current:
                return True
            if op == 6 and set(cmd[2] or ()) != current:
                return True
        return False

    def _check_salary_bank_vals(self, vals):
        if self.env.su:
            return
        touched = self.browse()
        for emp in self.sudo():
            if 'bank_account_ids' in vals and self._ksw_m2m_changes(
                    emp.bank_account_ids.ids, vals['bank_account_ids']):
                touched |= emp
            elif 'salary_distribution' in vals and (
                    vals['salary_distribution'] or {}) != (emp.salary_distribution or {}):
                touched |= emp
        _check_salary_bank_right(self.env, touched)

    @api.model_create_multi
    def create(self, vals_list):
        employees = super().create(vals_list)
        if not self.env.su:
            given = self.browse()
            for emp, vals in zip(employees, vals_list):
                if self._ksw_m2m_changes([], vals.get('bank_account_ids')):
                    given |= emp
            _check_salary_bank_right(self.env, given)
        return employees

    def write(self, vals):
        if 'bank_account_ids' in vals or 'salary_distribution' in vals:
            self._check_salary_bank_vals(vals)
        return super().write(vals)

    def action_request_salary_bank(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Change Salary Bank Account'),
            'res_model': 'ksw.salary.bank.request', 'view_mode': 'form',
            'context': {'default_employee_id': self.id},
        }


class KswSalaryBankRequest(models.Model):
    _name = 'ksw.salary.bank.request'
    _description = 'Salary Bank Account Change'
    _inherit = ['mail.thread']
    _order = 'id desc'

    employee_id = fields.Many2one('hr.employee', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='employee_id.company_id', store=True)
    acc_number = fields.Char(string='New Account Number (IBAN)', required=True, tracking=True)
    bank_id = fields.Many2one('res.bank', string='Bank', tracking=True)
    acc_holder_name = fields.Char(string='Account Holder', help='Empty: the employee.')
    old_acc_number = fields.Char(string='Account Used Now', readonly=True, copy=False)
    reason = fields.Text(string='Reason')
    attachment_ids = fields.Many2many('ir.attachment', string='Bank Letter')
    state = fields.Selection(
        [('waiting', 'Waiting for Confirmation'), ('done', 'Confirmed'), ('refused', 'Refused')],
        default='waiting', required=True, readonly=True, copy=False, tracking=True, index=True)
    requested_by_id = fields.Many2one('res.users', readonly=True, copy=False, string='Requested By')
    decided_by_id = fields.Many2one('res.users', readonly=True, copy=False, string='Decided By')
    decided_date = fields.Datetime(readonly=True, copy=False, string='Decided On')
    refuse_reason = fields.Char(string='Why Refused', copy=False)
    x_is_pending_my_action = fields.Boolean(
        string='Waiting for Me', compute='_compute_is_pending_my_action', search='_search_is_pending_my_action')

    @api.depends('employee_id', 'acc_number')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = _('%(name)s: new salary account', name=rec.employee_id.sudo().name or '')

    # --- who confirms
    def _ksw_confirmers(self):
        self.ensure_one()
        company = self.sudo().company_id or self.env.company.sudo()
        return company.x_salary_bank_confirmer_ids.filtered('active') - self.sudo().requested_by_id

    @api.model
    def _pending_domain(self):
        companies = self.env['res.company'].sudo().search([('x_salary_bank_confirmer_ids', 'in', self.env.uid)])
        return [('state', '=', 'waiting'), ('company_id', 'in', companies.ids),
                ('requested_by_id', '!=', self.env.uid)]

    @api.depends_context('uid')
    @api.depends('state', 'requested_by_id', 'company_id')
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

    # --- the request itself is written by its requester, the decision by its buttons
    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and not self.env.user._ksw_may_change_salary_bank():
            raise UserError(_('Only a Payroll Administrator can ask to change a salary bank account.'))
        Employee = self.env['hr.employee'].sudo()
        for vals in vals_list:
            emp = Employee.browse(vals.get('employee_id'))
            vals.update(state='waiting', requested_by_id=self.env.uid, decided_by_id=False, decided_date=False,
                        refuse_reason=False,
                        old_acc_number=', '.join(emp.bank_account_ids.mapped('acc_number')) or False)
        records = super().create(vals_list)
        for rec in records:
            confirmers = rec._ksw_confirmers()
            if not confirmers:
                raise UserError(_(
                    'Nobody else can confirm this change. Name a second person in Settings, Payroll, '
                    '"Salary bank accounts are confirmed by".'))
            rec.sudo().message_post(
                body=_('%(who)s asked to change the salary account of %(name)s. Please check it with the bank '
                       'letter and confirm.', who=self.env.user.name, name=rec.employee_id.sudo().name),
                partner_ids=confirmers.partner_id.ids, subtype_xmlid='mail.mt_comment')
        return records

    def write(self, vals):
        keys = {k for k in vals if not k.startswith(('message_', 'activity_'))}
        # The confirmer writes why he refuses, then presses Refuse.
        reason_only = keys == {'refuse_reason'} and all(
            r.state == 'waiting' and self.env.user in r._ksw_confirmers() for r in self)
        if not self.env.su and keys and not reason_only:
            if any(r.state != 'waiting' for r in self.sudo()):
                raise UserError(_('This change has already been decided.'))
            if any(r.requested_by_id != self.env.user for r in self.sudo()):
                raise UserError(_('Only the person who asked for the change can edit it.'))
            if set(vals) & {'state', 'requested_by_id', 'decided_by_id', 'decided_date', 'refuse_reason',
                            'old_acc_number', 'employee_id'}:
                raise UserError(_('A change is confirmed or refused only with its buttons.'))
        return super().write(vals)

    def unlink(self):
        if not self.env.su and any(r.state == 'done' for r in self.sudo()):
            raise UserError(_('A confirmed change stays on record.'))
        return super().unlink()

    @api.constrains('acc_number')
    def _check_acc_number(self):
        for rec in self:
            if not (rec.acc_number or '').strip():
                raise at_field(ValidationError(_('Enter the new account number.')), rec, 'acc_number')

    def _check_confirmer(self):
        for rec in self:
            if rec.state != 'waiting':
                raise UserError(_('This change has already been decided.'))
            if not self.env.su and self.env.user not in rec._ksw_confirmers():
                raise UserError(_(
                    'Only %(who)s can confirm this change, and never the person who asked for it.',
                    who=', '.join(rec._ksw_confirmers().mapped('name')) or _('the person named in Settings')))

    def action_confirm(self):
        self._check_confirmer()
        # The requester may still correct a waiting request. The form sends the
        # number its Confirm button was pressed on: a page opened before his
        # correction would otherwise confirm a number nobody checked.
        seen = self.env.context.get('ksw_seen_acc_number')
        if seen is not None and any(
                (rec.acc_number or '').strip() != (seen or '').strip() for rec in self.sudo()):
            raise UserError(_(
                'The account number was changed after you opened this request. '
                'Reload the page and check it against the bank letter again.'))
        Bank = self.env['res.partner.bank'].sudo().with_context(active_test=False)
        for rec in self.sudo():
            emp = rec.employee_id
            number = rec.acc_number.strip()
            sanitized = ''.join(c for c in number if c.isalnum()).upper()
            current = emp.bank_account_ids
            partner = current[:1].partner_id or emp.work_contact_id
            bank = Bank.search([('sanitized_acc_number', '=', sanitized), ('partner_id', '=', partner.id)], limit=1)
            vals = {'bank_id': rec.bank_id.id, 'acc_holder_name': rec.acc_holder_name or False, 'active': True}
            if not rec.bank_id:
                vals.pop('bank_id')
            if bank:
                bank.write(vals)
            else:
                bank = Bank.create(dict(vals, acc_number=number, partner_id=partner.id))
            emp.write({'bank_account_ids': [(6, 0, bank.ids)]})
            rec.write({'state': 'done', 'decided_by_id': self.env.uid, 'decided_date': fields.Datetime.now()})
            rec.message_post(
                body=Markup('<b>%s</b>') % _('Confirmed by %(who)s: salaries now go to %(acc)s.',
                                             who=self.env.user.name, acc=number),
                partner_ids=rec.requested_by_id.partner_id.ids, subtype_xmlid='mail.mt_comment')
        return True

    def action_refuse(self):
        self._check_confirmer()
        if any(not (rec.refuse_reason or '').strip() for rec in self):
            raise UserError(_('Write why the change is refused, then refuse it.'))
        for rec in self.sudo():
            rec.write({'state': 'refused', 'decided_by_id': self.env.uid, 'decided_date': fields.Datetime.now()})
            rec.message_post(
                body=_('Refused by %(who)s: %(why)s. Salaries keep going to the account used before.',
                       who=self.env.user.name, why=rec.refuse_reason),
                partner_ids=rec.requested_by_id.partner_id.ids, subtype_xmlid='mail.mt_comment')
        return True
