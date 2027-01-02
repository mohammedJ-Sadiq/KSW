"""The multiplier pages as worklists (Jan 2027): Client Multipliers, and
Multiplier Requests / Approvals.

A figure above a list is also its filter, so each counts what its filter
shows; a client's status follows one rule; the opened row offers the GM's
decision to the GM and Request Change to a Supervisor, and to nobody else.
"""
from datetime import timedelta

from lxml import etree

from odoo import fields
from odoo.tests import TransactionCase, tagged
from odoo.tools.safe_eval import safe_eval


@tagged('post_install', '-at_install')
class TestMultiplierPages(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.context_today(cls.env['res.users'])
        def user(login, *groups):
            # No password: a database may carry a password policy.
            return cls.env['res.users'].create({
                'name': login, 'login': '%s@ksw.test' % login,
                'group_ids': [(6, 0, [cls.env.ref(group).id for group in groups])]})
        cls.supervisor = user('mp_supervisor', 'base.group_user',
                              'KSW_water_delivery.group_water_dispatcher')
        cls.gm = user('mp_gm', 'base.group_user')
        cls.accountant = user('mp_accountant', 'base.group_user',
                              'account.group_account_invoice')
        Emp = cls.env['hr.employee']
        cls.gm_emp = Emp.create({'name': 'GM Water', 'user_id': cls.gm.id})
        cls.dept = cls.env['hr.department'].create({'name': 'Water Ops', 'x_gm_id': cls.gm_emp.id})
        Emp.create({'name': 'Supervisor', 'user_id': cls.supervisor.id,
                    'department_id': cls.dept.id})
        Customer = cls.env['ksw.bas.customer']
        Client = cls.env['ksw.client.multiplier']
        Rate = cls.env['ksw.client.multiplier.rate']
        cls.client = Client.create({'customer_id': Customer.create({
            'bas_code': '1203MP001', 'name_ar': 'عميل الصفحات'}).id})
        Rate.create({'client_id': cls.client.id, 'multiplier': 2.0, 'source': 'opening'})
        cls.plain = Client.create({'customer_id': Customer.create({
            'bas_code': '1203MP002', 'name_ar': 'عميل عادي'}).id})
        Rate.create({'client_id': cls.plain.id, 'multiplier': 1.0, 'source': 'opening'})
        cls.empty = Client.create({'customer_id': Customer.create({
            'bas_code': '1203MP003', 'name_ar': 'عميل بلا قيمة'}).id})
        cls.mine = [('id', 'in', (cls.client | cls.plain | cls.empty).ids)]

    # ------------------------------------------------------------------
    def _request(self, new=2.5, days=5):
        return self.env['ksw.client.multiplier.request'].with_user(self.supervisor).create({
            'client_id': self.client.id, 'new_multiplier': new,
            'effective_date': self.today + timedelta(days=days), 'reason': 'Site moved further'})

    def _sent(self, **kw):
        request = self._request(**kw)
        request.action_submit()
        return request

    def _filter_domain(self, records, view, name):
        arch = etree.fromstring(records.get_view(self.env.ref(view).id, 'search')['arch'])
        node = arch.xpath("//filter[@name='%s']" % name)
        self.assertTrue(node, 'The search view has no filter %s' % name)
        text = node[0].get('domain')
        return None if 'context_today' in text else safe_eval(text, {'uid': self.env.uid})

    def _figures(self, records, domain):
        return {figure['key']: figure for figure in records.ksw_summary(domain)['figures']}

    def _said(self, figure):
        return figure['values'][0]['text'] if figure['values'] else '0'

    def _assert_figures_are_their_filters(self, records, domain, view):
        figures = self._figures(records, domain)
        for figure in figures.values():
            narrowed = figure['filter'] and self._filter_domain(records, view, figure['filter'])
            if not narrowed or (figure['optional'] and not figure['values']):
                continue
            shown = records.search_count(domain + narrowed)
            self.assertEqual(
                self._said(figure), records._number(shown, digits=0),
                '%s says %s and its filter shows %s' % (figure['label'], self._said(figure), shown))
        return figures

    def _keys(self, record, user):
        return [action['key'] for action in record.with_user(user).ksw_peek()['actions']]

    # ------------------------------------------------------------------
    # Client Multipliers
    # ------------------------------------------------------------------
    def test_one_rule_says_where_a_multiplier_stands(self):
        stage = self.env['ksw.client.multiplier']._multiplier_stage
        self.assertEqual(stage(True, True, 2.0, True, True), 'stopped')
        self.assertEqual(stage(False, True, 0.0, True, True), 'waiting')
        self.assertEqual(stage(False, False, 0.0, True, True), 'none')
        self.assertEqual(stage(False, False, 2.0, True, True), 'scheduled')
        self.assertEqual(stage(False, False, 2.0, False, True), 'differs')
        self.assertEqual(stage(False, False, 2.0, False, False), 'in_force')

    def test_a_client_says_its_status_and_where_the_value_came_from(self):
        self.assertEqual(self.client.x_cm_state, 'in_force')
        self.assertEqual(self.client.x_cm_state_note, 'Opening value from BAS')
        self.assertIn('1203MP001', self.client.x_cm_client_note)
        self.assertEqual(self.empty.x_cm_state, 'none')
        request = self._sent(new=2.5)
        self.client.invalidate_recordset()
        # Read by an accountant, who cannot open the request itself.
        seen = self.client.with_user(self.accountant)
        self.assertEqual(seen.x_cm_state, 'waiting')
        self.assertIn('2.50', seen.x_cm_state_note)
        self.assertIn(request.name, seen.x_cm_state_note)
        request.with_user(self.gm).action_approve()
        self.client.invalidate_recordset()
        self.assertEqual(self.client.x_cm_state, 'scheduled')
        self.assertIn('2.50', self.client.x_cm_state_note)

    def test_each_figure_of_client_multipliers_is_its_filter(self):
        self._sent()
        Client = self.env['ksw.client.multiplier'].with_user(self.accountant)
        figures = self._assert_figures_are_their_filters(
            Client, self.mine, 'KSW_client_multiplier.view_client_multiplier_search')
        self.assertEqual(self._said(figures['clients']), '3')
        self.assertEqual(self._said(figures['standard']), '1')
        self.assertEqual(self._said(figures['weighted']), '1')
        self.assertEqual(self._said(figures['no_value']), '1')
        self.assertEqual(self._said(figures['waiting']), '1')

    def test_a_change_waiting_is_found_whoever_asks(self):
        self._sent()
        Client = self.env['ksw.client.multiplier']
        for user in (self.supervisor, self.gm, self.accountant):
            found = Client.with_user(user).search(
                self.mine + [('x_cm_change_waiting', '=', True)])
            self.assertEqual(found, self.client)
            rest = Client.with_user(user).search(
                self.mine + [('x_cm_change_waiting', '=', False)])
            self.assertEqual(rest, self.plain | self.empty)

    def test_request_change_is_offered_to_a_supervisor_only(self):
        self.assertEqual(self._keys(self.client, self.supervisor), ['change'])
        self.assertEqual(self._keys(self.client, self.accountant), [])
        peek = self.client.with_user(self.accountant).ksw_peek()
        lists = {block['key']: block for block in peek['lists']}
        self.assertEqual([line['name'] for line in lists['history']['lines']], ['2.00'])

    # ------------------------------------------------------------------
    # Multiplier Requests
    # ------------------------------------------------------------------
    def test_a_request_says_what_is_asked_and_who_holds_it(self):
        request = self._request()
        self.assertEqual(request.x_mr_ref, 'Draft')
        self.assertIn('Draft', request.display_name)
        self.assertEqual(request.x_mr_before, 'was 2.00')
        self.assertEqual(request.x_mr_state_note, 'not sent yet')
        request.action_submit()
        request.invalidate_recordset()
        self.assertEqual(request.x_mr_ref, request.name)
        self.assertEqual(request.display_name, request.name)
        self.assertIn(self.gm.name, request.x_mr_state_note)

    def test_the_gm_decides_from_the_opened_row(self):
        request = self._sent()
        Request = self.env['ksw.client.multiplier.request']
        figures = self._assert_figures_are_their_filters(
            Request.with_user(self.gm), [('id', '=', request.id)],
            'KSW_client_multiplier.view_multiplier_request_search')
        self.assertEqual(self._said(figures['mine']), '1')
        self.assertEqual(self._keys(request, self.gm), ['approve', 'return', 'refuse'])
        # The requester reads it and is offered nothing to press.
        self.assertEqual(self._keys(request, self.supervisor), [])
        peek = request.with_user(self.gm).ksw_peek()
        approve = peek['actions'][0]
        self.assertIn('2.50', approve['confirm'])
        getattr(request.with_user(self.gm), approve['method'])()
        self.assertEqual(request.state, 'approved')
        self.assertNotIn('approve', self._keys(request, self.gm))
        self.assertEqual(self._said(self._figures(
            Request.with_user(self.gm), [('id', '=', request.id)])['mine']), '0')

    def test_a_returned_request_is_sent_again_from_the_opened_row_by_its_requester(self):
        request = self._sent()
        request.with_user(self.gm)._return('Which site?')
        self.assertEqual(request.state, 'returned')
        self.assertEqual(request.x_mr_state_note, 'Which site?')
        self.assertEqual(self._keys(request, self.supervisor), ['send'])
        self.assertNotIn('send', self._keys(request, self.gm))
        request.with_user(self.supervisor).action_submit()
        self.assertEqual(request.state, 'pending')
