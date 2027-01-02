"""The supervisor's lists as worklists (Jan 2027): Delivery Notes, App
Deliveries, Client Locations, Clients and Their Locations, Branches.

A figure above a list is also its filter, so each must count exactly what
its filter shows; a row's status follows one rule; the opened row offers a
step only to whoever the server lets take it.
"""
from lxml import etree

from odoo.tests import tagged
from odoo.tools.safe_eval import safe_eval

from .test_offline_capture import OfflineCaptureCommon
from .test_water_delivery import HERE

NOTES = [('x_is_water_delivery', '=', True)]
CLIENTS = [('x_is_water_client', '=', True)]


@tagged('post_install', '-at_install')
class TestWaterPages(OfflineCaptureCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.billing_user = cls.env['res.users'].create({
            'name': 'Pages Billing', 'login': 'pages-bill@ksw.test',
            'group_ids': [(6, 0, [cls.env.ref('KSW_water_delivery.group_water_billing').id])]})
        cls.Note = cls.env['stock.picking']
        # These notes are issued by the driver himself, whatever the pilot
        # branch is set to in this database.
        cls.picking_type.x_issue_mode = 'driver'

    # ------------------------------------------------------------------
    def _filter_domain(self, records, view, name):
        """The domain of a filter, as the search view holds it; None for one
        only the browser can work out (it starts at the reader's midnight)."""
        arch = etree.fromstring(
            records.get_view(self.env.ref(view).id, 'search')['arch'])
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
        checked = 0
        for figure in figures.values():
            if not figure['filter']:
                continue
            narrowed = self._filter_domain(records, view, figure['filter'])
            if narrowed is None or (figure['optional'] and not figure['values']):
                # Left out of the band while it has nothing of its own to say.
                continue
            shown = records.search_count(domain + narrowed)
            self.assertEqual(
                self._said(figure), records._number(shown, digits=0),
                '%s says %s and its filter shows %s' % (figure['label'], self._said(figure), shown))
            checked += 1
        self.assertTrue(checked, 'No figure of the page is a filter')
        return figures

    def _held_capture(self, ref='pg-held'):
        return self.Capture.create({
            'uuid': ref, 'driver_id': self.driver.id, 'partner_id': self.customer.id,
            'product_id': self.water.id, 'entered_qty': 2, 'state': 'held',
            'hold_reason': '1.8 km from the client (300 m allowed)',
            'captured_at': '2026-12-15 08:00:00'})

    # ------------------------------------------------------------------
    # Delivery Notes
    # ------------------------------------------------------------------
    def test_one_rule_says_where_a_note_stands(self):
        stage = self.Note._water_note_stage
        self.assertEqual(stage('cancel', True, True, False, 'to invoice'), 'cancelled')
        self.assertEqual(stage('assigned', True, True, False, 'no'), 'held')
        self.assertEqual(stage('assigned', False, True, False, 'no'), 'open')
        self.assertEqual(stage('done', False, True, False, 'to invoice'), 'unsigned')
        self.assertEqual(stage('done', False, True, True, 'to invoice'), 'to_invoice')
        self.assertEqual(stage('done', False, False, False, 'invoiced'), 'invoiced')
        self.assertEqual(stage('done', False, False, False, 'no'), 'issued')

    def test_a_note_says_its_status_and_the_reason(self):
        note = self._issue_note().picking_id
        self.assertEqual(note.x_wn_state, 'to_invoice')
        self.assertTrue(note.x_wn_when)
        self.assertEqual(note.x_wn_driver_note, self.vehicle.name)
        # Signature required and none taken: said on the row, in words.
        note.sudo().write({'x_signed_on': False})
        note.invalidate_recordset()
        self.assertEqual(note.x_wn_state, 'unsigned')
        self.assertIn('not signed', note.x_wn_state_note)

    def test_each_figure_of_delivery_notes_is_its_filter(self):
        first = self._issue_note().picking_id
        self._issue_note()
        first.sudo().write({'x_signed_on': False})
        notes = self.Note.with_user(self.billing_user)
        figures = self._assert_figures_are_their_filters(
            notes, NOTES, 'KSW_water_delivery.view_water_delivery_note_search')
        self.assertEqual(figures['to_invoice']['filter'], 'to_invoice')
        self.assertIn('unsigned', figures)
        # The To Invoice filter is billing's: a supervisor reads the number,
        # and is not handed a filter his search view does not have.
        supervisor = self._figures(self.Note.with_user(self.dispatcher_user), NOTES)
        self.assertFalse(supervisor['to_invoice']['filter'])

    def test_the_figures_are_of_the_page_not_of_every_transfer(self):
        self._issue_note()
        # Inventory's own transfers page may answer here: never the notes'.
        transfers = self.Note.ksw_summary([('picking_type_code', '=', 'internal')])
        keys = {figure['key'] for figure in transfers['figures']}
        self.assertFalse(keys & {'notes', 'delivered', 'held', 'unsigned', 'to_invoice'})

    def test_an_opened_note_shows_its_documents(self):
        note = self._issue_note().picking_id
        peek = note.with_user(self.dispatcher_user).ksw_peek()
        self.assertEqual(peek['id'], note.id)
        self.assertEqual(peek['chip']['text'], 'To Invoice')
        current = [step for step in peek['flow'] if step['current']]
        self.assertEqual(len(current), 1)
        self.assertEqual(current[0]['name'], note.name)
        self.assertEqual(peek['open']['res_id'], note.id)
        titles = [section['title'] for section in peek['sections']]
        self.assertIn('Delivery', titles)

    # ------------------------------------------------------------------
    # App Deliveries
    # ------------------------------------------------------------------
    def test_a_held_delivery_is_accepted_from_the_opened_row_by_its_supervisor_only(self):
        capture = self._held_capture()
        Capture = self.env['ksw.water.capture']
        mine = self._figures(Capture.with_user(self.dispatcher_user), [])['mine']
        self.assertEqual(self._said(mine), '1')
        self.assertIn('1.8 km from the client (300 m allowed)',
                      capture.with_user(self.dispatcher_user).x_ad_state_note)
        keys = lambda user: [  # noqa: E731
            action['key'] for action in capture.with_user(user).ksw_peek()['actions']]
        self.assertIn('accept', keys(self.dispatcher_user))
        # Another supervisor reads it, and is offered nothing to press.
        other = self.env['res.users'].create({
            'name': 'Other Desk', 'login': 'pages-other@ksw.test',
            'group_ids': [(6, 0, [self.env.ref('KSW_water_delivery.group_water_dispatcher').id])]})
        self.env['hr.employee'].create({'name': 'Other Desk', 'user_id': other.id})
        self.assertNotIn('accept', keys(other))
        self.assertEqual(self._said(self._figures(Capture.with_user(other), [])['mine']), '0')

    def test_each_figure_of_app_deliveries_is_its_filter(self):
        self._held_capture()
        self._receive(ref='pg-ok')
        self._assert_figures_are_their_filters(
            self.env['ksw.water.capture'].with_user(self.dispatcher_user), [],
            'KSW_water_delivery.view_water_capture_search')

    def test_a_capture_is_named_by_its_client_and_the_readers_time(self):
        capture = self._held_capture()
        name = capture.with_context(tz='Asia/Riyadh').display_name
        self.assertIn(self.customer.name, name)
        self.assertIn('11:00', name, 'Riyadh is three hours ahead of the stored moment')

    # ------------------------------------------------------------------
    # Client Locations
    # ------------------------------------------------------------------
    def _pin(self, uuid='pg-pin'):
        self.env['res.partner'].sudo()._water_receive_pins([{
            'uuid': uuid, 'partner_id': self.customer.id, 'latitude': HERE[0],
            'longitude': HERE[1], 'accuracy': 12.0, 'captured_at': '2026-12-15 08:00:00',
            'app_version': '1.0.7'}], self.driver)
        return self.env['ksw.water.location.request'].sudo().search([('uuid', '=', uuid)])

    def test_a_pin_is_approved_from_the_opened_row(self):
        request = self._pin()
        Request = self.env['ksw.water.location.request'].with_user(self.dispatcher_user)
        figures = self._assert_figures_are_their_filters(
            Request, [], 'KSW_water_delivery.view_water_location_request_search')
        self.assertEqual(self._said(figures['mine']), '1')
        mine = request.with_user(self.dispatcher_user)
        self.assertIn('within', mine.x_lr_sender_note)
        peek = mine.ksw_peek()
        approve = [action for action in peek['actions'] if action['key'] == 'approve']
        self.assertTrue(approve, 'The supervisor is offered Approve Location')
        getattr(mine, approve[0]['method'])()
        self.assertEqual(request.state, 'approved')
        after = mine.ksw_peek()
        self.assertFalse([action for action in after['actions'] if action['key'] == 'approve'])
        self.assertEqual(self._said(self._figures(Request, [])['mine']), '0')

    def test_a_client_of_many_branches_keeps_to_one_line(self):
        # The row names two branches and counts the rest; the opened row
        # beside the list still names them all.
        Request = self.env['ksw.water.location.request']
        self.assertEqual(Request._wp_few('Nabiya, Jubail'), 'Nabiya, Jubail')
        self.assertEqual(Request._wp_few('Nabiya, Jubail, Manifa, Haradh'), 'Nabiya, Jubail +2')
        self.assertFalse(Request._wp_few(False))

    # ------------------------------------------------------------------
    # Clients and Their Locations
    # ------------------------------------------------------------------
    def test_the_clients_page_counts_every_client_once(self):
        Partner = self.env['res.partner'].with_user(self.dispatcher_user)
        figures = self._assert_figures_are_their_filters(
            Partner, CLIENTS, 'KSW_water_delivery.view_water_client_location_search')
        parts = sum(int(self._said(figures[key]).replace(',', '') or 0)
                    for key in ('located', 'missing', 'pending', 'reset') if key in figures)
        self.assertEqual(parts, Partner.search_count(CLIENTS))
        # The same model on another page keeps that page's own answer.
        self.assertEqual(Partner.ksw_summary([('customer_rank', '>', 0)])['figures'], [])

    def test_an_opened_client_shows_its_last_deliveries(self):
        note = self._issue_note().picking_id
        peek = self.customer.with_user(self.dispatcher_user).ksw_peek()
        lists = {block['key']: block for block in peek['lists']}
        self.assertIn(note.name, [line['name'] for line in lists['notes']['lines']])
        self.assertFalse(peek['open'], 'The contact card is not the supervisor\'s page')

    # ------------------------------------------------------------------
    # Branches
    # ------------------------------------------------------------------
    def test_a_branch_row_says_its_settings_in_a_few_words(self):
        branch = self.picking_type
        branch.write({'x_issue_mode': 'dispatch', 'x_location_rule': 'enforce',
                      'x_location_radius_m': 300, 'x_signature_required': False,
                      'x_dispatcher_user_ids': [(6, 0, self.dispatcher_user.ids)]})
        self.assertEqual(branch.x_wb_starter, 'The dispatcher')
        self.assertEqual(branch.x_wb_dispatchers, self.dispatcher_user.name)
        self.assertEqual(branch.x_wb_proof, 'At the approved location')
        self.assertIn('no signature', branch.x_wb_proof_note)
        self.assertIn('within 300 m', branch.x_wb_proof_note)
        branch.write({'x_issue_mode': 'driver', 'x_location_rule': 'capture',
                      'x_signature_required': True})
        self.assertEqual(branch.x_wb_starter, 'The driver')
        self.assertFalse(branch.x_wb_dispatchers)
        self.assertNotIn('within', branch.x_wb_proof_note)
        self.assertIn('signature required', branch.x_wb_proof_note)
        self.assertEqual(branch.x_wb_cash, 'Set up' if branch.x_cash_partner_id else 'Not set up')
