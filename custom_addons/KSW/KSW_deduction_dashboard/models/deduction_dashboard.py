"""Data for the Deductions overview page.

The questions a payroll accountant, HR and the GM ask of loans and deductions,
answered the way SAP's company-loan reports and Oracle Fusion's payroll
infolets do: what is owed and by whom, what the next payroll collects, what
the last one actually collected, what is overdue, where loan requests wait and
for how long, and who is near the Labour Law (Art. 92) limits. Every figure
carries the domain of the records behind it.

Read as the calling user, so the record rules decide the scope: a supervisor
sees his team, accounting and HR see everyone they already read.
"""
from collections import defaultdict

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.tools.misc import format_date

# Roles that read the overview (the Overview menu's audience).
_AUDIENCE = (
    'KSW_deduction.group_deduction_officer', 'KSW_deduction.group_deduction_supervisor',
    'KSW_deduction.group_acc_data_entry', 'KSW_deduction.group_loan_hr',
    'KSW_deduction.group_loan_acc', 'KSW_deduction.group_loan_gm',
    'KSW_deduction.group_loan_disbursement', 'KSW_deduction.group_installment_edit',
)
# Roles that may see salary percentages (the Payroll Impact card's audience).
_SALARY_READERS = (
    'hr.group_hr_user', 'KSW_deduction.group_loan_hr', 'KSW_deduction.group_loan_acc',
    'KSW_deduction.group_loan_gm', 'KSW_deduction.group_loan_disbursement',
    'KSW_deduction.group_acc_data_entry', 'KSW_deduction.group_deduction_officer',
    'KSW_deduction.group_installment_edit',
)
_CHAIN = ('pending_dm', 'pending_hr', 'pending_acc', 'pending_gm', 'pending_disbursement')


class KswDeductionDashboard(models.AbstractModel):
    _name = 'ksw.deduction.dashboard'
    _description = 'Deductions Overview'

    @api.model
    def get_deduction_data(self):
        user = self.env.user
        if not self.env.su and not any(user.has_group(g) for g in _AUDIENCE):
            raise AccessError(self.env._('The deductions overview is for the deduction and loan roles.'))
        Line = self.env['ksw.deduction.line']
        Ded = self.env['ksw.deduction']
        today = fields.Date.context_today(self)
        month = today.replace(day=1)
        last_month = month - relativedelta(months=1)
        currency = self.env.company.currency_id

        def total(domain):
            return Line._read_group(domain, [], ['amount:sum'])[0][0] or 0.0

        def people(domain):
            return len(Line._read_group(domain, ['employee_id']))

        running = [('deduction_id.state', '=', 'active')]
        pending = running + [('state', '=', 'pending')]
        outstanding_dom = pending
        due_dom = pending + [('period_date', '<=', month)]
        overdue_dom = pending + [('period_date', '<', month)]
        last_paid_dom = [('state', '=', 'paid'), ('period_date', '=', last_month)]
        last_due_dom = [('state', 'in', ('paid', 'pending')), ('period_date', '=', last_month),
                        ('deduction_id.state', 'in', ('active', 'completed'))]
        last_paid = total(last_paid_dom)
        last_due = total(last_due_dom)

        # Loan requests in the approval chain: how many at each step, how old.
        stages = dict(Ded._fields['x_stage']._description_selection(self.env))
        now = fields.Datetime.now()
        chain = []
        for stage in _CHAIN:
            dom = [('x_stage', '=', stage)]
            recs = Ded.search(dom, order='x_step_since asc')
            oldest = (now - recs[0].x_step_since).days if recs and recs[0].x_step_since else 0
            chain.append({'key': stage, 'label': stages[stage], 'count': len(recs),
                          'oldest': oldest, 'waiting_on': recs[:1].x_waiting_on or '',
                          'domain': dom})
        in_chain = Ded.search([('x_stage', 'in', _CHAIN)])
        consent_missing = in_chain.filtered(
            lambda d: d.x_art92_status == 'consent' and not d.x_consent_attachment_ids)

        # Outstanding by type, and the employees who owe most.
        by_type = []
        for type_, amount in Line._read_group(outstanding_dom, ['type_id'], ['amount:sum'], order='amount:sum desc'):
            by_type.append({'name': type_.display_name, 'amount': amount,
                            'domain': outstanding_dom + [('type_id', '=', type_.id)]})
        top = []
        for emp, amount in Line._read_group(outstanding_dom, ['employee_id'], ['amount:sum'],
                                            order='amount:sum desc', limit=10):
            top.append({'name': emp.sudo().name, 'amount': amount,
                        'domain': outstanding_dom + [('employee_id', '=', emp.id)]})
        overdue_by_dept = []
        for dept, amount in Line._read_group(overdue_dom, ['department_id'], ['amount:sum'],
                                             order='amount:sum desc', limit=8):
            overdue_by_dept.append({'name': dept.sudo().name or self.env._('No department'),
                                    'amount': amount,
                                    'domain': overdue_dom + [('department_id', '=', dept.id)]})

        # Labour Law Art. 92: employees whose payroll this month takes more than
        # half the gross salary. Percentages only for the roles that read wages.
        over_half = []
        if self.env.su or any(user.has_group(g) for g in _SALARY_READERS):
            gross_of = Ded._ksw_gross_of
            for emp, amount in Line._read_group(due_dom, ['employee_id'], ['amount:sum']):
                gross = gross_of(emp)
                if gross and amount > gross / 2:
                    # Payroll takes at most the net pay and carries the rest,
                    # so the share is capped at the whole salary.
                    over_half.append({'name': emp.sudo().name, 'amount': amount,
                                      'pct': round(min(amount, gross) / gross * 100),
                                      'domain': due_dom + [('employee_id', '=', emp.id)]})
            over_half.sort(key=lambda r: -r['pct'])

        # Six months back and six ahead: collected and still to collect, by month.
        months = [month + relativedelta(months=i) for i in range(-6, 6)]
        sums = defaultdict(lambda: [0.0, 0.0])
        for period, state, amount in Line._read_group(
                [('period_date', '>=', months[0]), ('period_date', '<=', months[-1]),
                 ('state', 'in', ('paid', 'pending')),
                 ('deduction_id.state', 'in', ('active', 'completed'))],
                ['period_date:month', 'state'], ['amount:sum']):
            key = period.replace(day=1) if period else None
            sums[key][0 if state == 'paid' else 1] += amount
        trend = [{'label': format_date(self.env, m, date_format='MMM yy'),
                  'collected': sums[m][0], 'pending': sums[m][1], 'future': m >= month}
                 for m in months]

        # What was added this month, by type (penalties and fees arrive here).
        new_dom = [('create_date', '>=', fields.Datetime.to_datetime(month)), ('state', '!=', 'cancelled')]
        new_by_type = [{'name': t.display_name, 'count': c, 'amount': a,
                        'domain': new_dom + [('type_id', '=', t.id)]}
                       for t, c, a in Ded._read_group(new_dom, ['type_id'], ['__count', 'amount:sum'],
                                                      order='amount:sum desc')]

        return {
            'currency': {'symbol': currency.symbol, 'position': currency.position,
                         'digits': currency.decimal_places},
            'month_label': format_date(self.env, month, date_format='MMMM y'),
            'last_month_label': format_date(self.env, last_month, date_format='MMMM y'),
            'outstanding': {'amount': total(outstanding_dom), 'people': people(outstanding_dom),
                            'domain': outstanding_dom},
            'due': {'amount': total(due_dom), 'people': people(due_dom), 'domain': due_dom},
            'overdue': {'amount': total(overdue_dom), 'people': people(overdue_dom), 'domain': overdue_dom},
            'collected': {'amount': last_paid, 'due': last_due,
                          'rate': round(last_paid / last_due * 100) if last_due else 0,
                          'domain': last_paid_dom, 'missed_domain': last_due_dom + [('state', '=', 'pending')]},
            'chain': chain,
            'chain_total': len(in_chain),
            'consent_missing': {'count': len(consent_missing),
                                'domain': [('id', 'in', consent_missing.ids)]},
            'by_type': by_type,
            'top': top,
            'overdue_by_dept': overdue_by_dept,
            'over_half': over_half[:10],
            'show_salary': bool(over_half) or self.env.su or any(user.has_group(g) for g in _SALARY_READERS),
            'trend': trend,
            'new_by_type': new_by_type,
            'new_total': {'count': sum(r['count'] for r in new_by_type),
                          'amount': sum(r['amount'] for r in new_by_type), 'domain': new_dom},
        }
