from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestLiveScannerUI(HttpCase):
    """Scan Signed Copy with the live camera, driven in real Chrome: the camera
    is a stream drawn from a canvas (a white sheet with lines of ink on a dark
    table). Nothing is clicked between opening the camera and the page
    appearing: the outline is found, holds still, and is captured by itself.
    Needs websocket-client (project .venv), else skipped."""

    def test_page_found_and_captured_by_itself(self):
        vehicle = self.env['ksw.fleet.vehicle'].create({'name': 'QA-LIVE-UI', 'vehicle_type': 'trailer'})
        inspection = self.env['ksw.vehicle.inspection'].create({'vehicle_id': vehicle.id, 'kind': 'misuse'})
        self.browser_js('/odoo?debug=1', """
            (async () => {
                const until = async (test, what, ms = 60000) => {
                    const end = Date.now() + ms;
                    while (Date.now() < end) {
                        const hit = test();
                        if (hit) { return hit; }
                        await new Promise((r) => setTimeout(r, 200));
                    }
                    throw new Error('timed out waiting for ' + what);
                };
                // The phone's camera: a canvas stream of a sheet on a table.
                const cam = document.createElement('canvas');
                cam.width = 1920; cam.height = 1080;
                const ctx = cam.getContext('2d');
                const paint = () => {
                    ctx.fillStyle = '#3a3a3a'; ctx.fillRect(0, 0, 1920, 1080);
                    ctx.fillStyle = '#f4f1ea';
                    ctx.beginPath(); ctx.moveTo(620, 90); ctx.lineTo(1290, 110);
                    ctx.lineTo(1270, 1000); ctx.lineTo(600, 980); ctx.closePath(); ctx.fill();
                    ctx.fillStyle = '#20206a';
                    for (let y = 180; y < 900; y += 50) { ctx.fillRect(680, y, 520, 10); }
                };
                paint();
                setInterval(paint, 100);
                const stream = cam.captureStream(15);
                navigator.mediaDevices.getUserMedia = async () => stream;

                const root = await until(() => odoo.__WOWL_DEBUG__ && odoo.__WOWL_DEBUG__.root, 'web client');
                root.env.services.action.doAction({
                    type: 'ir.actions.client', tag: 'ksw_vehicle_custody.document_scanner', target: 'new',
                    params: {res_model: 'ksw.vehicle.inspection', res_id: %(id)s, title: 'QA'},
                });
                const scan = await until(() => [...document.querySelectorAll('.o_ksw_scanner button')]
                    .find((b) => b.textContent.includes('Scan a Page')), 'Scan a Page');
                scan.click();
                await until(() => document.querySelector('.o_ksw_scanner_live:not(.d-none) video'), 'live view');
                // No click: the page count goes to 1 by itself.
                await until(() => (document.querySelector('.o_ksw_scanner_count') || {}).textContent?.trim().startsWith('1'),
                            'automatic capture');
                [...document.querySelectorAll('.o_ksw_scanner button')].find((b) => b.textContent.includes('Done')).click();
                await until(() => document.querySelector('.o_ksw_scanner_page img'), 'page thumbnail');
                [...document.querySelectorAll('.o_ksw_scanner button')]
                    .find((b) => b.textContent.includes('Upload Signed Copy') && !b.disabled).click();
                await until(() => !document.querySelector('.o_ksw_scanner'), 'dialog to close');
                console.log('test successful');
            })();
        """ % {'id': inspection.id}, login='admin', timeout=120)
        inspection.invalidate_recordset()
        self.assertEqual(inspection.signed_scan_ids.mimetype, 'application/pdf')
