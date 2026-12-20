"""The example questions under the ask box, per user.

A suggestion is a promise: clicking it must give a real answer. So each one
names the model and fields it reads and whose records it asks about, and is
offered only when the same guard the tools obey would answer it for this
user. A fixed list ("Show me all loans above 5,000 SAR" for everyone) sent
employees who see nobody's loans but their own to a refusal or to "0
loans", which reads as a fact about the company (Dec 2026, KSWCO: 20 of the
first 36 questions were suggestion clicks).
"""
from odoo import api, models
from odoo.fields import Domain
from odoo.tools.translate import LazyTranslate

from .ai_guard import ToolInputError

_lt = LazyTranslate(__name__)

MAX_SUGGESTIONS = 4
MAX_OTHERS = 3  # leave room for one question about the user's own records

# (question, model, scope, fields the answer reads)
# scope 'others': the user sees records of other employees (team or company)
# scope 'own':    the user has records of his own
# Listed in the order they are offered: work questions first.
SUGGESTIONS = [
    (_lt('Who is on annual leave this week?'), 'hr.leave', 'others',
     ['employee_id', 'holiday_status_id', 'request_date_from',
      'request_date_to', 'state']),
    (_lt('Show me all active loans above 5,000 SAR'), 'ksw.deduction',
     'others', ['employee_id', 'amount', 'is_loan', 'state']),
    (_lt('Total net salaries this month compared with last month'),
     'hr.payslip', 'others', ['employee_id', 'x_net_wage', 'date_from',
                              'state']),
    (_lt('Which vehicles are in the workshop right now?'),
     'ksw.workshop.request', 'others', ['vehicle_id', 'state']),
    (_lt('Open tickets by request type'), 'helpdesk.ticket', 'others',
     ['category_id', 'state']),
    (_lt('Employees absent more than 3 days last month'), 'hr.attendance',
     'others', ['employee_id', 'check_in', 'x_is_absent']),
    (_lt('Total deductions due this month per department'),
     'ksw.deduction.line', 'others',
     ['employee_id.department_id', 'amount', 'period_date']),

    (_lt('Explain my last payslip'), 'hr.payslip', 'own',
     ['x_net_wage', 'date_from', 'state']),
    (_lt('How much is left on my loans and deductions?'), 'ksw.deduction',
     'own', ['amount', 'state']),
    (_lt('My time off this year'), 'hr.leave', 'own',
     ['holiday_status_id', 'request_date_from', 'request_date_to', 'state']),
    # An employee's attendance screen shows the day status, not x_is_absent.
    (_lt('Was I late or absent this month?'), 'hr.attendance', 'own',
     ['check_in', 'x_day_status', 'x_late_minutes']),
    (_lt('Status of my workshop requests'), 'ksw.workshop.request', 'own',
     ['vehicle_id', 'state']),
    (_lt('Status of my open tickets'), 'helpdesk.ticket', 'own', ['state']),
]


class KswAiSuggestions(models.AbstractModel):
    _inherit = 'ksw.ai.guard'

    @api.model
    def _ksw_suggestions(self):
        """The example questions this user can actually get answered."""
        catalog = self.env['ksw.ai.tools']._catalog()
        others, own = [], []
        for text, model, scope, names in SUGGESTIONS:
            if model not in catalog:
                continue
            if scope == 'others' and len(others) >= MAX_OTHERS:
                continue
            try:
                if not self._ksw_suggestion_ok(model, scope, names):
                    continue
            except ToolInputError:
                continue
            (others if scope == 'others' else own).append(str(text))
        own = own[:MAX_SUGGESTIONS - len(others)]
        return others + own

    @api.model
    def _ksw_suggestion_ok(self, model, scope, names):
        """Raises ToolInputError, or returns False, when the tools would
        refuse or come back empty."""
        for name in names:
            self._check_path(model, name)
        own = self._own_domain(model)
        if own is None:
            return False
        Model = self.env[model]
        if scope == 'own':
            return bool(Model.search(own, limit=1))
        # Other people's pay only reaches the payroll roles: for anyone
        # else the tools narrow the query to his own records.
        if self._is_pay(model, names) and not self._pay_privileged():
            return False
        return bool(Model.search(~Domain(own), limit=1))
