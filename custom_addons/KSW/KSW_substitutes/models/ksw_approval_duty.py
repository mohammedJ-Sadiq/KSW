"""What an approver does that nobody else may be able to do.

Each record is one kind of duty and how to find who holds it:

* ``group``: whoever holds an access right (the HR step of loans);
* ``gm`` / ``accountant``: named on a unit, a department or the company;
* ``manager``: employees report to them;
* ``named``: named in a setting of another app (a workshop's managers);
* ``scope``: their own login lists what they answer for (vehicle departments).

``_ksw_scan`` answers, for one person and one period, which duties nobody
else can do: another holder counts only with an active login, an employee
record, and no approved leave in the same days. The shared ``admin`` login is
never counted: it is not a person who covers for someone.
"""
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.addons.KSW_form_guide import at_field


class KswApprovalDuty(models.Model):
    _name = 'ksw.approval.duty'
    _description = 'Approval Duty'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    kind = fields.Selection([
        ('manager', 'Manager of employees'),
        ('gm', 'General Manager of a unit or department'),
        ('accountant', 'Accounting approver of a department'),
        ('group', 'Holds an access right'),
        ('named', 'Named in a setting'),
        ('scope', 'Listed on their login'),
    ], string='Who Holds It', required=True, default='group')
    group_id = fields.Many2one(
        'res.groups', string='Access Right', ondelete='cascade',
        help='The right that makes somebody an approver. On a duty named in a setting it narrows the list: the '
             'technicians of a workshop do not cover for its manager.')
    right_ids = fields.Many2many(
        'res.groups', 'ksw_approval_duty_right_rel', 'duty_id', 'group_id', string='Rights That Go With It',
        help='Given to the substitute too, only those the absent approver holds.')
    model_name = fields.Char(string='Model')
    field_name = fields.Char(string='Field')

    @api.constrains('kind', 'group_id', 'model_name', 'field_name')
    def _check_definition(self):
        for duty in self:
            if duty.kind == 'group' and not duty.group_id:
                raise at_field(ValidationError(_('%s: choose the access right.', duty.name)), duty, 'group_id')
            if duty.kind == 'named' and not duty._ksw_named_field():
                raise ValidationError(_('%s: the field must hold employees or users.', duty.name))
            if duty.kind == 'scope' and duty._ksw_scope_field() is None:
                raise ValidationError(_('%s: the field must be a list on the user.', duty.name))
            forbidden = (duty.group_id | duty.right_ids) & (
                self.env.ref('base.group_system') | self.env.ref('base.group_erp_manager'))
            if forbidden:
                raise ValidationError(_('Settings and Access Rights are never handed to a substitute.'))

    def _ksw_named_field(self):
        self.ensure_one()
        Model = self.env.get(self.model_name or '')
        field = Model._fields.get(self.field_name or '') if Model is not None else None
        if field is not None and field.type in ('many2one', 'many2many') \
                and field.comodel_name in ('hr.employee', 'res.users'):
            return field
        return None

    def _ksw_scope_field(self):
        self.ensure_one()
        field = self.env['res.users']._fields.get(self.field_name or '')
        return field if field is not None and field.type == 'many2many' else None

    # ------------------------------------------------------------------
    # Who can cover
    # ------------------------------------------------------------------
    @api.model
    def _ksw_employee_of(self, user):
        return user.sudo().employee_ids.filtered('active')[:1]

    @api.model
    def _ksw_available(self, users, date_from, date_to):
        """The users who can really take a step in these days."""
        system = self.env.ref('base.group_system').sudo().all_user_ids
        users = users.sudo().filtered(lambda u: u.active and not u.share) - system
        users = users.filtered(lambda u: self._ksw_employee_of(u))
        if not users:
            return users
        away = self.env['hr.leave'].sudo()._ksw_employees_away(users.employee_ids, date_from, date_to)
        return users.filtered(lambda u: self._ksw_employee_of(u) not in away)

    # ------------------------------------------------------------------
    # What one person holds alone
    # ------------------------------------------------------------------
    @api.model
    def _ksw_scan(self, employee, date_from, date_to):
        """[{duty, label, targets}] this employee is the only one for in the
        period. `targets` is what the substitute is given (ksw.substitution)."""
        employee = employee.sudo()
        user = employee.user_id
        if not user or not user.active or not date_from or not date_to:
            return []
        borrowed = self.env['ksw.substitution.grant'].sudo()._ksw_borrowed(user)
        rows = []
        for duty in self.sudo().search([]):
            for row in getattr(duty, '_ksw_scan_%s' % duty.kind)(employee, user, date_from, date_to, borrowed):
                targets = row['targets'] + duty._ksw_right_targets(user, borrowed, row.get('rights'))
                rows.append({'duty': duty, 'label': row['label'], 'targets': targets})
        return rows

    def _ksw_with_right(self, users):
        return users & self.group_id.all_user_ids if self.group_id else users

    def _ksw_right_targets(self, user, borrowed, extra=None):
        groups = self.right_ids | self.group_id | (extra or self.env['res.groups'])
        held = groups & user.all_group_ids
        return [{'kind': 'group', 'group': g.id} for g in held if ('group', g.id) not in borrowed]

    def _ksw_scan_group(self, employee, user, date_from, date_to, borrowed):
        group = self.group_id
        if group not in user.all_group_ids or ('group', group.id) in borrowed:
            return []
        if self._ksw_available(group.all_user_ids - user, date_from, date_to):
            return []
        return [{'label': self.name, 'targets': []}]   # the right itself comes from _ksw_right_targets

    def _ksw_capability(self, xmlids):
        groups = self.env['res.groups']
        for xmlid in xmlids:
            groups |= self.env.ref(xmlid, raise_if_not_found=False) or groups
        return groups

    def _ksw_scan_gm(self, employee, user, date_from, date_to, borrowed):
        targets, names = [], []
        for model, gm, acting in (('ksw.business.unit', 'gm_id', 'gm_acting_ids'),
                                  ('hr.department', 'x_gm_id', 'x_gm_acting_ids'),
                                  ('res.company', 'x_group_head_id', 'x_group_head_acting_ids')):
            records = self.env[model].sudo().search(['|', (gm, '=', employee.id), (acting, 'in', employee.ids)])
            for rec in records:
                if (model, acting, rec.id) in borrowed:
                    continue
                others = (rec[gm] | rec[acting]) - employee
                if self._ksw_available(others.user_id, date_from, date_to):
                    continue
                targets.append({'kind': 'add', 'model': model, 'field': acting, 'id': rec.id})
                names.append(_('General Managers\' own requests') if model == 'res.company' else rec.display_name)
        if not targets:
            return []
        rights = self._ksw_capability(self.env['hr.department']._ksw_gm_capability_groups())
        return [{'label': _('%(duty)s: %(names)s', duty=self.name, names=', '.join(names)),
                 'targets': targets, 'rights': rights}]

    def _ksw_scan_accountant(self, employee, user, date_from, date_to, borrowed):
        targets, names = [], []
        for model, field in (('res.company', 'x_default_accountant_ids'), ('hr.department', 'x_accountant_ids')):
            for rec in self.env[model].sudo().search([(field, 'in', employee.ids)]):
                if (model, field, rec.id) in borrowed:
                    continue
                if self._ksw_available((rec[field] - employee).user_id, date_from, date_to):
                    continue
                targets.append({'kind': 'add', 'model': model, 'field': field, 'id': rec.id})
                names.append(rec.display_name)
        if not targets:
            return []
        rights = self._ksw_capability(self.env['hr.department']._ksw_accountant_capability_groups())
        return [{'label': _('%(duty)s: %(names)s', duty=self.name, names=', '.join(names)),
                 'targets': targets, 'rights': rights}]

    def _ksw_scan_manager(self, employee, user, date_from, date_to, borrowed):
        """A manager is always the only one: his team answers to him by name."""
        Employee = self.env['hr.employee'].sudo()
        targets, people = [], Employee
        for field, value in (('parent_id', employee.id), ('leave_manager_id', user.id),
                             ('attendance_manager_id', user.id)):
            if field not in Employee._fields:
                continue
            team = Employee.search([(field, '=', value), ('id', '!=', employee.id)]).filtered(
                lambda e: ('hr.employee', field, e.id) not in borrowed)
            if team:
                people |= team
                targets.append({'kind': 'set', 'model': 'hr.employee', 'field': field, 'ids': team.ids})
        if not people:
            return []
        departments = self.env['hr.department'].sudo().search([('manager_id', '=', employee.id)]).filtered(
            lambda d: ('hr.department', 'manager_id', d.id) not in borrowed)
        if departments:
            targets.append({'kind': 'set', 'model': 'hr.department', 'field': 'manager_id', 'ids': departments.ids})
        return [{'label': _('%(duty)s: %(count)s employees', duty=self.name, count=len(people)), 'targets': targets}]

    def _ksw_scan_named(self, employee, user, date_from, date_to, borrowed):
        field = self._ksw_named_field()
        if field is None:
            return []
        if self.group_id and self.group_id not in user.all_group_ids:
            return []
        me = employee if field.comodel_name == 'hr.employee' else user
        targets, names, replaced = [], [], []
        for rec in self.env[self.model_name].sudo().search([(self.field_name, 'in', me.ids)]):
            if (self.model_name, self.field_name, rec.id) in borrowed:
                continue
            if field.type == 'many2one':
                replaced.append(rec.id)
            else:
                others = rec[self.field_name] - me
                others = others.user_id if field.comodel_name == 'hr.employee' else others
                if self._ksw_available(self._ksw_with_right(others), date_from, date_to):
                    continue
                targets.append({'kind': 'add', 'model': self.model_name, 'field': self.field_name, 'id': rec.id})
            names.append(rec.display_name)
        if replaced:
            targets.append({'kind': 'set', 'model': self.model_name, 'field': self.field_name, 'ids': replaced})
        if not targets:
            return []
        label = self.name if self.model_name == 'res.company' else _(
            '%(duty)s: %(names)s', duty=self.name, names=', '.join(names))
        return [{'label': label, 'targets': targets}]

    def _ksw_scan_scope(self, employee, user, date_from, date_to, borrowed):
        field = self._ksw_scope_field()
        if field is None:
            return []
        alone = self.env[field.comodel_name].sudo()
        for rec in user.sudo()[self.field_name]:
            if ('scope', self.field_name, rec.id) in borrowed:
                continue
            others = self.env['res.users'].sudo().search([(self.field_name, 'in', rec.ids), ('id', '!=', user.id)])
            if not self._ksw_available(self._ksw_with_right(others), date_from, date_to):
                alone |= rec
        if not alone:
            return []
        return [{'label': _('%(duty)s: %(names)s', duty=self.name, names=', '.join(alone.mapped('display_name'))),
                 'targets': [{'kind': 'scope', 'field': self.field_name, 'ids': alone.ids}]}]
