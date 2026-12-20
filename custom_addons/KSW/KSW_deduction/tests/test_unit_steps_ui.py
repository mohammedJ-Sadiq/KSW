"""Browser test (Dec 2026): a loan's status bar leaves out the steps its
business unit switched off (the statusbar `skip_field` option). Only the real
client shows it: the filtering happens in the widget."""
import json

from odoo.tests import HttpCase, tagged

from odoo.addons.KSW_deduction.models.ksw_deduction import LOAN_APPROVAL_STATES


@tagged('post_install', '-at_install')
class TestLoanStatusBarUI(HttpCase):

    def test_status_bar_hides_a_switched_off_step(self):
        unit = self.env['ksw.business.unit'].create({'name': 'LSB Unit'})
        dept = self.env['hr.department'].create({'name': 'LSB Dept', 'x_business_unit_id': unit.id})
        employee = self.env['hr.employee'].create({'name': 'LSB Employee', 'department_id': dept.id})
        unit.step_ids.filtered(lambda s: s.process == 'loan' and s.step == 'hr').is_active = False
        loan = self.env['ksw.deduction'].sudo().create({
            'employee_id': employee.id, 'type_id': self.env.ref('KSW_deduction.type_loan').id,
            'amount': 1000.0, 'installments': 2})
        loan.write({'approval_state': 'pending_acc'})
        self.assertEqual(loan.x_skipped_steps, 'pending_hr')
        labels = dict(LOAN_APPROVAL_STATES)
        code = """
            (async () => {
                let bar;
                for (let i = 0; i < 80; i++) {
                    bar = document.querySelector('.o_form_view .o_statusbar_status');
                    if (bar && bar.innerText.includes(%(acc)s)) break;
                    await new Promise((r) => setTimeout(r, 250));
                }
                const text = bar ? bar.innerText : '';
                if (!text.includes(%(acc)s)) {
                    console.error('status bar not rendered: ' + text);
                } else if (text.includes(%(hr)s)) {
                    console.error('switched-off step still on the status bar: ' + text);
                } else if (!text.includes(%(dm)s)) {
                    console.error('a running step went missing: ' + text);
                } else {
                    console.log('test successful');
                }
            })();
        """ % {'acc': json.dumps(labels['pending_acc']), 'hr': json.dumps(labels['pending_hr']),
               'dm': json.dumps(labels['pending_dm'])}
        self.browser_js('/odoo/ksw.deduction/%d' % loan.id, code, login='admin', timeout=180)
