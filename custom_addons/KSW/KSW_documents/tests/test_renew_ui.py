"""Browser test: HR renews a document from the real dialog.

The renewal wizard read its document only through a context default; every
server-side test passed while HR, in the browser, got "Choose the document to
record." on Save (KSWCO, 20 Dec 2026). Only the client shows what it sends.

Needs the project venv (browser_js requires websocket-client):

    .venv/bin/python odoo-bin -c KSW_dev.conf --http-port=18077 --test-enable \\
      --test-tags /KSW_documents:TestRenewDialogUI -u KSW_documents --stop-after-init
"""
from datetime import timedelta

from odoo import fields
from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestRenewDialogUI(HttpCase):

    def test_officer_renews_from_the_dialog(self):
        officer = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'RUI Officer', 'login': 'rui_officer', 'password': 'rui_officer',
            'group_ids': [(6, 0, [self.env.ref('KSW_documents.group_document_officer').id,
                                  self.env.ref('hr.group_hr_user').id])]})
        truck = self.env['ksw.fleet.vehicle'].create({'name': 'RUI-1', 'vehicle_type': 'isuzu',
                                                      'x_registration_type': 'public'})
        doc_type = self.env['ksw.document.type'].search([('code', '=', 'operation_card')])
        today = fields.Date.today()
        self.env['ksw.document']._record_from_source(doc_type, truck, 'absher', number='77-001',
                                                     expiry=today - timedelta(days=5))
        old = self.env['ksw.document'].search([('vehicle_id', '=', truck.id), ('type_id', '=', doc_type.id),
                                               ('state', '=', 'confirmed')])
        new_expiry = (today + timedelta(days=365)).strftime('%m/%d/%Y')

        code = """
            (async () => {
                const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
                const origSend = XMLHttpRequest.prototype.send;
                XMLHttpRequest.prototype.send = function (body) {
                    if (String(body).includes('ksw.document.renew.wizard')) { console.log('KSW_RPC ' + body); }
                    return origSend.call(this, body);
                };
                for (let i = 0; i < 60 && !odoo.__WOWL_DEBUG__; i++) { await sleep(250); }
                const env = odoo.__WOWL_DEBUG__.root.env;
                const action = await env.services.orm.call('ksw.document', 'action_renew', [[%(doc)d]]);
                action.views = [[false, 'form']];
                await env.services.action.doAction(action);
                for (let i = 0; i < 40 && !document.querySelector('.modal div[name=expiry_date] input'); i++) {
                    await sleep(250);
                }
                await sleep(500);
                const input = document.querySelector('.modal div[name=expiry_date] input');
                input.focus();
                input.value = '%(expiry)s';
                input.dispatchEvent(new Event('input', {bubbles: true}));
                input.dispatchEvent(new Event('change', {bubbles: true}));
                input.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true}));
                await sleep(500);
                document.querySelector('.modal footer .btn-primary').click();
                for (let i = 0; i < 40; i++) {
                    if (document.querySelector('.o_error_dialog, .o_notification')) { break; }
                    await sleep(250);
                }
                const err = document.querySelector('.o_error_dialog');
                if (err) {
                    console.error('Renew refused: ' + err.textContent.trim().slice(0, 300));
                } else {
                    console.log('test successful');
                }
            })();
        """ % {'doc': old.id, 'expiry': new_expiry}
        self.browser_js('/odoo', code, ready='odoo.isReady === true', login='rui_officer', timeout=90)
        self.assertEqual(old.state, 'replaced')
