# -*- coding: utf-8 -*-
"""Access Roles and conflicting rights (Settings revision, Dec 2026).

KSWCO had 35 different hand-built access profiles for 65 people: every login
was assembled from 39 questions. A role is a named bundle of rights (SAP
business role, Oracle job role, Dynamics security role); a user gets roles,
and the questions stay for the exceptions, which the form lists as "Beyond
the roles". Giving a role adds its rights; taking it away removes the rights
no other role of the user still gives. Editing a role reaches its holders.

A conflict rule names two rights one person should not hold together (the
payroll administrator who also validates bank accounts). Granting both is not
blocked, in a company with one administrator and people who wear two hats,
but it needs a reason, and the grant waits on another Settings
administrator's Home list (SAP GRC's mitigating control).

Roles and rules are seeded by the 19.0.1.14.0 end-migrate, after every
module is loaded: this module is the lowest of the KSW chain and cannot
reference the groups of the modules above it in its own data files.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError


# Seeded once by the 19.0.1.14.0 end-migrate (and by tests); afterwards the
# records are the administrator's. Built from the profiles KSWCO actually used
# (Dec 2026): the most common bundle per job. Commission tiers stay out: one
# person holds exactly one of them by design, so they remain exceptions.
_SEED_ROLES = [
    ('role_team_supervisor', 'Team Supervisor', 10,
     'Sees the employees, attendance and payslips of everyone below them.',
     ['KSW_base_security.group_hr_employee_supervisor', 'KSW_base_security.group_hr_attendance_supervisor',
      'KSW_payroll.group_hr_payroll_supervisor_cascade']),
    ('role_department_supervisor', 'Department Supervisor', 20,
     'Team Supervisor, plus the department\'s attendance sheets, deductions and time off.',
     ['KSW_base_security.group_hr_employee_supervisor', 'KSW_base_security.group_hr_attendance_supervisor',
      'KSW_payroll.group_hr_payroll_supervisor_cascade', 'KSW_attendance_sheet.group_attendance_sheet_supervisor',
      'KSW_deduction.group_deduction_supervisor', 'KSW_annual_leave.group_leave_supervisor_cascading']),
    ('role_general_manager', 'General Manager', 30,
     'The GM steps: time off, loans, employee transfers and vehicle allocation.',
     ['KSW_annual_leave.group_annual_leave_gm', 'KSW_deduction.group_loan_gm',
      'KSW_employee_transfer.group_transfer_gm', 'KSW_fleet_allocation.group_fleet_allocation_gm']),
    ('role_hr_officer', 'HR Officer', 40,
     'Keeps every employee file: employees, attendance, time off, documents, transfers, vehicle handover.',
     ['hr.group_hr_user', 'hr_attendance.group_hr_attendance_user', 'KSW_annual_leave.group_leave_officer',
      'KSW_documents.group_document_officer', 'KSW_employee_transfer.group_transfer_hr',
      'KSW_vehicle_custody.group_custody_hr']),
    ('role_hr_manager', 'HR Manager', 50,
     'Administers employees and attendance, reviews payslips, signs the HR steps of time off and loans.',
     ['hr.group_hr_manager', 'hr_attendance.group_hr_attendance_manager', 'KSW_payroll.group_hr_payroll_reviewer',
      'KSW_annual_leave.group_annual_leave_hr', 'KSW_deduction.group_loan_hr', 'KSW_annual_leave.group_leave_officer']),
    ('role_accounting_approver', 'Accounting Approver', 60,
     'The accounting steps: time off, loans, commission months and vehicle inspection values.',
     ['KSW_annual_leave.group_annual_leave_acc', 'KSW_deduction.group_loan_acc',
      'KSW_commissions.group_commission_accountant', 'KSW_vehicle_custody.group_custody_accounting']),
    ('role_payroll_administrator', 'Payroll Administrator', 70,
     'Runs payroll and closes the attendance sheets that feed it.',
     ['om_hr_payroll.group_hr_payroll_manager', 'KSW_attendance_sheet.group_attendance_sheet_manager']),
    ('role_driver', 'Driver', 80, 'Delivers water and signs delivery notes on the phone.',
     ['KSW_water_delivery.group_water_driver']),
    ('role_workshop_requester', 'Workshop Requester', 90, 'Raises workshop requests for their vehicles.',
     ['KSW_workshop.group_workshop_requester']),
]

_SEED_CONFLICTS = [
    ('conflict_payroll_bank', 'Runs payroll and validates bank accounts', 10,
     'om_hr_payroll.group_hr_payroll_manager', 'account.group_validate_bank_account',
     'Could pay a salary into an account they approved themselves.'),
    ('conflict_payroll_disbursement', 'Runs payroll and disburses loans', 20,
     'om_hr_payroll.group_hr_payroll_manager', 'KSW_deduction.group_loan_disbursement',
     'Could pay out a loan and decide whether payroll collects it.'),
    ('conflict_loan_entry_gm', 'Enters loans and gives the final approval', 30,
     'KSW_deduction.group_deduction_officer', 'KSW_deduction.group_loan_gm',
     'Could create a loan for anyone and approve it.'),
    ('conflict_installments_gm', 'Edits active installments and gives the final approval', 40,
     'KSW_deduction.group_installment_edit', 'KSW_deduction.group_loan_gm',
     'Could approve a loan and then change how it is repaid.'),
    ('conflict_loan_hr_gm', 'Loan HR step and GM step', 50,
     'KSW_deduction.group_loan_hr', 'KSW_deduction.group_loan_gm', 'Signs two steps of the same loan.'),
    ('conflict_loan_acc_gm', 'Loan accounting step and GM step', 60,
     'KSW_deduction.group_loan_acc', 'KSW_deduction.group_loan_gm', 'Signs two steps of the same loan.'),
    ('conflict_leave_hr_gm', 'Time off HR step and GM steps', 70,
     'KSW_annual_leave.group_annual_leave_hr', 'KSW_annual_leave.group_annual_leave_gm',
     'Signs HR and GM steps of the same vacation.'),
    ('conflict_leave_acc_gm', 'Time off accounting step and GM steps', 80,
     'KSW_annual_leave.group_annual_leave_acc', 'KSW_annual_leave.group_annual_leave_gm',
     'Signs accounting and GM steps of the same vacation.'),
]

# Arabic for the seeded records (not in any .po: they are created here).
_SEED_AR = {
    'role_team_supervisor': ('مشرف فريق', 'يطّلع على بيانات الموظفين والحضور وكشوف رواتب كل من يتبعونه.'),
    'role_department_supervisor': ('مشرف القسم', 'صلاحيات مشرف الفريق، إضافةً إلى كشوف حضور القسم وخصوماته وإجازاته.'),
    'role_general_manager': ('المدير العام', 'خطوات المدير العام: الإجازات والسلف ونقل الموظفين وتخصيص المركبات.'),
    'role_hr_officer': ('موظف الموارد البشرية', 'يتولى ملفات جميع الموظفين: البيانات والحضور والإجازات والمستندات والنقل وتسليم المركبات.'),
    'role_hr_manager': ('مدير الموارد البشرية', 'يدير الموظفين والحضور، ويراجع كشوف الرواتب، ويعتمد خطوات الموارد البشرية في الإجازات والسلف.'),
    'role_accounting_approver': ('معتمد المحاسبة', 'خطوات المحاسبة: الإجازات والسلف وأشهر العمولات وقيم فحص المركبات.'),
    'role_payroll_administrator': ('مسؤول الرواتب', 'يشغّل الرواتب ويغلق كشوف الحضور التي تغذيها.'),
    'role_driver': ('سائق', 'يوصل المياه ويوقّع سندات التسليم على الجوال.'),
    'role_workshop_requester': ('مقدّم طلبات الورشة', 'يرفع طلبات الورشة لمركباته.'),
    'conflict_payroll_bank': ('يشغّل الرواتب ويعتمد الحسابات البنكية', 'يستطيع تحويل راتب إلى حساب اعتمده بنفسه.'),
    'conflict_payroll_disbursement': ('يشغّل الرواتب ويصرف السلف', 'يستطيع صرف سلفة والتحكم في تحصيلها من الرواتب.'),
    'conflict_loan_entry_gm': ('يُدخل السلف ويعتمدها اعتماداً نهائياً', 'يستطيع إنشاء سلفة لأي موظف واعتمادها.'),
    'conflict_installments_gm': ('يعدّل الأقساط القائمة ويعتمد السلف اعتماداً نهائياً', 'يستطيع اعتماد سلفة ثم تغيير طريقة سدادها.'),
    'conflict_loan_hr_gm': ('خطوة الموارد البشرية وخطوة المدير العام في السلفة', 'يوقّع خطوتين في السلفة نفسها.'),
    'conflict_loan_acc_gm': ('خطوة المحاسبة وخطوة المدير العام في السلفة', 'يوقّع خطوتين في السلفة نفسها.'),
    'conflict_leave_hr_gm': ('خطوة الموارد البشرية وخطوات المدير العام في الإجازة', 'يوقّع خطوتي الموارد البشرية والمدير العام في الإجازة نفسها.'),
    'conflict_leave_acc_gm': ('خطوة المحاسبة وخطوات المدير العام في الإجازة', 'يوقّع خطوتي المحاسبة والمدير العام في الإجازة نفسها.'),
}


def _seed_record(env, model, xmlid, vals):
    rec = env.ref('KSW_base_security.' + xmlid, raise_if_not_found=False)
    if rec:
        return rec
    rec = env[model].create(vals)
    if xmlid in _SEED_AR:
        name_ar, text_ar = _SEED_AR[xmlid]
        rec.update_field_translations('name', {'ar_001': name_ar})
        rec.update_field_translations('description' if model == 'ksw.access.role' else 'risk', {'ar_001': text_ar})
    env['ir.model.data'].create({'module': 'KSW_base_security', 'name': xmlid, 'model': model,
                                 'res_id': rec.id, 'noupdate': True})
    return rec


def seed_access_roles(env):
    """Create the suggested roles and conflict rules (missing ones only), then
    give every non-administrator login the roles they already fully hold, so
    nobody's access changes. Groups of modules not installed are skipped."""
    env = env(su=True)
    roles = env['ksw.access.role']
    for xmlid, name, seq, desc, refs in _SEED_ROLES:
        groups = [env.ref(r, raise_if_not_found=False) for r in refs]
        if not all(groups):
            groups = [g for g in groups if g]
            if not groups:
                continue
        roles |= _seed_record(env, 'ksw.access.role', xmlid, {
            'name': name, 'sequence': seq, 'description': desc, 'group_ids': [(6, 0, [g.id for g in groups])]})
    for xmlid, name, seq, ref_a, ref_b, risk in _SEED_CONFLICTS:
        a, b = env.ref(ref_a, raise_if_not_found=False), env.ref(ref_b, raise_if_not_found=False)
        if a and b:
            _seed_record(env, 'ksw.access.conflict', xmlid, {
                'name': name, 'sequence': seq, 'group_a_id': a.id, 'group_b_id': b.id, 'risk': risk})
    roles = env['ksw.access.role'].search([])
    admins = env.ref('base.group_system').all_user_ids
    users = env['res.users'].search([('share', '=', False), ('x_role_ids', '=', False)]) - admins
    for user in users:
        held = set(user.all_group_ids.ids)
        fit = roles.filtered(lambda r: r.group_ids and r._ksw_all_group_ids() <= held)
        fit -= fit.filtered(lambda r: any(r._ksw_all_group_ids() < o._ksw_all_group_ids() for o in fit - r))
        if fit:
            user.with_context(ksw_roles_no_apply=True).write({'x_role_ids': [(6, 0, fit.ids)]})


class KswAccessRole(models.Model):
    _name = 'ksw.access.role'
    _description = 'Access Role'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    description = fields.Text(translate=True)
    group_ids = fields.Many2many(
        'res.groups', 'ksw_access_role_group_rel', 'role_id', 'group_id', string='Access Rights',
        domain=[('privilege_id', '!=', False)],
        help='The rights this role gives. A higher tier includes the lower ones.')
    job_ids = fields.Many2many(
        'hr.job', 'ksw_access_role_job_rel', 'role_id', 'job_id', string='Proposed for Jobs',
        help='A login created from an employee in one of these jobs starts with this role.')
    user_ids = fields.Many2many(
        'res.users', 'ksw_access_role_user_rel', 'role_id', 'user_id', string='Users',
        domain=[('share', '=', False)], readonly=True)
    user_count = fields.Integer(compute='_compute_user_count', string='Users')

    @api.depends('user_ids')
    def _compute_user_count(self):
        for role in self:
            role.user_count = len(role.user_ids)

    def _ksw_all_group_ids(self):
        """Every right the roles give, implied tiers included."""
        groups = self.group_ids
        return set((groups | groups.all_implied_ids).ids)

    def write(self, vals):
        if 'group_ids' not in vals:
            return super().write(vals)
        old = {role: role.group_ids for role in self}
        res = super().write(vals)
        for role in self:
            added, removed = role.group_ids - old[role], old[role] - role.group_ids
            for user in role.user_ids:
                kept = (user.x_role_ids - role).group_ids
                cmds = [(4, g.id) for g in added] + [(3, g.id) for g in removed - kept]
                if cmds:
                    user.write({'group_ids': cmds})
        return res

    def action_open_users(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': self.name, 'res_model': 'res.users',
            'view_mode': 'list,form', 'domain': [('x_role_ids', 'in', self.ids)],
        }


class KswAccessConflict(models.Model):
    _name = 'ksw.access.conflict'
    _description = 'Conflicting Access Rights'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    group_a_id = fields.Many2one('res.groups', string='Right', required=True, ondelete='cascade')
    group_b_id = fields.Many2one('res.groups', string='Together With', required=True, ondelete='cascade')
    risk = fields.Text(translate=True, help='What one person holding both could do.')
    holder_count = fields.Integer(compute='_compute_holders', string='Holders')
    holder_ids = fields.Many2many('res.users', compute='_compute_holders', string='Held By')

    @api.depends('group_a_id', 'group_b_id')
    def _compute_holders(self):
        for rule in self:
            holders = (rule.group_a_id.sudo().all_user_ids & rule.group_b_id.sudo().all_user_ids).filtered(
                lambda u: u.active and not u.share)
            rule.holder_ids = holders
            rule.holder_count = len(holders)

    @api.model
    def _ksw_new_conflicts(self, had, has):
        """Rules a user breaks in `has` (effective group ids) that `had` did not."""
        found = self.browse()
        for rule in self.search([]):
            pair = {rule.group_a_id.id, rule.group_b_id.id}
            if pair <= has and not pair <= had:
                found |= rule
        return found


class ResUsers(models.Model):
    _inherit = 'res.users'

    x_role_ids = fields.Many2many(
        'ksw.access.role', 'ksw_access_role_user_rel', 'user_id', 'role_id', string='Roles',
        help='Named bundles of rights. The questions below are for what the roles do not cover.')
    x_access_reason = fields.Char(
        string='Reason for This Change', compute='_compute_access_reason', readonly=False, store=False,
        help='Needed when the change gives this user two rights that conflict. It is kept in the '
             'Access Right History.')
    x_conflict_ids = fields.Many2many(
        'ksw.access.conflict', compute='_compute_conflicts', search='_search_conflicts',
        string='Conflicting Rights')
    x_access_exceptions = fields.Char(
        string='Beyond the Roles', compute='_compute_access_exceptions',
        help='Rights this user holds that none of their roles gives.')

    def _compute_access_reason(self):
        for user in self:
            user.x_access_reason = False

    @api.depends('all_group_ids')
    def _compute_conflicts(self):
        rules = self.env['ksw.access.conflict'].sudo().search([])
        for user in self:
            held = set(user.sudo().all_group_ids.ids)
            user.x_conflict_ids = rules.filtered(
                lambda r: r.group_a_id.id in held and r.group_b_id.id in held)

    def _search_conflicts(self, operator, value):
        """`!= False` / `= False` (has a conflict or not) or specific rule ids.
        Odoo 19 hands `=`/`!=` over as `in`/`not in` with a set (gotcha 24)."""
        Conflict = self.env['ksw.access.conflict'].sudo()
        if operator in ('in', 'not in'):
            ids = [v for v in value if v]
            positive = (operator == 'in') if ids else (operator == 'not in')
        elif operator in ('=', '!='):
            ids = [value] if value else []
            positive = (operator == '=') if ids else (operator == '!=')
        else:
            return NotImplemented
        rules = Conflict.browse(ids) if ids else Conflict.search([])
        holders = self.env['res.users']
        for rule in rules:
            holders |= rule.holder_ids
        return [('id', 'in' if positive else 'not in', holders.ids)]

    @api.depends('all_group_ids', 'x_role_ids')
    def _compute_access_exceptions(self):
        for user in self:
            covered = user.x_role_ids._ksw_all_group_ids()
            label = self.env['res.groups']._ksw_label_fallback()
            extra = []
            for group in user.sudo().group_ids:
                if group.privilege_id and group.id not in covered:
                    priv = group.privilege_id.name
                    extra.append('%s: %s' % (label.get(priv, priv), label.get(group.name, group.name)))
            user.x_access_exceptions = ', '.join(sorted(extra)) or False

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        emp_id = self.env.context.get('default_create_employee_id')
        if 'x_role_ids' in fields_list and emp_id and not res.get('x_role_ids'):
            job = self.env['hr.employee'].sudo().browse(emp_id).job_id
            roles = self.env['ksw.access.role'].search([('job_ids', 'in', job.ids)]) if job else False
            if roles:
                res['x_role_ids'] = [(6, 0, roles.ids)]
        return res

    @api.model
    def _ksw_role_group_commands(self, old_roles, new_roles):
        added = new_roles - old_roles
        removed = old_roles - new_roles
        keep = new_roles._ksw_all_group_ids()
        cmds = [(4, g.id) for g in added.group_ids]
        cmds += [(3, g.id) for g in removed.group_ids if g.id not in keep]
        return cmds

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            reason = vals.pop('x_access_reason', None)
            if reason:
                self = self.with_context(ksw_access_reason=reason)
            if vals.get('x_role_ids'):
                roles = self.new({'x_role_ids': vals['x_role_ids']}).x_role_ids._origin
                vals.setdefault('group_ids', [])
                vals['group_ids'] = list(vals['group_ids']) + [(4, g.id) for g in roles.group_ids]
        return super().create(vals_list)

    def write(self, vals):
        reason = vals.pop('x_access_reason', None)
        if reason:
            self = self.with_context(ksw_access_reason=reason)
        if 'x_role_ids' not in vals or self.env.context.get('ksw_roles_no_apply'):
            return super().write(vals) if vals else True
        old = {user: user.x_role_ids for user in self}
        res = super().write(vals)
        for user in self:
            cmds = self._ksw_role_group_commands(old[user], user.x_role_ids)
            if cmds:
                user.write({'group_ids': cmds})
        return res


class KswUserGroupLog(models.Model):
    _inherit = 'ksw.user.group.log'

    x_review_reason = fields.Char(string='Why Flagged', readonly=True)

    @api.model
    def _record(self, before, after, source):
        """Enforce the policy, then flag the rows of a conflicting grant."""
        self._ksw_enforce(before, after)
        flags = {}
        if source != 'module' and not self.env.context.get('install_mode') and not self.env.context.get('module'):
            Conflict = self.env['ksw.access.conflict'].sudo()
            for uid in set(before) | set(after):
                had = before.get(uid, (set(), set()))[1]
                has = after.get(uid, (set(), set()))[1]
                rules = Conflict._ksw_new_conflicts(had, has)
                if not rules:
                    continue
                reason = self.env.context.get('ksw_access_reason')
                if not reason and not self.env.su:
                    user = self.env['res.users'].sudo().browse(uid)
                    raise UserError(_(
                        "%(user)s would hold rights that conflict: %(rules)s. If this is intended, "
                        "write the reason in \"Reason for This Change\" on the user's form and save "
                        "again; another Settings administrator then acknowledges it.",
                        user=user.name, rules='; '.join(rules.mapped('name'))))
                text = '%s: %s' % (', '.join(rules.mapped('name')), reason or _('granted automatically'))
                for rule in rules:
                    for gid in (rule.group_a_id.id, rule.group_b_id.id):
                        if gid not in had:
                            flags[(uid, gid)] = text
        return super(KswUserGroupLog, self.with_context(ksw_conflict_flags=flags))._record(
            before, after, source)

    @api.model
    def _vals(self, uid, gid, action, is_implied, source):
        vals = super()._vals(uid, gid, action, is_implied, source)
        text = (self.env.context.get('ksw_conflict_flags') or {}).get((uid, gid))
        if text and action == 'added':
            vals.update(x_needs_review=True, x_review_reason=text)
        elif vals.get('x_needs_review'):
            vals['x_review_reason'] = _('Settings or Access Rights granted')
        return vals


class ResUsersList(models.Model):
    """What an administrator asks of the users list (Settings revision, Dec 2026):
    who has never signed in, who left but keeps a login, where they work."""
    _inherit = 'res.users'

    x_department_id = fields.Many2one('hr.department', string='Department',
                                      compute='_compute_people_status')
    x_signin_status = fields.Selection(
        [('never', 'Never signed in'), ('dormant', 'Not in 90 days'), ('recent', 'Signed in')],
        string='Sign-in', compute='_compute_people_status', search='_search_signin_status')
    x_employee_status = fields.Selection(
        [('none', 'No employee'), ('archived', 'Employee archived'), ('active', 'Employee')],
        string='Employee Status', compute='_compute_people_status', search='_search_employee_status')

    def _signin_buckets(self):
        self.env.cr.execute("""
            SELECT u.id,
                   CASE WHEN l.last IS NULL THEN 'never'
                        WHEN l.last < now() - interval '90 days' THEN 'dormant'
                        ELSE 'recent' END
              FROM res_users u
              LEFT JOIN (SELECT create_uid, max(create_date) AS last FROM res_users_log GROUP BY create_uid) l
                ON l.create_uid = u.id""")
        return dict(self.env.cr.fetchall())

    def _employee_buckets(self):
        self.env.cr.execute("""
            SELECT u.id,
                   CASE WHEN bool_or(e.active) THEN 'active'
                        WHEN count(e.id) > 0 THEN 'archived'
                        ELSE 'none' END
              FROM res_users u LEFT JOIN hr_employee e ON e.user_id = u.id
             GROUP BY u.id""")
        return dict(self.env.cr.fetchall())

    def _compute_people_status(self):
        signin, employee = self._signin_buckets(), self._employee_buckets()
        for user in self:
            emp = user.sudo().employee_ids[:1]
            user.x_department_id = emp.department_id
            user.x_signin_status = signin.get(user.id, 'never')
            user.x_employee_status = employee.get(user.id, 'none')

    def _search_bucket(self, buckets, operator, value):
        if operator in ('in', 'not in'):
            wanted = set(value)
        elif operator in ('=', '!='):
            wanted = {value}
            operator = 'in' if operator == '=' else 'not in'
        else:
            return NotImplemented
        ids = [uid for uid, bucket in buckets.items() if bucket in wanted]
        return [('id', operator, ids)]

    def _search_signin_status(self, operator, value):
        return self._search_bucket(self._signin_buckets(), operator, value)

    def _search_employee_status(self, operator, value):
        return self._search_bucket(self._employee_buckets(), operator, value)

    x_is_administrator = fields.Boolean(compute='_compute_is_administrator',
                                        search='_search_is_administrator', string='Settings Administrator')

    def _compute_is_administrator(self):
        admins = self.env.ref('base.group_system').sudo().all_user_ids
        for user in self:
            user.x_is_administrator = user in admins

    def _search_is_administrator(self, operator, value):
        if operator in ('in', 'not in'):
            positive = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            positive = (operator == '=') == bool(value)
        else:
            return NotImplemented
        ids = self.env.ref('base.group_system').sudo().all_user_ids.ids
        return [('id', 'in' if positive else 'not in', ids)]
