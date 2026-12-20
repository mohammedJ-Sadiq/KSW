import re

from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestDocumentScannerUI(HttpCase):
    """Scan Signed Copy, driven in real Chrome: a photo of a sheet lying on a
    table goes through the camera's file input, scanic finds the sheet and
    flattens it, and the upload lands as a PDF on the inspection.

    The photo is landscape and the sheet in it portrait, so a portrait page in
    the PDF proves the sheet was found (the editor's fallback frame keeps the
    photo's landscape shape). Needs websocket-client: run with the project
    .venv, or the test is skipped (CLAUDE.md gotcha #40)."""

    def test_scan_a_page_and_upload(self):
        vehicle = self.env['ksw.fleet.vehicle'].create({'name': 'QA-SCAN-UI', 'vehicle_type': 'trailer'})
        inspection = self.env['ksw.vehicle.inspection'].create({'vehicle_id': vehicle.id, 'kind': 'misuse'})
        self.browser_js('/odoo?debug=1', """
            (async () => {
                const until = async (test, what, ms = 30000) => {
                    const end = Date.now() + ms;
                    while (Date.now() < end) {
                        const hit = test();
                        if (hit) { return hit; }
                        await new Promise((r) => setTimeout(r, 200));
                    }
                    throw new Error('timed out waiting for ' + what);
                };
                const button = (label) => [...document.querySelectorAll('.o_ksw_scanner button')]
                    .find((b) => b.textContent.includes(label) && !b.disabled);
                // __WOWL_DEBUG__ exists in debug mode only (hence ?debug=1).
                const root = await until(() => odoo.__WOWL_DEBUG__ && odoo.__WOWL_DEBUG__.root, 'web client');
                const action = root.env.services.action;
                action.doAction({
                    type: 'ir.actions.client', tag: 'ksw_vehicle_custody.document_scanner', target: 'new',
                    params: {res_model: 'ksw.vehicle.inspection', res_id: %(id)s, title: 'QA'},
                });
                const input = await until(() => document.querySelector('.o_ksw_scanner input[capture]'), 'scanner');

                // A dark table, a slightly skewed white A4 sheet with lines of "ink".
                const photo = document.createElement('canvas');
                photo.width = 1600; photo.height = 1200;
                const ctx = photo.getContext('2d');
                ctx.fillStyle = '#3a3a3a'; ctx.fillRect(0, 0, 1600, 1200);
                ctx.fillStyle = '#f4f1ea';
                ctx.beginPath(); ctx.moveTo(560, 120); ctx.lineTo(1100, 150);
                ctx.lineTo(1080, 1100); ctx.lineTo(520, 1070); ctx.closePath(); ctx.fill();
                ctx.fillStyle = '#20206a';
                for (let y = 220; y < 1000; y += 60) { ctx.fillRect(600, y, 380, 12); }
                const blob = await new Promise((r) => photo.toBlob(r, 'image/jpeg', 0.92));
                const dt = new DataTransfer();
                dt.items.add(new File([blob], 'photo.jpg', {type: 'image/jpeg'}));
                input.files = dt.files;
                input.dispatchEvent(new Event('change', {bubbles: true}));

                await until(() => document.querySelector('.o_ksw_scanner_editor canvas'), 'corner editor');
                (await until(() => button('Use This Page'), '"Use This Page"')).click();
                await until(() => document.querySelector('.o_ksw_scanner_page img'), 'page thumbnail');
                (await until(() => button('Upload Signed Copy'), '"Upload Signed Copy"')).click();
                await until(() => !document.querySelector('.o_ksw_scanner'), 'dialog to close');
                console.log('test successful');
            })();
        """ % {'id': inspection.id}, login='admin', timeout=120)

        inspection.invalidate_recordset()
        scan = inspection.signed_scan_ids
        self.assertEqual(scan.mimetype, 'application/pdf')
        box = re.search(rb'/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)', scan.raw)
        self.assertTrue(box, 'no page in the PDF')
        width, height = float(box.group(1)), float(box.group(2))
        self.assertGreater(height, width * 1.3, 'the sheet was not detected: page is %sx%s' % (width, height))
