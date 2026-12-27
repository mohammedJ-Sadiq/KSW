# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class KswBusinessUnit(models.Model):
    """A company within the group, inside the one commercial registration
    (Dec 2026): KSW, Compound, Equipment Rental. Not a res.company: they share
    the books, the payroll, HR and accounting. What differs is who decides
    (the unit's GM, and whoever signs for him) and which approval steps each
    process runs. All of it is set here, on one screen, by HR.

    Departments belong to a unit through their top department; everything
    below inherits it, and a department in no unit belongs to the default one.
    A department may still name its own GM, which wins over the unit's."""
    _name = 'ksw.business.unit'
    _description = 'Business Unit'
    _inherit = ['mail.thread']
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True, tracking=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    is_default = fields.Boolean(
        string='Default Unit', tracking=True,
        help="Departments not assigned to another unit, and employees with no department, belong here.")
    department_ids = fields.One2many(
        'hr.department', 'x_business_unit_id', string='Departments',
        help="The top departments of this unit. Their sub-departments belong to it too.")
    gm_id = fields.Many2one(
        'hr.employee', string='General Manager', tracking=True,
        help="Decides the GM steps of the unit's requests (time off, loans, vehicles, employees). "
             "A department that names its own GM keeps him.")
    gm_acting_ids = fields.Many2many(
        'hr.employee', relation='ksw_business_unit_gm_acting_rel', column1='unit_id', column2='employee_id',
        string='Signs for the GM', tracking=True,
        help="Sign the GM steps on the GM's behalf (recorded as signing for him); the GM can still sign.")
    step_ids = fields.One2many('ksw.business.unit.step', 'unit_id', string='Approval Steps')
    skipped_step_count = fields.Integer(compute='_compute_skipped_step_count', string='Steps Switched Off')
    employee_count = fields.Integer(compute='_compute_employee_count', string='Employees')

    @api.depends('department_ids')
    def _compute_employee_count(self):
        Employee = self.env['hr.employee'].sudo()
        for unit in self:
            depts = self.env['hr.department'].sudo().search([('x_effective_business_unit_id', '=', unit.id)])
            unit.employee_count = Employee.search_count([('department_id', 'in', depts.ids)]) if depts else 0

    @api.depends('step_ids.is_active')
    def _compute_skipped_step_count(self):
        for unit in self:
            unit.skipped_step_count = len(unit.step_ids.filtered(lambda s: not s.is_active))

    @api.constrains('is_default', 'company_id', 'active')
    def _check_one_default(self):
        for unit in self.filtered(lambda u: u.is_default and u.active):
            if self.search_count([('is_default', '=', True), ('company_id', '=', unit.company_id.id),
                                  ('id', '!=', unit.id)]):
                raise ValidationError(_('Only one business unit can be the default one.'))

    @api.constrains('gm_id', 'gm_acting_ids')
    def _check_signers_have_users(self):
        for unit in self:
            orphans = (unit.gm_id | unit.gm_acting_ids).sudo().filtered(lambda e: not e.user_id)
            if orphans:
                raise ValidationError(_(
                    "%(names)s has no user account, so they cannot sign the GM steps of %(unit)s. "
                    "Link a user to the employee record first.",
                    names=', '.join(orphans.mapped('name')), unit=unit.name))

    # ------------------------------------------------------------------
    # Processes and their steps: each app declares its own
    # ------------------------------------------------------------------
    @api.model
    def _ksw_unit_processes(self):
        """{process code: (label, [(step code, step label, may be switched off)], category)}.
        Empty here: every app adds its process by overriding this, so a new
        app brings its steps without touching this module. The category
        groups the processes on the Approval Steps screen (Time Off, Loans…)."""
        return {}

    def _ksw_sync_steps(self):
        """Add the step lines a unit is missing (switched on), drop the ones
        whose process or step no longer exists, keep the rest as HR set them.
        The labels are written in every active language."""
        langs = [code for code, __ in self.env['res.lang'].get_installed() if code != 'en_US']
        processes = self.with_context(lang='en_US')._ksw_unit_processes()
        translated = {lang: self.with_context(lang=lang)._ksw_unit_processes() for lang in langs}
        Step = self.env['ksw.business.unit.step'].sudo().with_context(lang='en_US')
        for unit in self:
            have = {(s.process, s.step): s for s in unit.step_ids}
            wanted = set()
            for p_seq, (process, spec) in enumerate(processes.items()):
                p_label, steps = spec[0], spec[1]
                for s_seq, (code, label, can_skip) in enumerate(steps):
                    wanted.add((process, code))
                    line = have.get((process, code))
                    vals = {'process_label': p_label, 'name': label, 'can_skip': can_skip,
                            'category': spec[2] if len(spec) > 2 else p_label,
                            'sequence': p_seq * 100 + s_seq}
                    if line:
                        line = line.with_context(lang='en_US')
                        if not can_skip and not line.is_active:
                            vals['is_active'] = True
                        line.write(vals)
                    else:
                        line = Step.create(dict(vals, unit_id=unit.id, process=process, step=code, is_active=True))
                    for lang, other in translated.items():
                        o_spec = other.get(process)
                        o_step = o_spec and dict((c, l) for c, l, __ in o_spec[1]).get(code)
                        if o_step:
                            line.with_context(lang=lang).write({
                                'process_label': o_spec[0], 'name': o_step,
                                'category': o_spec[2] if len(o_spec) > 2 else o_spec[0]})
            (unit.step_ids.filtered(lambda s: (s.process, s.step) not in wanted)).unlink()

    def _ksw_step_enabled(self, process, step):
        """Is this step switched on for this unit? (True when it was never
        configured, so a new step runs until HR switches it off.)"""
        if not self:
            return True
        self.ensure_one()
        line = self.sudo().step_ids.filtered(lambda s: s.process == process and s.step == step)
        return line.is_active if line else True

    def action_sync_steps(self):
        self._ksw_sync_steps()
        return True

    def action_open_steps(self):
        """The unit's steps, grouped by category then process: a group opens
        on click, and a step's switch saves at once."""
        self.ensure_one()
        self._ksw_sync_steps()
        action = self.env['ir.actions.act_window']._for_xml_id('KSW_base_security.ksw_business_unit_step_action')
        action.update({
            'name': self.env._('Approval Steps: %s', self.name),
            'domain': [('unit_id', '=', self.id)],
            'context': {'group_by': ['category', 'process_label'], 'ksw_hide_unit': True},
        })
        return action

    @api.model_create_multi
    def create(self, vals_list):
        units = super().create(vals_list)
        units._ksw_sync_steps()
        units._ksw_grant_signers()
        if units.filtered('is_default'):
            units._ksw_recompute_departments()
        return units

    def write(self, vals):
        res = super().write(vals)
        if 'gm_id' in vals or 'gm_acting_ids' in vals:
            self._ksw_grant_signers()
            # Record rules cache res.users._ksw_signs_for_ids().
            self.env.registry.clear_cache()
        if 'is_default' in vals or 'active' in vals or (
                self.filtered('is_default') and ('gm_id' in vals or 'gm_acting_ids' in vals)):
            self._ksw_recompute_departments()
        return res

    def _ksw_recompute_departments(self):
        """The default unit is not a field the departments depend on: when it
        (or its GM) changes, every department of the company is recomputed."""
        Dept = self.env['hr.department'].sudo().with_context(active_test=False)
        depts = Dept.search([('company_id', 'in', self.company_id.ids)])
        self.env.add_to_compute(Dept._fields['x_effective_business_unit_id'], depts)
        self.env.add_to_compute(Dept._fields['x_effective_gm_id'], depts)
        self.env.add_to_compute(Dept._fields['x_effective_gm_signer_ids'], depts)
        depts.flush_recordset()

    def _ksw_grant_signers(self):
        """The unit's GM and his signers need every chain's GM capability groups."""
        self.env['hr.department']._ksw_grant_gm_capability(self.mapped('gm_id') | self.mapped('gm_acting_ids'))

    @api.model
    def _ksw_default_unit(self, company=None):
        company = company or self.env.company
        return self.sudo().search([('is_default', '=', True), ('company_id', '=', company.id)], limit=1)


class KswBusinessUnitStep(models.Model):
    """One approval step of one process, on or off for one unit."""
    _name = 'ksw.business.unit.step'
    _description = 'Business Unit Approval Step'
    _order = 'unit_id, sequence, id'

    unit_id = fields.Many2one('ksw.business.unit', string='Unit', required=True, ondelete='cascade', index=True)
    category = fields.Char(readonly=True, translate=True)
    process = fields.Char(required=True, readonly=True)
    process_label = fields.Char(string='Process', readonly=True, translate=True)
    step = fields.Char(required=True, readonly=True)
    name = fields.Char(string='Step', readonly=True, translate=True)
    sequence = fields.Integer(readonly=True)
    is_active = fields.Boolean(string='Runs', default=True)
    can_skip = fields.Boolean(string='May Be Switched Off', readonly=True)

    @api.constrains('is_active', 'can_skip')
    def _check_required_step(self):
        for line in self:
            if not line.is_active and not line.can_skip:
                raise ValidationError(_(
                    '%(step)s cannot be switched off: the process depends on it.', step=line.name))

    @api.constrains('is_active')
    def _check_one_step_runs(self):
        """Somebody must decide: a process keeps at least one step on."""
        for line in self.filtered(lambda s: not s.is_active):
            siblings = line.unit_id.step_ids.filtered(lambda s: s.process == line.process)
            if not siblings.filtered('is_active'):
                raise ValidationError(_(
                    '%(process)s needs at least one step: switch another one on first.',
                    process=line.process_label))

    def write(self, vals):
        res = super().write(vals)
        if 'is_active' in vals:
            for line in self:
                line.unit_id.message_post(body=_(
                    '%(process)s: %(step)s switched %(state)s.', process=line.process_label, step=line.name,
                    state=_('on') if line.is_active else _('off')))
        return res
