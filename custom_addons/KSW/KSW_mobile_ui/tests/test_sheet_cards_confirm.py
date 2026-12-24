# -*- coding: utf-8 -*-
"""Confirm and Send to Payroll on the attendance sheet cards (Dec 2026): the
list's header button, on the view a phone opens first."""
from lxml import etree

from odoo import fields
from odoo.tests import HttpCase, new_test_user, tagged

CARDS = 'KSW_mobile_ui.ksw_attendance_sheet_view_kanban_mobile'
LIST = 'KSW_attendance_sheet.ksw_attendance_sheet_view_list'

JS = """
    (async () => {
        const wait = (fn, what, ms = 20000) => new Promise((ok, ko) => {
            const t0 = Date.now();
            const h = setInterval(() => {
                const v = fn();
                if (v) { clearInterval(h); ok(v); }
                else if (Date.now() - t0 > ms) { clearInterval(h); ko(new Error('timeout: ' + what)); }
            }, 100);
        });
        const cards = () => [...document.querySelectorAll('.o_kanban_view .o_kanban_record:not(.o_kanban_ghost)')];
        const named = (name) => cards().find((c) => c.textContent.includes(name));
        await wait(() => named('SC First') && named('SC Second'), 'both cards');
        const button = await wait(() => [...document.querySelectorAll(
            '.o_control_panel_main_buttons button[name="action_confirm_my_team"]')].find((b) => b.offsetParent), 'button');
        const box = button.getBoundingClientRect();
        if (box.left < 0 || box.right > window.innerWidth + 1) { console.error('button off the screen'); return; }
        %s
        console.log('test successful');
    })();
"""


@tagged('post_install', '-at_install')
class TestSheetCardsConfirm(HttpCase):
    browser_size = '390x844'
    touch_enabled = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cal = cls.env.ref('resource.resource_calendar_std')
        cls.user = new_test_user(
            cls.env, 'sc_sup', password='sc_supPw123!',
            groups='base.group_user,KSW_attendance_sheet.group_attendance_sheet_supervisor')
        cls.user.ksw_tour_done = True
        Employee = cls.env['hr.employee']
        boss = Employee.create({'name': 'SC Supervisor', 'user_id': cls.user.id, 'resource_calendar_id': cal.id})
        today = fields.Date.context_today(cls.env['ksw.attendance.sheet'])
        cls.first, cls.second = cls.env['ksw.attendance.sheet'].create([{
            'employee_id': Employee.create({
                'name': name, 'parent_id': boss.id, 'resource_calendar_id': cal.id,
                'x_is_attendance_sheet': True}).id,
            'month': str(today.month), 'year': today.year,
        } for name in ('SC First', 'SC Second')])

    def _run(self, steps):
        action = self.env.ref('KSW_attendance_sheet.action_ksw_attendance_sheet')
        self.browser_js('/odoo/action-%s' % action.id, JS % steps, ready='odoo.isReady',
                        login='sc_sup', timeout=90)
        self.env.invalidate_all()

    def test_same_button_as_the_list(self):
        def button(xmlid, tag):
            arch = etree.fromstring(self.env.ref(xmlid).get_combined_arch())
            return dict(arch.xpath("/%s/header/button[@name='action_confirm_my_team']" % tag)[0].attrib)
        self.assertEqual(button(CARDS, 'kanban'), button(LIST, 'list'))

    def test_nothing_selected_sends_the_team(self):
        self._run("""
            button.click();
            await wait(() => !named('SC First') && !named('SC Second'), 'cards leave the unsent list');
        """)
        self.assertEqual((self.first + self.second).mapped('state'), ['confirmed', 'confirmed'])

    def test_a_held_card_sends_only_itself(self):
        self._run("""
            const card = named('SC First');
            card.dispatchEvent(new TouchEvent('touchstart', {bubbles: true}));
            await wait(() => card.classList.contains('o_record_selected'), 'card selected');
            card.dispatchEvent(new TouchEvent('touchend', {bubbles: true}));
            const colour = (c) => getComputedStyle(c).backgroundColor;
            if (colour(card) === colour(named('SC Second'))) { console.error('the selected card looks like the others'); return; }
            button.click();
            await wait(() => !named('SC First'), 'card leaves the unsent list');
            if (!named('SC Second')) { console.error('the other card was sent too'); return; }
        """)
        self.assertEqual(self.first.state, 'confirmed')
        self.assertEqual(self.second.state, 'draft')
