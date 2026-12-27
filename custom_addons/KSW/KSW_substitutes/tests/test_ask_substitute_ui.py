"""Approve on the leave of an only approver takes the user to the field that is
missing, on the request itself and from the phone's cards."""
from datetime import timedelta

from odoo.tests import HttpCase, tagged

# Approve: no dialog, the field is marked and holds the cursor. A colleague is
# chosen there, and Approve goes through.
APPROVE_JS = """
    const t0 = Date.now();
    let step = 'open';
    const tick = () => {
        const button = document.querySelector('button[name=action_dm_approve]');
        const field = document.querySelector('.o_ksw_substitute [name=x_substitute_user_id]');
        const invalid = document.querySelector('.o_ksw_substitute .o_ksw_fill_here');
        const option = [...document.querySelectorAll('.o-autocomplete--dropdown-item a')]
            .find(a => a.textContent.trim().startsWith('ask_member_login'));
        if (document.querySelector('.o_dialog')) {
            return console.error('a dialog instead of the field');
        }
        if (step === 'open' && button && field && !button.disabled) {
            if (invalid) { return console.error('marked before Approve'); }
            button.click(); step = 'refused';
        } else if (step === 'refused' && invalid && field.contains(document.activeElement)) {
            const input = field.querySelector('input');
            input.value = 'ask_member';
            input.dispatchEvent(new InputEvent('input', { bubbles: true })); step = 'choose';
        } else if (step === 'choose' && option) {
            option.click(); step = 'chosen';
        } else if (step === 'chosen' && !invalid && !option && !button.disabled) {
            button.click(); step = 'approved';
        } else if (step === 'approved' && !button && document.querySelector('.o_form_saved, .o_form_view')) {
            return console.log('test successful');
        }
        if (Date.now() - t0 > 15000) { return console.error('stuck at: ' + step); }
        setTimeout(tick, 200);
    };
    tick();
"""

# The mark must not lock the page: Refuse still opens its question.
REFUSE_JS = """
    const t0 = Date.now();
    let step = 'open';
    const tick = () => {
        const approve = document.querySelector('button[name=action_dm_approve]');
        const refuse = document.querySelector('button[name=action_refuse]');
        if (step === 'open' && approve && !approve.disabled && document.querySelector('.o_ksw_must_choose')) {
            approve.click(); step = 'asked';
        } else if (step === 'asked' && document.querySelector('.o_ksw_fill_here') && refuse && !refuse.disabled) {
            refuse.click(); step = 'refusing';
        } else if (step === 'refusing' && (document.querySelector('.o_dialog') || !refuse)) {
            return console.log('test successful');
        }
        if (Date.now() - t0 > 15000) { return console.error('stuck at: ' + step); }
        setTimeout(tick, 200);
    };
    tick();
"""

# The server's message (phone card, list) has the button that leads there.
CARD_JS = """
    const t0 = Date.now();
    let asked = false, pressed = false;
    const tick = () => {
        const services = window.odoo.__WOWL_DEBUG__?.root?.env?.services;
        const dialog = document.querySelector('.o_dialog');
        const field = document.querySelector('.o_ksw_substitute [name=x_substitute_user_id]');
        if (!asked && services && document.querySelector('.o_main_navbar, .o_ksw_home')) {
            asked = true;
            services.orm.call('hr.leave', 'action_dm_approve', [[%d]]);
        } else if (dialog && !pressed) {
            const button = [...dialog.querySelectorAll('button')]
                .find(b => b.textContent.includes('Take Me There'));
            if (button) { button.click(); pressed = true; }
        } else if (pressed && field && document.querySelector('.o_ksw_substitute .o_ksw_fill_here')
                   && field.contains(document.activeElement)) {
            return console.log('test successful');
        }
        if (Date.now() - t0 > 15000) {
            return console.error('stuck, asked: ' + asked + ' pressed: ' + pressed);
        }
        setTimeout(tick, 200);
    };
    tick();
"""


@tagged('post_install', '-at_install')
class TestAskSubstituteUI(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, mail_notrack=True))
        user, team = cls.env.ref('base.group_user'), cls.env.ref('KSW_annual_leave.group_leave_supervisor')
        boss = cls._person('ask_boss_login', user | team)
        chief = cls._person('ask_chief_login', user | team, boss)
        cls._person('ask_member_login', user, chief)
        leave_type = cls.env['hr.leave.type'].create({
            'name': 'Ask Annual', 'requires_allocation': False, 'leave_validation_type': 'annual_multi',
            'is_annual_leave': True})
        today = cls.env['ksw.substitution']._ksw_today()
        cls.leave = cls.env['hr.leave'].create({
            'employee_id': chief.id, 'holiday_status_id': leave_type.id,
            'request_date_from': today + timedelta(days=5), 'request_date_to': today + timedelta(days=14)})

    @classmethod
    def _person(cls, login, groups, parent=None):
        user = cls.env['res.users'].create({
            'name': login, 'login': login, 'password': login, 'ksw_tour_done': True, 'group_ids': [(6, 0, groups.ids)]})
        return cls.env['hr.employee'].create({
            'name': login, 'user_id': user.id, 'parent_id': parent.id if parent else False,
            'leave_manager_id': parent.user_id.id if parent else False})

    def test_approve_leads_to_the_field(self):
        self.browser_js('/odoo/hr.leave/%s' % self.leave.id, APPROVE_JS, login='ask_boss_login', timeout=60)
        self.leave.invalidate_recordset()
        self.assertEqual(self.leave.x_substitute_user_id.login, 'ask_member_login')
        self.assertEqual(self.leave.x_annual_approval_state, 'pending_hr')

    def test_message_elsewhere_leads_to_the_field(self):
        self.browser_js('/odoo?debug=1', CARD_JS % self.leave.id, login='ask_boss_login', timeout=60)

    def test_refuse_is_not_blocked_by_the_mark(self):
        self.browser_js('/odoo/hr.leave/%s' % self.leave.id, REFUSE_JS, login='ask_boss_login', timeout=60)
