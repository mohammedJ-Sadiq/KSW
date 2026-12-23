import json
from datetime import timedelta

from odoo import fields
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from odoo.addons.KSW_notifications.models.ksw_system_update import GRACE_MINUTES, PARAM


@tagged('post_install', '-at_install')
class TestSystemUpdateState(TransactionCase):

    def _bus_rows(self, action):
        self.env.cr.precommit.run()
        before = self.env['bus.bus'].sudo().search([]).ids
        action()
        self.env.cr.precommit.run()
        return self.env['bus.bus'].sudo().search([('id', 'not in', before)])

    def test_nothing_announced_yet(self):
        self.env['ir.config_parameter'].sudo().set_param(PARAM, False)
        self.assertEqual(self.env['ksw.system.update']._get_state(),
                         {'at': 0, 'until': False, 'expires': False})

    def test_start_then_finish(self):
        Update = self.env['ksw.system.update']
        now = fields.Datetime.now()
        started = Update._start(15)
        self.assertEqual(Update._get_state(), started)
        until = fields.Datetime.to_datetime(started['until'])
        self.assertAlmostEqual(until, now + timedelta(minutes=15), delta=timedelta(seconds=5))
        self.assertEqual(fields.Datetime.to_datetime(started['expires']),
                         until + timedelta(minutes=GRACE_MINUTES))
        finished = Update._finish()
        self.assertEqual(Update._get_state(), finished)
        self.assertFalse(finished['until'] or finished['expires'])
        self.assertGreater(finished['at'], started['at'])

    def test_a_state_written_by_another_process_is_seen(self):
        """The deploy script writes from a shell, which clears no other process's cache."""
        Update = self.env['ksw.system.update']
        Update._start(15)
        self.env['ir.config_parameter'].sudo().get_param(PARAM)     # cached here
        self.env.flush_all()
        self.env.cr.execute("UPDATE ir_config_parameter SET value = %s WHERE key = %s",
                            ['{"at": 99, "until": false, "expires": false}', PARAM])
        self.env.invalidate_all()       # what a new request starts with: no records, same ormcache
        self.assertEqual(Update._get_state()['at'], 99)

    def test_one_message_reaches_every_internal_user_and_no_portal_user(self):
        rows = self._bus_rows(lambda: self.env['ksw.system.update']._start(5))
        self.assertEqual(len(rows), 1)
        group = self.env.ref('base.group_user')
        self.assertEqual(json.loads(rows.channel)[1:], ['res.groups', group.id])
        self.assertEqual(json.loads(rows.message)['type'], 'ksw_system_update')
        internal = new_test_user(self.env, 'upd_internal', groups='base.group_user')
        portal = new_test_user(self.env, 'upd_portal', groups='base.group_portal')
        self.assertIn(group, internal.all_group_ids)
        self.assertNotIn(group, portal.all_group_ids)


@tagged('post_install', '-at_install')
class TestSystemUpdateBanner(HttpCase):
    """In a real browser (needs websocket-client: the project .venv)."""

    HELPERS = """
        const banners = () => [...document.querySelectorAll(".ksw_system_update")];
        const pause = (ms) => new Promise((r) => setTimeout(r, ms));
        const wait = async (test, what) => {
            for (let i = 0; i < 100; i++) {
                if (test()) { return; }
                await pause(100);
            }
            throw new Error("not found: " + what);
        };
        const check = (ok, what) => { if (!ok) { throw new Error(what); } };
        const apply = (s) => odoo.__WOWL_DEBUG__.root.env.services.ksw_system_update.apply(s);
        const at = (minutes) => luxon.DateTime.utc().plus({ minutes }).toFormat("yyyy-MM-dd HH:mm:ss",
            { numberingSystem: "latn" });
        const running = (stamp, m = 5) => ({ at: stamp, until: at(m), expires: at(m + 10) });
        const done = (stamp) => ({ at: stamp, until: false, expires: false });
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, 'upd_ui', groups='base.group_user', password='upd_ui_pass')
        cls.user.ksw_tour_done = True

    def _browse(self, script):
        self.browser_js('/odoo/notifications', """
            %s
            (async () => { %s; console.log("test successful"); })().catch((e) => console.error(e.message));
        """ % (self.HELPERS, script), "odoo.isReady === true", login='upd_ui')

    def test_signing_in_after_updates_shows_nothing(self):
        """The complaint: ten updates today, sign in tonight, ten banners."""
        Update = self.env['ksw.system.update']
        Update._start(15)
        last = Update._finish()['at']
        self._browse("""
            // What the bus replays to a returning user.
            for (let i = 10; i > 0; i--) { apply(running(%(at)s - i)); apply(done(%(at)s - i + 0.5)); }
            apply(done(%(at)s));
            await pause(500);
            check(banners().length === 0, "old notices shown: " + banners().length);
        """ % {'at': last})

    def test_signing_in_during_an_update_shows_one_until_it_ends(self):
        start = self.env['ksw.system.update']._start(15)['at']
        self._browse("""
            await wait(() => banners().length === 1, "banner at sign-in");
            apply(running(%(at)s));
            await pause(300);
            check(banners().length === 1, "same update shown twice");
            apply(running(%(at)s + 1, 30));
            await pause(300);
            check(banners().length === 1, "an extended update adds a second banner");
            apply(done(%(at)s + 2));
            await wait(() => banners().length === 1 && banners()[0].textContent.includes("finished"),
                "banner replaced by the finished message");
        """ % {'at': start})

    def test_a_page_left_open_catches_up_silently(self):
        """A sleeping laptop gets yesterday's start and finish on waking."""
        self.env['ir.config_parameter'].sudo().set_param(PARAM, False)
        self._browse("""
            apply({ at: 1, until: at(-60), expires: at(-50) });
            apply(done(2));
            await pause(500);
            check(banners().length === 0, "a past update was shown");
        """)

    def test_the_banner_closes_by_itself_if_nobody_finishes(self):
        self.env['ir.config_parameter'].sudo().set_param(PARAM, False)
        self._browse("""
            const soon = luxon.DateTime.utc().plus({ seconds: 3 }).toFormat("yyyy-MM-dd HH:mm:ss",
                { numberingSystem: "latn" });
            apply({ at: 1, until: soon, expires: soon });
            await wait(() => banners().length === 1, "banner");
            await wait(() => banners().length === 0, "banner closed at its end");
        """)
