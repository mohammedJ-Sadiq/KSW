from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestNotificationPageUI(HttpCase):
    """The page in a real browser (needs websocket-client: the project .venv)."""

    def test_the_bell_the_list_and_a_choice(self):
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Notif Ui', 'login': 'notif_ui', 'password': 'notif_ui_pass',
            'email': 'notif_ui@notif.test', 'ksw_tour_done': True,
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        record = self.env['res.partner'].create({'name': 'Ui Client'})
        kind = self.env['ksw.notification.type']._for_model('res.partner')
        self.env['ksw.notification.preference'].create(
            {'user_id': user.id, 'type_id': kind.id, 'email': 'off'})
        record.message_post(body='Please look', partner_ids=user.partner_id.ids, subtype_xmlid='mail.mt_comment')
        self.browser_js('/odoo/notifications', """
            const wait = async (test, what) => {
                for (let i = 0; i < 100; i++) {
                    const found = test();
                    if (found) { return found; }
                    await new Promise((r) => setTimeout(r, 100));
                }
                throw new Error("not found: " + what);
            };
            const byText = (sel, text) => [...document.querySelectorAll(sel)].find((e) => e.textContent.includes(text));
            (async () => {
                await wait(() => document.querySelector(".ksw_bell_count")?.textContent === "1", "bell count");
                await wait(() => byText(".ksw_notif_row.is_unread", "Ui Client"), "unread row");
                byText(".ksw_notif_head button", "Settings").click();
                const line = await wait(() => byText(".ksw_notif_kind", "%s"), "kind line");
                [...line.querySelectorAll(".btn-group button")][1].click();
                await wait(() => byText(".ksw_notif_kind", "%s").querySelectorAll(".btn-group button")[1]
                    .classList.contains("active"), "daily chosen");
                byText(".ksw_notif_head button", "Notifications").click();
                (await wait(() => document.querySelector(".ksw_notif_read"), "mark as read")).click();
                await wait(() => document.querySelector(".ksw_notif_empty"), "empty list");
                await wait(() => !document.querySelector(".ksw_bell_count"), "bell cleared");
                console.log("test successful");
            })().catch((e) => console.error(e.message));
        """ % (kind.name, kind.name), "odoo.isReady === true", login='notif_ui')
        self.env.invalidate_all()
        self.assertEqual(kind._resolve(user)[user.id], ('daily', 'mine'))
