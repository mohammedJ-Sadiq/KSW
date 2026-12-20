# -*- coding: utf-8 -*-
from odoo import api, fields, models


class KswUnitStepsMixin(models.AbstractModel):
    """A request whose approval chain follows its business unit (Dec 2026).

    The model says which process it belongs to and which of its status values
    is which step (`_ksw_unit_chain`); the unit says which steps run. The
    status bar then hides a switched-off step (`x_skipped_steps`, read by the
    statusbar `skip_field` option), and `_ksw_unit_resolve` gives the status a
    request lands in when the one asked for is switched off."""
    _name = 'ksw.unit.steps.mixin'
    _description = 'Business Unit Approval Steps'

    x_skipped_steps = fields.Char(
        string='Steps Switched Off', compute='_compute_ksw_skipped_steps',
        help="Status values of the steps the employee's business unit switched off.")

    def _ksw_unit_chain(self):
        """(process code, [(status value, step code or False)] in chain order)
        for this record; (False, []) when no unit steps apply to it."""
        return False, []

    def _ksw_unit_employee(self):
        return self.employee_id

    def _ksw_unit_depends(self):
        return ['employee_id'] if 'employee_id' in self._fields else []

    def _ksw_step_runs(self, value):
        """Does the step behind this status value run for this record's unit?"""
        self.ensure_one()
        process, chain = self._ksw_unit_chain()
        step = dict(chain).get(value)
        if not (process and step):
            return True
        return self.sudo()._ksw_unit_employee()._ksw_step_enabled(process, step)

    def _ksw_unit_resolve(self, value):
        """The status the record goes to when `value` is asked for: `value`
        itself, or the first later one whose step runs."""
        self.ensure_one()
        order = [v for v, __ in self._ksw_unit_chain()[1]]
        if value not in order:
            return value
        for candidate in order[order.index(value):]:
            if self._ksw_step_runs(candidate):
                return candidate
        return order[-1]

    def _ksw_unit_redirect_write(self, vals, field):
        """Call from write(): when `vals` moves `field` to a status whose step
        is switched off for some of these records, write each group with the
        status it lands in instead and return True; None when nothing moves.
        One choke point, so every route into a step (buttons, create, wizards,
        type changes) skips it the same way."""
        asked = vals.get(field)
        if not asked or self.env.context.get('ksw_unit_redirected'):
            return None
        groups = {}
        for rec in self:
            target = rec._ksw_unit_resolve(asked)
            groups[target] = groups.get(target, self.browse()) | rec
        if list(groups) == [asked]:
            return None
        for target, recs in groups.items():
            # The whole write() again (every override's guard runs), once.
            recs.with_context(ksw_unit_redirected=True).write(dict(vals, **{field: target}))
        return True

    @api.depends(lambda self: self._ksw_unit_depends())
    def _compute_ksw_skipped_steps(self):
        for rec in self:
            chain = rec._ksw_unit_chain()[1]
            rec.x_skipped_steps = ','.join(v for v, step in chain if step and not rec._ksw_step_runs(v)) or False
