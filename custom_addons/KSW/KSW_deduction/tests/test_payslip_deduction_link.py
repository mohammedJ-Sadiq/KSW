"""Other Inputs on the payslip: press the deduction to open it."""
from datetime import date

from odoo.tests import HttpCase, new_test_user, tagged

from .common import DeductionCommon


class PayslipLinkCommon(DeductionCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = new_test_user(
            cls.env, 'ksw_link_owner', password='ksw_link_owner_1',
            groups='base.group_user,KSW_payroll.group_hr_payroll_self')
        # A first login gets the welcome tour, which moves the user to Home
        # 1.5 s after load (KSW_backend_theme) and would race this test.
        if 'ksw_tour_done' in cls.owner._fields:
            cls.owner.ksw_tour_done = True
        cls.employee.user_id = cls.owner
        cls.ded = cls.env['ksw.deduction'].create({
            'employee_id': cls.employee.id,
            'type_id': cls.type_internal_pen.id,
            'amount': 1250.0,
            'installments': 1,
            'start_month': date(2026, 4, 1),
            'reason': 'Link test',
        })
        cls.ded.action_submit()
        cls.version = cls.employee.current_version_id
        cls.slip = cls.env['hr.payslip'].create({
            'employee_id': cls.employee.id,
            'name': 'Link slip',
            'date_from': date(2026, 4, 1),
            'date_to': date(2026, 4, 30),
            'struct_id': cls.env.ref('om_hr_payroll.structure_base').id,
            'version_id': cls.version.id,
        })
        cls.slip.input_line_ids.unlink()
        cls.input = cls._add_input('KSW_DED_%d' % cls.ded.line_ids.id)

    @classmethod
    def _add_input(cls, code, name=None):
        return cls.env['hr.payslip.input'].create({
            'payslip_id': cls.slip.id,
            'version_id': cls.version.id,
            'name': name or 'Internal Penalty [%s] inst 1/1' % cls.ded.name,
            'code': code,
            'amount': 1250.0,
        })


@tagged('post_install', '-at_install')
class TestPayslipDeductionLink(PayslipLinkCommon):

    def test_employee_gets_the_link_and_can_open_it(self):
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual(self.input.with_user(self.owner).x_deduction_id, self.ded)
        self.ded.with_user(self.owner).check_access('read')

    def test_payslip_reader_without_the_deduction_gets_no_link(self):
        reviewer = new_test_user(
            self.env, 'ksw_link_reviewer',
            groups='base.group_user,KSW_payroll.group_hr_payroll_reviewer')
        self.env.flush_all()
        self.env.invalidate_all()
        line = self.input.with_user(reviewer)
        self.assertEqual(line.amount, 1250.0)
        self.assertFalse(line.x_deduction_id)

    def test_revision_line_links_too(self):
        line = self._add_input('KSW_DEDP_%d' % self.ded.line_ids.id)
        self.assertEqual(line.x_deduction_id, self.ded)

    def test_installment_replaced_by_a_reschedule(self):
        gone = self.env['ksw.deduction.line'].search([], order='id desc', limit=1).id + 100000
        self.assertEqual(self._add_input('KSW_DED_%d' % gone).x_deduction_id, self.ded)

    def test_reference_of_another_employee_is_not_used(self):
        other = self._make_deduction(self.type_internal_pen, employee=self.employee_b,
                                     amount=100.0, installments=1)
        gone = self.env['ksw.deduction.line'].search([], order='id desc', limit=1).id + 100000
        line = self._add_input('KSW_DED_%d' % gone, 'Internal Penalty [%s] inst 1/1' % other.name)
        self.assertFalse(line.x_deduction_id)

    def test_other_inputs_have_no_link(self):
        self.assertFalse(self._add_input('VACATION_BAL').x_deduction_id)


@tagged('post_install', '-at_install')
class TestPayslipDeductionLinkUI(PayslipLinkCommon, HttpCase):

    def _press_the_deduction(self):
        """As the employee: open the payslip, press the reference."""
        self.browser_js('/odoo/hr.payslip/%d' % self.slip.id, """
            (async () => {
                const until = async (find) => {
                    for (let i = 0; i < 80; i++) {
                        const el = find();
                        if (el) return el;
                        await new Promise((r) => setTimeout(r, 250));
                    }
                };
                await until(() => odoo.__WOWL_DEBUG__);
                const env = odoo.__WOWL_DEBUG__.root.env;
                const link = () => document.querySelector(
                    'div[name="input_line_ids"] td[name="x_deduction_id"] a.o_form_uri');
                for (const tab of document.querySelectorAll('.o_notebook .nav-link')) {
                    if (link()) break;
                    tab.click();
                    await new Promise((r) => setTimeout(r, 400));
                }
                if (!link()) {
                    console.error('no link on the deduction in Other Inputs');
                    return;
                }
                link().click();
                const opened = await until(() => {
                    const c = env.services.action.currentController;
                    return c && c.action.res_model === 'ksw.deduction'
                        && document.querySelector('.o_form_view div[name="line_ids"], .o_form_view .o_form_sheet');
                });
                const c = env.services.action.currentController;
                if (!opened || c.props.resId !== %(ded)d) {
                    console.error('the deduction did not open');
                    return;
                }
                console.log('test successful');
            })();
        """ % {'ded': self.ded.id},
            ready='!!document.querySelector(".o_form_view .o_notebook .nav-link")',
            login='ksw_link_owner', timeout=120)

    def test_employee_presses_the_deduction_on_a_draft_payslip(self):
        self._press_the_deduction()

    def test_employee_presses_the_deduction_on_a_paid_payslip(self):
        self.env.cr.execute("UPDATE hr_payslip SET state = 'done' WHERE id = %s", [self.slip.id])
        self.env.invalidate_all()
        self._press_the_deduction()


@tagged('post_install', '-at_install')
class TestPayslipDeductionLinkPhone(TestPayslipDeductionLinkUI):
    """Same on a phone, where the lines are shown as cards."""
    allow_inherited_tests_method = True
    browser_size = '390x844'
    touch_enabled = True
