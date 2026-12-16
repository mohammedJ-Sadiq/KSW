"""The KSW screen standard, checked on every KSW view (UI unification, 2026-12-11).

Since Dec 2026 every KSW module is on the standard, so any violation in any
KSW module fails. Until then only the modules already brought over failed and
the rest were logged; Time Off drifted off the standard in that gap.
"""
import re
from collections import defaultdict

from lxml import etree

from odoo.tests import TransactionCase, tagged

ARABIC = re.compile('[؀-ۿ]')
# Status symbols typed into labels: the standard uses icons, not emoji.
EMOJI = re.compile('[←-⇿⌀-⏿☀-➿\U0001F300-\U0001FAFF]')
SCREEN_TYPES = ('form', 'list', 'search', 'kanban')


@tagged('post_install', '-at_install')
class TestViewConventions(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        data = cls.env['ir.model.data'].search([
            ('model', '=', 'ir.ui.view'), ('module', '=like', 'KSW%')])
        views = cls.env['ir.ui.view'].browse(data.mapped('res_id')).exists()
        module_of = {d.res_id: d.module for d in data}
        cls.views = [(module_of[v.id], v) for v in views if v.type in SCREEN_TYPES]
        cls.pending_models = {
            f.model for f in cls.env['ir.model.fields'].search([
                ('name', '=', 'x_is_pending_my_action')])}

    def _violations(self):
        found = defaultdict(list)
        for module, view in self.views:
            try:
                arch = etree.fromstring(view.arch_db.encode())
            except etree.XMLSyntaxError:
                continue
            where = '%s (%s)' % (view.xml_id or view.name, view.type)
            for el in arch.iter():
                if not isinstance(el.tag, str):
                    continue
                text = ' '.join(filter(None, [el.text, el.get('string'), el.get('placeholder'),
                                              el.get('title'), el.get('help')]))
                if ARABIC.search(text):
                    found[module].append('%s: Arabic typed into the view (%r); it belongs in ar_001.po'
                                         % (where, text.strip()[:40]))
                if el.tag == 'button' and EMOJI.search(el.get('string') or ''):
                    found[module].append('%s: symbol in button label %r; use icon=' % (where, el.get('string')))
                # Discard leaves a dialog that edits something; Close a read-only one.
                if el.tag == 'button' and el.get('special') == 'cancel' \
                        and (el.get('string') or 'Discard') not in ('Discard', 'Close'):
                    found[module].append('%s: dialog exit labelled %r; the standard says Discard'
                                         % (where, el.get('string')))
                if el.get('style'):
                    found[module].append('%s: inline style=%r; use a kit class' % (where, el.get('style')[:30]))
            # Worklists: a model with a "who acts now" field gets the filter and a status badge.
            if view.model in self.pending_models and view.mode == 'primary' and not view.inherit_id:
                if view.type == 'search' and not arch.xpath(
                        "//filter[contains(@domain, 'x_is_pending_my_action')]"):
                    found[module].append('%s: no Waiting for Me filter' % where)
                if view.type == 'list' and not arch.xpath("//field[@widget='badge']"):
                    found[module].append('%s: status is not a badge' % where)
        return found

    def test_every_module_follows_the_standard(self):
        found = self._violations()
        self.assertFalse(found, 'Off the KSW screen standard:\n%s' % '\n'.join(
            '%s: %s' % (m, v) for m, items in sorted(found.items()) for v in items))

    def test_every_record_has_a_title(self):
        """A record without a title shows "ksw.payroll.finding,35812" as its page heading,
        breadcrumb, chatter link and picker entry (Odoo's fallback). Every KSW model
        needs a name field or a _compute_display_name."""
        untitled = []
        for model_name, Model in self.env.registry.items():
            if Model._abstract or Model._transient or not (Model._module or '').startswith('KSW'):
                continue
            if Model._rec_name and Model._rec_name in Model._fields:
                continue
            if any('_compute_display_name' in vars(cls) for cls in type(self.env[model_name]).__mro__
                   if cls.__module__.startswith('odoo.addons.')):
                continue
            untitled.append(model_name)
        self.assertFalse(untitled, 'Records with no title: %s' % ', '.join(sorted(untitled)))
