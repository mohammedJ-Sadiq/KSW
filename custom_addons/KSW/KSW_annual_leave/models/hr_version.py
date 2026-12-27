from dateutil.relativedelta import relativedelta

from odoo import api, fields, models


class HrVersion(models.Model):
    _inherit = 'hr.version'

    _ACCRUAL_FIELDS = {'contract_date_start', 'wage', 'date_version', 'active'}

    def write(self, vals):
        if vals.get('contract_date_start') and 'date_version' not in vals \
                and not self.env.context.get('sync_contract_dates'):
            if self._ksw_starts_new_contract(vals['contract_date_start']):
                vals = self._ksw_split_contract(vals)
                return self.write(vals) if vals else True
            # Auto-sync date_version when contract_date_start changes
            # (Odoo 19 only does this for single-version employees). Only
            # the first version of a contract follows its start date: a later
            # one keeps the day its own terms begin.
            if not any(v._ksw_same_contract_before(v.date_version) for v in self):
                vals = {**vals, 'date_version': vals['contract_date_start']}

        res = super().write(vals)
        if self._ACCRUAL_FIELDS & set(vals):
            emp_ids = self.mapped('employee_id').ids
            self.env['ksw.annual.leave']._refresh_accrual_for_employees(emp_ids)
        return res

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        emp_ids = records.mapped('employee_id').ids
        self.env['ksw.annual.leave']._refresh_accrual_for_employees(emp_ids)
        return records

    # ------------------------------------------------------------------
    # A new contract starting on an existing version
    # ------------------------------------------------------------------

    def _ksw_contract_versions(self):
        """Every version of this version's contract. Odoo has no contract
        record: versions sharing a start date are one contract."""
        self.ensure_one()
        version = self.sudo()
        if not version.contract_date_start or not version.employee_id:
            return version.browse()
        return version.employee_id.version_ids.filtered(
            lambda v: v.contract_date_start == version.contract_date_start)

    def _ksw_same_contract_before(self, day):
        return self._ksw_contract_versions().filtered(
            lambda v: v.date_version < day)

    def _ksw_starts_new_contract(self, start):
        """True when ``start`` is the day this version begins, and older
        versions belong to the same contract.

        Core copies contract dates to every version of the contract, so this
        moved the old contract too: its versions then sat before their own
        contract, and the joining date was lost (KSWCO: joined 2014, read
        1 Dec 2026). "New Contract" on a day that already has a version took
        the same path. The only sensible reading is a new contract from here.
        """
        if len(self) != 1:
            return False
        version = self.sudo()
        start = fields.Date.to_date(start)
        return bool(
            version.contract_date_start
            and version.contract_date_start < start == version.date_version
            and version._ksw_same_contract_before(start))

    def _ksw_split_contract(self, vals):
        """End the old contract the day before, start the new one on this
        version and the ones after it. Returns the values left to write."""
        vals = dict(vals)
        start = fields.Date.to_date(vals.pop('contract_date_start'))
        old_end = self.sudo().contract_date_end
        contract = self._ksw_contract_versions().sudo(self.env.su)
        following = contract.filtered(lambda v: v.date_version >= start)
        if 'contract_date_end' in vals:
            new_end = vals.pop('contract_date_end')
        else:
            new_end = old_end if old_end and old_end >= start else False
        if not old_end or old_end >= start:
            # The whole contract first: two halves with different ends would
            # overlap until the second write (hr.version._check_dates).
            contract.with_context(sync_contract_dates=True).write({
                'contract_date_end': start - relativedelta(days=1)})
        following.with_context(sync_contract_dates=True).write({
            'contract_date_start': start, 'contract_date_end': new_end})
        return vals
