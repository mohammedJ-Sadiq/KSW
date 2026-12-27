# -*- coding: utf-8 -*-
"""Access policy (Settings revision, Dec 2026).

- A new login inherits no administrator role from the default access template.
  Odoo's demo data fills the template with Accountant, Employees / Sales / Time
  Off / Attendance Administrator, and a later module install can add them back,
  so the filter sits in `_default_groups`, not only in a one-off clean-up.
- Nobody changes their own access rights; only a Settings administrator grants
  Settings or Access Rights, or edits what a group implies (the default
  template included). The Access Rights role alone was equivalent to Settings.
- Every privileged grant waits on the other Settings administrators' Home list
  until one of them acknowledges it.
- Attendance badge, PIN, job title and salary account are not the employee's to set.
"""
import copy

from odoo import _, api, fields, models
from odoo.exceptions import UserError

PRIVILEGED_GROUPS = ('base.group_system', 'base.group_erp_manager')
# employee_bank_account_ids: My Profile saves self-writable fields as superuser,
# so an employee could move his own salary past every guard (Dec 2026).
_HR_ONLY_SELF_FIELDS = ('barcode', 'pin', 'job_title', 'employee_bank_account_ids')
_GROUP_DEFINITION_KEYS = ('implied_ids', 'implied_by_ids')

# The Access Rights tab, by business area instead of Odoo's module categories
# (21 sections, "KSW ..." prefixes, Payroll under "Other"). Privileges not
# listed keep their own category, after these.
_SECTIONS = [
    ('people', [
        'hr.res_groups_privilege_employees', 'hr_attendance.res_groups_privilege_attendances',
        'KSW_attendance_sheet.privilege_attendance_sheet', 'KSW_annual_leave.privilege_leave_management',
        'KSW_annual_leave.privilege_annual_leave_approval', 'om_hr_payroll.privilege_payroll',
        'KSW_deduction.privilege_deduction_management', 'KSW_deduction.privilege_loan_approval',
        'KSW_deduction.privilege_loan_modification', 'KSW_commissions.privilege_commission_management',
        'KSW_commissions.privilege_sales_override', 'KSW_employee_transfer.privilege_employee_transfer',
        'KSW_employee_transfer.privilege_employee_transfer_gm', 'KSW_documents.privilege_documents',
        'KSW_base_security.privilege_manager_delegation']),
    ('vehicles', [
        'KSW_fleet_allocation.privilege_fleet_allocation', 'KSW_vehicle_custody.privilege_vehicle_custody',
        'KSW_tamm.privilege_tamm', 'KSW_workshop.privilege_workshop_requests',
        'KSW_workshop.privilege_workshop_management', 'KSW_water_delivery.privilege_water_delivery',
        'KSW_water_delivery.privilege_water_billing', 'KSW_fleet.privilege_fleet_coupling',
        'KSW_fleet.privilege_tedder_data']),
    ('finance', [
        'account.res_groups_privilege_accounting', 'account.res_group_privilege_accounting_bank',
        'account_financial_risk.privilege_financial_risk', 'sales_team.res_groups_privilege_sales',
        'purchase.res_groups_privilege_purchase', 'purchase_request.res_groups_privilege_purchase_request',
        'stock.res_groups_privilege_inventory']),
    ('tools', [
        'product.res_groups_privilege_product', 'base.res_groups_privilege_contact',
        'base.res_groups_privilege_export', 'spreadsheet_dashboard.res_groups_privilege_dashboard',
        'KSW_helpdesk.privilege_helpdesk_management', 'KSW_wacom_signature.privilege_wacom_signature',
        'mail.res_groups_privilege_canned_response']),
]


def _privileged_ids(env):
    return {g.id for g in (env.ref(x, raise_if_not_found=False) for x in PRIVILEGED_GROUPS) if g}


class ResGroups(models.Model):
    _inherit = 'res.groups'

    @api.model
    def _ksw_template_forbidden(self, groups):
        """The groups in `groups` that grant administration: an administrator
        tier (xml id `*_manager`, Settings, Access Rights) or one implying it."""
        groups = groups.sudo()
        candidates = groups | groups.all_implied_ids
        xmlids = candidates._get_external_ids()
        admin = candidates.filtered(lambda g: any(
            x in PRIVILEGED_GROUPS or x.split('.')[-1].endswith('_manager')
            for x in xmlids.get(g.id, [])))
        return groups.filtered(lambda g: g in admin or g.all_implied_ids & admin)

    @api.model
    def _ksw_label_fallback(self):
        """Names their own modules ship without Arabic, and the placeholders."""
        _ = self.env._
        return {'No': _('No'), 'View': _('View'), 'Payroll': _('Payroll'),
                'Purchase Request': _('Purchase Request'), 'Financial Risk': _('Financial Risk'),
                'Purchase Request User': _('User'), 'Purchase Request Manager': _('Manager'),
                'User': _('User'), 'Manager': _('Manager'),
                'Officer: Manage all attendances': _('Officer: Manage all attendances')}

    @api.model
    def _get_view_group_hierarchy(self):
        """Regroup the Access Rights tab by business area (Settings revision,
        Dec 2026). The base result is ormcached: work on a copy."""
        data = copy.deepcopy(super()._get_view_group_hierarchy())
        _ = self.env._
        titles = {'people': _('People'), 'vehicles': _('Vehicles'),
                  'finance': _('Finance and Supply'), 'tools': _('Company Tools')}
        fallback = self._ksw_label_fallback()
        privileges = data['privileges']
        groups = data['groups']
        for item in list(privileges.values()) + list(groups.values()):
            if item.get('name') in fallback:
                item['name'] = fallback[item['name']]
        for priv in privileges.values():
            if priv.get('placeholder') in fallback:
                priv['placeholder'] = fallback[priv['placeholder']]
        xmlids = self.env['res.groups.privilege'].sudo().browse(
            [int(k) for k in privileges])._get_external_ids()
        by_xmlid = {x: int(pid) for pid, ids in xmlids.items() for x in ids}
        placed = set()
        sections = []
        for index, (key, refs) in enumerate(_SECTIONS, start=1):
            ids = [by_xmlid[x] for x in refs if x in by_xmlid
                   and (privileges.get(by_xmlid[x]) or privileges.get(str(by_xmlid[x])) or {}).get('group_ids')]
            if not ids:
                continue
            for pid in ids:
                priv = privileges.get(pid) or privileges.get(str(pid))
                priv['category_id'] = -index
            placed.update(ids)
            sections.append({'id': -index, 'name': titles[key], 'privilege_ids': ids})
        rest = []
        for category in data['categories']:
            remaining = [pid for pid in category['privilege_ids'] if pid not in placed]
            if remaining:
                rest.append(dict(category, privilege_ids=remaining))
        data['categories'] = sections + rest
        return data

    @api.model
    def _ksw_clean_default_template(self):
        template = self.env.ref('base.default_user_group', raise_if_not_found=False)
        if template:
            forbidden = self._ksw_template_forbidden(template.implied_ids)
            if forbidden:
                template.sudo().write({'implied_ids': [(3, g.id) for g in forbidden]})

    def _ksw_check_definition_change(self, vals_list):
        if self.env.su or self.env.context.get('install_mode') or self.env.context.get('module'):
            return
        if any(k in vals for vals in vals_list for k in _GROUP_DEFINITION_KEYS) \
                and not self.env.user.has_group('base.group_system'):
            raise UserError(_("Only a Settings administrator can change what an access group "
                              "includes, the default access rights included."))

    @api.model_create_multi
    def create(self, vals_list):
        self._ksw_check_definition_change(vals_list)
        return super().create(vals_list)

    def write(self, vals):
        self._ksw_check_definition_change([vals])
        return super().write(vals)


class ResUsers(models.Model):
    _inherit = 'res.users'

    x_closed_with_employee = fields.Boolean(
        string='Closed With Employee', readonly=True, copy=False,
        help='The login was closed because its employee was archived; restoring the employee '
             'reopens it.')

    @api.model
    def _default_groups(self):
        groups = super()._default_groups()
        return groups - self.env['res.groups']._ksw_template_forbidden(groups)

    @property
    def SELF_WRITEABLE_FIELDS(self):
        return [f for f in super().SELF_WRITEABLE_FIELDS if f not in _HR_ONLY_SELF_FIELDS]


class KswUserGroupLog(models.Model):
    _inherit = 'ksw.user.group.log'

    x_needs_review = fields.Boolean(
        string='Needs Review', readonly=True, index=True,
        help='A Settings or Access Rights grant: another Settings administrator acknowledges it.')
    x_reviewed_by_id = fields.Many2one('res.users', string='Acknowledged By', readonly=True)
    x_reviewed_date = fields.Datetime(string='Acknowledged On', readonly=True)
    x_is_pending_my_action = fields.Boolean(
        string='Waiting for Me', compute='_compute_is_pending_my_action',
        search='_search_is_pending_my_action')

    @api.model
    def _pending_domain(self):
        if not self.env.user.has_group('base.group_system'):
            return [('id', '=', 0)]
        return [('x_needs_review', '=', True), ('x_reviewed_by_id', '=', False),
                ('changed_by_id', '!=', self.env.uid), ('user_id', '!=', self.env.uid)]

    @api.depends_context('uid')
    @api.depends('x_needs_review', 'x_reviewed_by_id', 'changed_by_id', 'user_id')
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

    def action_acknowledge(self):
        if not self.env.su and not self.env.user.has_group('base.group_system'):
            raise UserError(_("Only a Settings administrator acknowledges access changes."))
        for rec in self:
            if not rec.x_needs_review or rec.x_reviewed_by_id:
                continue
            if not self.env.su and self.env.uid in (rec.changed_by_id.id, rec.user_id.id):
                raise UserError(_("Another Settings administrator acknowledges a change you made "
                                  "or a right you received."))
            rec.sudo().write({'x_reviewed_by_id': self.env.uid,
                              'x_reviewed_date': fields.Datetime.now()})
        return True

    @api.model
    def _vals(self, uid, gid, action, is_implied, source):
        vals = super()._vals(uid, gid, action, is_implied, source)
        if action == 'added' and not is_implied and source != 'module' and gid in _privileged_ids(self.env):
            vals['x_needs_review'] = True
        return vals

    @api.model
    def _ksw_enforce(self, before, after):
        """Refuse a change of the caller's own access, and a privileged grant by
        anyone but a Settings administrator. `before` / `after` are snapshots."""
        if self.env.su or self.env.context.get('install_mode') or self.env.context.get('module'):
            return
        privileged = _privileged_ids(self.env)
        is_system = self.env.user.has_group('base.group_system')
        for uid in set(before) | set(after):
            had = before.get(uid, (set(), set()))[1]
            has = after.get(uid, (set(), set()))[1]
            if had == has:
                continue
            if uid == self.env.uid:
                raise UserError(_("You cannot change your own access rights. Another administrator "
                                  "makes that change."))
            if (has - had) & privileged and not is_system:
                raise UserError(_("Only a Settings administrator can grant Settings or Access Rights."))

