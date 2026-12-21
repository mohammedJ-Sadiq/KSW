"""Vehicle Review (KSW_fleet_allocation.group_fleet_allocation_reviewer) in
Vehicle Custody: every custody record readable, none writable, nothing on Home,
and every page of both apps opens for him (browser test: a missing access row
or rule shows as an error on the page, not in a shell probe).

The browser test needs the project venv (websocket-client):
    .venv/bin/python odoo-bin -c KSW_dev.conf --http-port=18077 --test-enable \\
      --test-tags /KSW_vehicle_custody:TestReviewerPages -u KSW_vehicle_custody --stop-after-init
"""
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

REVIEWER = 'KSW_fleet_allocation.group_fleet_allocation_reviewer'
CUSTODY_MODELS = ('ksw.vehicle.custody.request', 'ksw.vehicle.custody.document', 'ksw.vehicle.custody.inspection',
                  'ksw.vehicle.inspection', 'ksw.vehicle.inspection.line', 'ksw.fleet.vehicle.custody')


@tagged('post_install', '-at_install')
class TestReviewerCustody(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.reviewer = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'rvc_reviewer', 'login': 'rvc_reviewer_user', 'group_ids': [(6, 0, [cls.env.ref(REVIEWER).id])]})

    def test_reads_every_custody_record(self):
        for model in CUSTODY_MODELS:
            self.assertEqual(self.env[model].with_user(self.reviewer).search_count([]),
                             self.env[model].sudo().search_count([]), model)
        receipts = [('x_receipt_reason', '!=', False)]
        self.assertEqual(self.env['ksw.workshop.request'].with_user(self.reviewer).search_count(receipts),
                         self.env['ksw.workshop.request'].sudo().search_count(receipts))

    def test_writes_nothing_outside_his_departments(self):
        """The level includes Department User (his own departments, none here);
        every other record is read-only for him."""
        for model in CUSTODY_MODELS:
            record = self.env[model].sudo().search([], limit=1)
            if not record:
                continue
            with self.assertRaises(AccessError, msg=model):
                record.with_user(self.reviewer).check_access('write')

    def test_nothing_waits_for_him(self):
        for model in ('ksw.fleet.request', 'ksw.vehicle.custody.request'):
            self.assertFalse(self.env[model].with_user(self.reviewer).search_count(
                [('x_is_pending_my_action', '=', True)]), model)


@tagged('post_install', '-at_install')
class TestReviewerPages(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, login='ksw_reviewer_pages', password='ksw_reviewer_pagesPw1!',
                                 groups='base.group_user,' + REVIEWER)
        cls.user.ksw_tour_done = True

    def _open(self, url, check=''):
        """The page loads with no error (any RPC error fails browser_js)."""
        code = """setTimeout(() => {
            %s
            console.log('test successful');
        }, 1500)""" % check
        self.browser_js(url, code, ready="!!document.querySelector('.o_action_manager .o_view_controller')",
                        login='ksw_reviewer_pages', timeout=90)

    def _action(self, xmlid):
        return self.env.ref(xmlid).id

    def test_allocation_pages(self):
        vehicles = self._action('KSW_fleet_allocation.action_ksw_fleet_allocation_vehicles')
        self._open('/odoo/action-%s' % vehicles)
        vehicle = self.env['ksw.fleet.vehicle'].sudo().search([('x_is_own_fleet', '=', True)], limit=1)
        if vehicle:
            self._open('/odoo/action-%s/%s' % (vehicles, vehicle.id))
        requests = self._action('KSW_fleet_allocation.action_ksw_fleet_request')
        self._open('/odoo/action-%s' % requests)
        request = self.env['ksw.fleet.request'].sudo().search([('state', '=', 'draft')], limit=1) \
            or self.env['ksw.fleet.request'].sudo().search([], limit=1)
        if request:
            self._open('/odoo/action-%s/%s' % (requests, request.id), check="""
                for (const name of ['action_submit', 'action_cancel', 'action_reset_draft']) {
                    if (document.querySelector(`.o_form_view button[name="${name}"]`)) {
                        throw new Error(`the reviewer sees the ${name} button`);
                    }
                }""")
        self._open('/odoo/action-%s' % self._action('KSW_fleet_allocation.action_ksw_fleet_move'))
        self._open('/odoo/action-%s' % self._action('KSW_fleet_allocation.action_ksw_fleet_overview'))

    def test_custody_pages(self):
        for xmlid in ('KSW_vehicle_custody.action_ksw_vehicle_request_overview',
                      'KSW_vehicle_custody.action_ksw_vehicle_receipts',
                      'KSW_vehicle_custody.action_ksw_vehicle_inspection',
                      'KSW_vehicle_custody.action_ksw_fleet_vehicle_custody',
                      'KSW_vehicle_custody.action_ksw_document_readonly',
                      'KSW_vehicle_custody.action_ksw_vehicle_inspection_clearance'):
            self._open('/odoo/action-%s' % self._action(xmlid))
        forms = self._action('KSW_vehicle_custody.action_ksw_vehicle_custody')
        self._open('/odoo/action-%s' % forms)
        form = self.env['ksw.vehicle.custody.request'].sudo().search([], limit=1)
        if form:
            self._open('/odoo/action-%s/%s' % (forms, form.id))
