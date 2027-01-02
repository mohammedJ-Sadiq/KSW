"""The item on one page, and the list of items read like a report.

Inventory ▸ Products opened on picture cards: eighteen to a screen, each
saying "Price 0.00 SAR, On hand 0.00", for a catalogue with one picture in
738 items. An item's own page was seven tabs, and none of them said where the
item is or what last happened to it (Dec 2026 review).

* The list (``views/item_views.xml``) is the report kit's: a handful of
  columns that fit the page, the figures above it, a row opened beside it.
* The page (``_get_view`` below) keeps every field Odoo and the other modules
  put on it, as sections of one page instead of tabs, under what a
  storekeeper comes for: how much there is, where, what moved last and what
  the item was last bought for.

Every figure is the Stock on Hand report's own
(``ksw.stock.onhand.wizard._rows_of``): the page, the list and the report
cannot say three different things of one stock.
"""
import re
from collections import defaultdict
from datetime import datetime, timedelta

from lxml import etree

from odoo import _, api, fields, models
from odoo.fields import Command, Domain
from odoo.tools import SQL, formatLang, split_every

from odoo.addons.KSW_stock_movement.wizard.stock_movement_wizard import scope_locations

from .purchase_link import _PURCHASED

#: In stock and neither in nor out for this long is "not moving": the Stock
#: on Hand screen's own default.
IDLE_DAYS = 90
#: How many lines each short list of the page shows.
RECENT = 5
#: Less than this is nothing: what float sums leave behind.
_NOTHING = 1e-6
#: Items read at once: a run of Stock on Hand has a row limit, and a list of
#: items is not a run anyone chose the size of.
_CHUNK = 400
_SPACE_BEFORE_CLOSING = re.compile(r'\s+([)\]»])')
_SPACE_AFTER_OPENING = re.compile(r'([(\[«])\s+')


class KswItemCard(models.AbstractModel):
    _name = 'ksw.item.card'
    _inherit = ['ksw.report.line.mixin']
    _description = 'Item Card'

    # ------------------------------------------------------------------
    # What the stock says of an item
    # ------------------------------------------------------------------
    @api.model
    def _stock_rows(self, products):
        """``{item id: its rows of Stock on Hand}``, as of now, in every stock
        of the user's companies. Read as superuser, like the report's own
        figures: what is on hand is not a secret inside the company (Odoo
        shows its own On Hand to every employee)."""
        rows = defaultdict(list)
        Report = self.env['ksw.stock.onhand.wizard'].sudo()
        for ids in split_every(_CHUNK, products.ids):
            for row in Report._rows_of(products.sudo().browse(ids), idle_days=IDLE_DAYS):
                rows[row['product_id']].append(row)
        return rows

    @api.model
    def _moved_ids(self, products):
        """Which of `products` were ever on a done movement, whether their
        stock is kept or not (a rental is delivered on a note too)."""
        if not products:
            return set()
        self.env['stock.move.line'].flush_model(['state', 'product_id'])
        self.env.cr.execute(SQL(
            "SELECT DISTINCT product_id FROM stock_move_line "
            "WHERE state = 'done' AND product_id = ANY(%s)", products.ids))
        return {product_id for product_id, in self.env.cr.fetchall()}

    @api.model
    def _summary_of(self, rows, moved):
        """What the rows of one item add up to."""
        qty = sum(row['qty'] for row in rows)
        if abs(qty) < _NOTHING:
            qty = 0.0
        value = sum(row['value'] for row in rows)
        dated = [row for row in rows if row.get('last_date')]
        # The item last moved where it moved last: one stock left untouched
        # does not make an item that sells every day "not moving".
        last = max(dated, key=lambda row: row['last_date']) if dated else {}
        return {
            'rows': rows,
            'qty': qty,
            'reserved': sum(row['reserved'] for row in rows),
            'incoming': sum(row['incoming'] for row in rows),
            'outgoing': sum(row['outgoing'] for row in rows),
            'value': value,
            'unit_cost': value / qty if qty else (rows[0]['unit_cost'] if rows else 0.0),
            'held': [row for row in rows if row['qty']],
            'last': last,
            'in_stock': qty > 0,
            'below_zero': any(row['qty'] < 0 for row in rows),
            'not_moving': bool(qty > 0 and last and last['idle_days'] >= IDLE_DAYS),
            'never_moved': not moved and not dated,
        }

    @api.model
    def _template_facts(self, templates):
        """``{item id: its summary}`` for a list of items, read in one go."""
        templates = templates.sudo().with_context(active_test=False)
        variants = templates.product_variant_ids
        rows = self._stock_rows(variants)
        moved = self._moved_ids(variants)
        facts = {}
        for template in templates:
            products = template.product_variant_ids
            facts[template.id] = self._summary_of(
                [row for product in products for row in rows.get(product.id, ())],
                any(product.id in moved for product in products))
        return facts

    # ------------------------------------------------------------------
    # Values as text
    # ------------------------------------------------------------------
    @api.model
    def _stock_label(self, row):
        """A stock by the name people call it: the warehouse, and the shelf
        when it is not the warehouse's own stock."""
        warehouse = self.env['stock.warehouse'].sudo().browse(row['warehouse_id'])
        if not warehouse:
            return self.env['stock.location'].sudo().browse(row['location_id']).display_name or ''
        return ' / '.join(
            self._tidy(part) for part in (warehouse.name, row['sublocation']) if part)

    @api.model
    def _tidy(self, name):
        """A name as typed, without the stray spaces: "Store (Tyres )" breaks
        its line before the bracket and leaves it alone on the next one."""
        name = ' '.join((name or '').split())
        return _SPACE_AFTER_OPENING.sub(r'\1', _SPACE_BEFORE_CLOSING.sub(r'\1', name))

    @api.model
    def _category_label(self, category):
        """The category's own name, without the path to it. The BAS classes
        carry both languages in one name ("Tyres - الكفرات"): the reader's is
        enough."""
        name = category.sudo().name or ''
        parts = [part.strip() for part in name.split(' - ')]
        if len(parts) == 2 and all(parts):
            arabic = [any('\u0600' <= char <= '\u06ff' for char in part) for part in parts]
            if arabic[0] != arabic[1]:
                wanted = (self.env.lang or '').startswith('ar')
                return parts[arabic.index(wanted)]
        return name

    @api.model
    def _category_path(self, category):
        """The category with the way to it, each step in the reader's
        language: "Stock Items / Tyres"."""
        steps = []
        while category:
            steps.append(self._category_label(category))
            category = category.sudo().parent_id
        return ' / '.join(reversed(steps))

    @api.model
    def _named(self, text):
        """A name inside a line of another language, kept in one piece and
        in its own direction: an Arabic store followed by a comma and a
        figure is otherwise drawn with its brackets and the figure on the
        wrong side."""
        return '\u2068%s\u2069' % text if text else ''

    @api.model
    def _facts(self, *parts):
        """The facts of a line under a document, joined. A short one (a date,
        "left 2.00") is never broken over two lines; a name may be, and when
        the line is too long for its card it is the name that gives way."""
        return ' · '.join(
            part if part.startswith('\u2068') else part.replace(' ', '\u00a0')
            for part in parts if part)

    @api.model
    def _operation_labels(self):
        Line = self.env['ksw.stock.onhand.line']
        return dict(Line._fields['last_operation']._description_selection(self.env))

    @api.model
    def _last_operation(self, last):
        if not last:
            return ''
        Line = self.env['ksw.stock.onhand.line']
        return self._operation_labels().get(last.get('last_operation')) or dict(
            Line._fields['last_kind']._description_selection(self.env)).get(last.get('last_kind'), '')

    @api.model
    def _qty_text(self, qty, uom, signed=False):
        text = formatLang(self.env, abs(qty) if signed else qty, dp='Product Unit')
        if signed:
            text = self._isolated('%s%s' % ('+' if qty >= 0 else '-', text))
        elif qty < 0:
            text = self._isolated(text)
        return ('%s %s' % (text, uom.sudo().name or '')).strip()

    @api.model
    def _money(self, amount, currency=None):
        return formatLang(self.env, amount, currency_obj=currency or self.env.company.currency_id)

    @api.model
    def _days_ago(self, last):
        days = last.get('idle_days', 0)
        return _('%s days ago', self._number(days, digits=0)) if days > 1 else ''

    # ------------------------------------------------------------------
    # The item's page and its opened row, from one reading
    # ------------------------------------------------------------------
    @api.model
    def _can_show_movements(self):
        return self.env['ksw.stock.movement.wizard'].has_access('create')

    @api.model
    def _card(self, record, products):
        """Everything said of one item (`record`, an item or one variant of
        it; `products`, the variants it stands for)."""
        item = record.sudo()
        rows = [row for item_rows in self._stock_rows(products).values() for row in item_rows]
        summary = self._summary_of(rows, bool(self._moved_ids(products)))
        storable = any(products.sudo().mapped('is_storable'))
        moved = not summary['never_moved']
        can_move = moved and self._can_show_movements()
        purchases = self._purchases_block(products)

        lists = []
        if storable:
            lists.append(self._where_block(summary, item, can_move, len(products) > 1))
        if moved:
            # In more than one stock, a line says which one it is of: "left
            # 2" beside 6 on hand would otherwise read as a mistake.
            lists.append(self._movements_block(
                products, item.uom_id, can_move, len({row['location_id'] for row in rows}) > 1))
        if purchases:
            lists.append(purchases)
        return {
            'summary': summary,
            'storable': storable,
            'can_move': can_move,
            'chip': self._chip(item, summary, storable),
            'figures': self._figures(item, summary, storable, purchases),
            'lists': lists,
        }

    @api.model
    def _chip(self, item, summary, storable):
        if not item.active:
            return {'text': _('Archived'), 'tone': 'muted'}
        if summary['below_zero']:
            return {'text': _('Below zero'), 'tone': 'bad'}
        if summary['not_moving']:
            return {'text': _('Not moving'), 'tone': 'warn'}
        if summary['in_stock']:
            return {'text': _('In stock'), 'tone': 'ok'}
        if summary['never_moved']:
            return {'text': _('Never moved'), 'tone': 'muted'}
        if storable:
            return {'text': _('Ran out'), 'tone': 'muted'}
        return False

    @api.model
    def _figures(self, item, summary, storable, purchases):
        """The figures at the head of the item's page."""
        uom, last = item.uom_id, summary['last']
        held = [row for row in summary['held'] if row['qty'] > 0]
        cost = summary['unit_cost'] or item.standard_price
        per_unit = ' / '.join(part for part in (self._money(cost), uom.name) if part)
        figures = []
        if storable:
            where = self._stock_label(held[0]) if len(held) == 1 else _(
                'in %s stocks', self._number(len(held), digits=0)) if held else ''
            figures.append(self._figure(
                'on_hand', _('On Hand'),
                [{'text': self._number(summary['qty']), 'unit': uom.name or ''}] if summary['qty'] else [],
                note=where, tone='bad' if summary['qty'] < 0 else ''))
            if summary['reserved']:
                figures.append(self._figure(
                    'free', _('Free to Use'),
                    [{'text': self._number(summary['qty'] - summary['reserved']), 'unit': uom.name or ''}],
                    note=_('%s reserved', self._number(summary['reserved']))))
            for key, label in (('incoming', _('Coming In')), ('outgoing', _('Going Out'))):
                if summary[key]:
                    figures.append(self._figure(
                        key, label, [{'text': self._number(summary[key]), 'unit': uom.name or ''}],
                        note=_('not validated yet')))
        if summary['value']:
            figures.append(self._figure(
                'value', _('Stock Value'), [{'text': self._money(summary['value'])}], note=per_unit))
        elif cost:
            figures.append(self._figure('cost', _('Unit Cost'), [{'text': self._money(cost)}],
                                        note='/ %s' % uom.name if uom else ''))
        if last or storable:
            figures.append(self._figure(
                'last', _('Last Movement'),
                [{'text': self._day(last['last_date'])}] if last else [],
                note=' · '.join(part for part in (self._last_operation(last), self._days_ago(last)) if part)
                if last else '',
                tone='warn' if summary['not_moving'] else ''))
        if purchases and purchases.get('latest'):
            figures.append(self._figure(
                'bought', _('Last Bought At'), [{'text': purchases['latest']['price']}],
                note=purchases['latest']['note']))
        return figures

    @api.model
    def _where_block(self, summary, item, can_move, several):
        """Each stock that holds the item, or expects it: a way into its
        movements there."""
        uom = item.uom_id
        rows = summary['rows']
        shown = sorted(
            (row for row in rows if row['qty'] or row['incoming'] or row['outgoing']),
            key=lambda row: -row['qty'])
        Product = self.env['product.product'].sudo().with_context(active_test=False)
        lines = []
        for row in shown:
            notes = []
            if row['reserved']:
                notes.append(_('reserved %s', self._qty_text(row['reserved'], uom)))
            if row['incoming']:
                notes.append(_('coming in %s', self._qty_text(row['incoming'], uom)))
            if row['outgoing']:
                notes.append(_('going out %s', self._qty_text(row['outgoing'], uom)))
            if row.get('last_date'):
                notes.append(', '.join(part for part in (
                    _('last moved %s', self._day(row['last_date'])), self._days_ago(row)) if part))
            name = self._stock_label(row)
            if several:
                name = '%s · %s' % (name, Product.browse(row['product_id']).display_name)
            lines.append({
                'key': 'stock-%s-%s' % (row['location_id'], row['product_id']),
                'name': name,
                'method': 'ksw_item_movements' if can_move else False,
                'args': [row['location_id']],
                'value': self._qty_text(row['qty'], uom),
                'note': ' · '.join(notes),
                'tone': 'bad' if row['qty'] < 0 else 'warn' if row['idle'] else '',
            })
        ran_out = len(rows) - len(shown)
        return {
            'key': 'where',
            'title': _('Where It Is'),
            'lines': lines,
            'more': _('It ran out in %s other stocks', self._number(ran_out, digits=0))
            if ran_out and lines else '',
            'empty': _('None in any stock: it ran out in %s stocks.', self._number(ran_out, digits=0))
            if ran_out else _('None in any stock.'),
        }

    @api.model
    def _movements_block(self, products, uom, can_move, several):
        """The last movements of the item in any stock, newest first: the
        document (a link for whoever may open it), what moved, and what that
        stock held after it."""
        su = self.sudo().env
        Movement = su['ksw.stock.movement.wizard']
        scope = scope_locations(su, su['stock.warehouse'], su['stock.location'])
        block = {'key': 'movements', 'title': _('Last Movements'), 'lines': [],
                 'more': '', 'empty': _('Nothing moved in a stock yet.')}
        if not scope:
            return block
        # Only the last few are read; the balance after each is still counted
        # over the item's whole history (a water item has tens of thousands).
        su['stock.move.line'].flush_model([
            'state', 'date', 'product_id', 'location_id', 'location_dest_id'])
        self.env.cr.execute(SQL(
            """
            WITH event AS (
                SELECT id, date FROM stock_move_line
                 WHERE state = 'done' AND product_id = ANY(%(products)s)
                   AND location_dest_id = ANY(%(scope)s)
                UNION ALL
                SELECT id, date FROM stock_move_line
                 WHERE state = 'done' AND product_id = ANY(%(products)s)
                   AND location_id = ANY(%(scope)s)
            )
            SELECT (SELECT COUNT(*) FROM event),
                   (SELECT date FROM event ORDER BY date DESC, id DESC OFFSET %(skip)s LIMIT 1)
            """, products=products.ids, scope=scope.ids, skip=RECENT - 1))
        count, since = self.env.cr.fetchone()
        if not count:
            return block
        after, _last = Movement._running_balances(
            scope, products.ids, since or datetime(1900, 1, 1), datetime.now() + timedelta(days=1))
        recent = list(after)[-RECENT:][::-1]
        lines = {line.id: line for line in su['stock.move.line'].browse(
            [line_id for line_id, _location in recent])}
        labels = self._operation_labels()
        stocks = {}
        for line_id, location_id in recent:
            line = lines[line_id]
            move, picking = line.move_id, line.picking_id
            qty = line.quantity_product_uom
            if line.location_dest_id.id != location_id:
                qty = -qty
            if location_id not in stocks:
                location = su['stock.location'].browse(location_id)
                stocks[location_id] = self._stock_label({
                    'warehouse_id': location.warehouse_id.id, 'location_id': location_id,
                    'sublocation': su['ksw.stock.onhand.wizard']._sublocation(location)})
            balance = after[line_id, location_id]
            operation = labels.get(Movement._operation(move, line.location_id, line.location_dest_id), '')
            block['lines'].append({
                'key': 'move-%s-%s' % (line_id, location_id),
                'name': move.reference or picking.name or operation,
                'action': self._open_action(picking) if picking else False,
                'value': self._qty_text(qty, uom, signed=True),
                'note': self._facts(
                    self._day(line.date), operation,
                    self._named(stocks[location_id]) if several else '',
                    _('left %s', self._isolated(formatLang(self.env, balance, dp='Product Unit'))),
                ),
                'tone': 'bad' if balance < 0 else '',
            })
        earlier = count - len(recent)
        if can_move:
            block['link'] = {'label': _('All Movements'), 'method': 'ksw_item_movements'}
        if earlier > 0:
            block['more'] = _('And %s earlier', self._number(earlier, digits=0))
            if can_move:
                block['more_entry'] = {'method': 'ksw_item_movements'}
        return block

    @api.model
    def _purchases_block(self, products):
        """What the item was last bought for: BAS purchases linked to it and
        Odoo's own orders. Only for whoever may read purchases at all."""
        History = self.env['ksw.product.purchase.history']
        if not History.has_access('read'):
            return None
        domain = [('product_id', 'in', products.ids), ('kind', 'in', _PURCHASED)]
        records = History.search(domain, limit=RECENT)
        count = History.search_count(domain)
        kinds = dict(History._fields['kind']._description_selection(self.env))
        lines = []
        for record in records:
            uom = record.product_id.sudo().uom_id
            vendor = self._named(record.sudo().partner_id.display_name)
            price = self._money(record.unit_price, record.currency_id) if record.unit_price else \
                self._money(record.amount, record.currency_id)
            lines.append({
                'key': 'buy-%s' % record.id,
                'name': record.document or kinds.get(record.kind, ''),
                'action': self._open_action(record.order_id or record.move_id),
                'value': price,
                'note': self._facts(
                    self._day(record.date), vendor,
                    self._qty_text(record.quantity, uom) if record.quantity else ''),
                'vendor': vendor,
                'day': self._day(record.date),
            })
        block = {
            'key': 'purchases',
            'title': _('Last Purchases'),
            'lines': lines,
            'more': '',
            'empty': _('No purchase of this item is recorded.'),
            'latest': {
                'price': lines[0]['value'],
                'note': ' · '.join(part for part in (lines[0]['day'], lines[0]['vendor']) if part),
            } if lines else False,
        }
        if lines:
            block['link'] = {'label': _('Purchase History'), 'method': 'action_view_po'}
        if count > len(lines):
            block['more'] = _('And %s earlier', self._number(count - len(lines), digits=0))
            block['more_entry'] = {'method': 'action_view_po'}
        return block

    @api.model
    def _overview(self, record, products):
        """The head of the item's page (the ``ksw_item_overview`` widget)."""
        card = self._card(record, products)
        return {
            'chip': card['chip'],
            'figures': card['figures'],
            'lists': card['lists'],
            'movements': card['can_move'],
        }

    @api.model
    def _peek(self, record, products):
        """The item opened beside the list of items."""
        card = self._card(record, products)
        item, summary = record.sudo(), card['summary']
        uom, last = item.uom_id, summary['last']
        cost = summary['unit_cost'] or item.standard_price
        fact, qty = self._fact, lambda value: self._qty_text(value, uom) if value else ''  # noqa: E731
        sections = []
        if card['storable']:
            sections.append({'title': _('Stock'), 'facts': [
                fact(_('On Hand'), self._qty_text(summary['qty'], uom)),
                fact(_('Reserved'), qty(summary['reserved'])),
                fact(_('Free to Use'),
                     self._qty_text(summary['qty'] - summary['reserved'], uom) if summary['reserved'] else ''),
                fact(_('Coming In'), qty(summary['incoming'])),
                fact(_('Going Out'), qty(summary['outgoing'])),
            ]})
        sections.append({'title': _('Value'), 'facts': [
            fact(_('Unit Cost'), self._money(cost) if cost else ''),
            fact(_('Stock Value'), self._money(summary['value']) if summary['value'] else ''),
            fact(_('Sales Price'), self._money(item.list_price, item.currency_id)
                 if item.sale_ok and item.list_price else ''),
        ]})
        sections.append({'title': _('About'), 'facts': [
            fact(_('Item Category'), self._category_path(item.categ_id), 'categ_id', item.categ_id),
            fact(_('Unit'), uom.name),
            fact(_('Barcode'), item.barcode),
            fact(_('Last Movement'), ' · '.join(part for part in (
                self._day(last['last_date']), self._last_operation(last), self._days_ago(last)) if part)
                if last else ''),
        ]})
        actions = [{'key': 'open', 'label': _('Open Item'), 'method': 'action_ksw_open_item',
                    'primary': True}]
        if card['can_move']:
            actions.append({'key': 'movements', 'label': _('Movements'), 'method': 'ksw_item_movements'})
        if card['storable'] and self.env.user.has_group('stock.group_stock_user'):
            actions.append({'key': 'count', 'label': _('Count'), 'method': 'action_open_quants'})
        return {
            'id': record.id,
            'title': item.name or '',
            'kind': _('Item'),
            'chip': card['chip'],
            'date': ' · '.join(part for part in (
                item.default_code, self._category_label(item.categ_id)) if part),
            'open': False,
            'actions': actions,
            'flow': [],
            'sections': [
                dict(section, facts=[entry for entry in section['facts'] if entry['value']])
                for section in sections if any(entry['value'] for entry in section['facts'])],
            'lists': card['lists'],
            'siblings': [],
        }

    @api.model
    def _movements_action(self, products, location_id=False):
        """The item's movements in the Stock Movement report, with the
        balance they started from: a year back, further when the last
        movement is older. In one stock, or in each stock under its name."""
        rows = [row for item_rows in self._stock_rows(products).values() for row in item_rows]
        if location_id:
            rows = [row for row in rows if row['location_id'] == location_id]
        Movement = self.env['ksw.stock.movement.wizard']
        date_to = Movement._report_today()
        date_from = date_to - timedelta(days=365)
        last = max((row['last_date'] for row in rows if row.get('last_date')), default=False)
        if last and last < date_from:
            date_from = last
        one_stock = location_id or len({row['location_id'] for row in rows}) < 2
        movement = Movement.create({
            'period': 'custom',
            'date_from': date_from,
            'date_to': date_to,
            'location_ids': [Command.set([location_id])] if location_id else False,
            'product_ids': [Command.set(products.ids)],
            'layout': 'flat' if one_stock else 'expanded',
            'group_by': 'none' if one_stock else 'location',
            'group_by_2': 'none',
            'show_opening': True,
        })
        return movement.action_show()

    # ------------------------------------------------------------------
    # The page: sections, not tabs
    # ------------------------------------------------------------------
    @api.model
    def _one_page(self, arch):
        """Turn the item form's tabs into one page.

        General Information stays open under the item's figures; every other
        tab (Odoo's and any a module adds) becomes a section of the same page
        that opens in place, so nothing is hidden behind a tab and nothing
        Odoo put on the form is lost. Done on the combined view: the modules
        that extend the form by its tabs keep working (pitfall 373).
        """
        for notebook in arch.xpath("//sheet/notebook[page[@name='general_information']]"):
            box = etree.Element('div', {'class': 'o_ksw_item_sections'})
            if notebook.get('invisible'):
                box.set('invisible', notebook.get('invisible'))
            for page in list(notebook.iterchildren('page')):
                name = page.get('name') or ''
                lead = name == 'general_information'
                section = etree.SubElement(box, 'div' if lead else 'details', {
                    'class': 'o_ksw_card o_ksw_item_section', 'name': name})
                for attribute in ('invisible', 'groups'):
                    if page.get(attribute):
                        section.set(attribute, page.get(attribute))
                title = etree.SubElement(section, 'div' if lead else 'summary', {'class': 'o_ksw_card_title'})
                title.text = page.get('string') or ''
                for child in list(page):
                    section.append(child)
            overview = etree.Element('widget', {'name': 'ksw_item_overview', 'invisible': 'not id'})
            # Read by the widget: a saved change is a reason to ask again.
            stamp = etree.Element('field', {'name': 'write_date', 'invisible': '1'})
            parent = notebook.getparent()
            parent.replace(notebook, box)
            box.addprevious(overview)
            box.addprevious(stamp)
        return arch


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    # What the list of items shows of each: read from Stock on Hand when the
    # list is, never kept (a stored copy would be a second stock to keep
    # right). On Hand and Last Movement still sort: _order_field_to_sql.
    x_ksw_on_hand = fields.Float(
        string='On Hand', digits='Product Unit', compute='_compute_ksw_stock',
        help='What every stock holds of the item, added up.')
    x_ksw_value = fields.Float(
        string='Stock Value', digits=(16, 2), compute='_compute_ksw_stock',
        help='On hand at the unit cost, as Odoo values the stock.')
    x_ksw_unit_cost = fields.Float(
        string='Unit Cost', digits=(16, 2), compute='_compute_ksw_stock')
    x_ksw_where = fields.Char(
        string='Stock', compute='_compute_ksw_stock',
        help='The stock that holds the item, or how many do.')
    x_ksw_last_date = fields.Date(string='Last Movement', compute='_compute_ksw_stock')
    x_ksw_last_operation = fields.Char(string='Last Operation', compute='_compute_ksw_stock')
    x_ksw_idle_days = fields.Integer(string='Days Since', compute='_compute_ksw_stock')
    x_ksw_in_stock = fields.Boolean(
        string='In Stock', compute='_compute_ksw_stock', search='_search_ksw_in_stock')
    x_ksw_not_moving = fields.Boolean(
        string='Not Moving', compute='_compute_ksw_stock', search='_search_ksw_not_moving',
        help='In stock, and neither in nor out for 90 days or more.')
    x_ksw_below_zero = fields.Boolean(
        string='Below Zero', compute='_compute_ksw_stock', search='_search_ksw_below_zero',
        help='A stock went below zero: more went out than came in.')
    x_ksw_never_moved = fields.Boolean(
        string='Never Moved', compute='_compute_ksw_stock', search='_search_ksw_never_moved',
        help='No stock movement of the item was ever validated.')
    x_ksw_category = fields.Char(string='Category', compute='_compute_ksw_category')

    @api.depends_context('allowed_company_ids')
    def _compute_ksw_stock(self):
        Card = self.env['ksw.item.card']
        facts = Card._template_facts(self.filtered('id'))
        nothing = Card._summary_of([], False)
        for template in self:
            fact = facts.get(template.id, nothing)
            held, last = fact['held'], fact['last']
            template.x_ksw_on_hand = fact['qty']
            template.x_ksw_value = fact['value']
            template.x_ksw_unit_cost = fact['unit_cost']
            template.x_ksw_where = Card._stock_label(held[0]) if len(held) == 1 else _(
                '%s stocks', len(held)) if held else False
            template.x_ksw_last_date = last.get('last_date') or False
            template.x_ksw_last_operation = Card._last_operation(last) or False
            template.x_ksw_idle_days = last.get('idle_days', 0)
            template.x_ksw_in_stock = fact['in_stock']
            template.x_ksw_not_moving = fact['not_moving']
            template.x_ksw_below_zero = fact['below_zero']
            template.x_ksw_never_moved = fact['never_moved'] and bool(template.id)

    @api.depends('categ_id')
    @api.depends_context('lang')
    def _compute_ksw_category(self):
        Card = self.env['ksw.item.card']
        for template in self:
            template.x_ksw_category = Card._category_label(template.categ_id) or False

    def _order_field_to_sql(self, alias, field_name, direction, nulls, query):
        """The list sorts by what it shows of the stock, though none of it
        is kept on the item: the database counts it for the order. That is
        also what makes these columns sortable on the screen (Odoo asks this
        method whether a field can be ordered by).

        Items that never moved come last either way: "never" is not the
        oldest date."""
        if field_name not in ('x_ksw_last_date', 'x_ksw_on_hand'):
            return super()._order_field_to_sql(alias, field_name, direction, nulls, query)
        su = self.sudo().env
        scope = scope_locations(su, su['stock.warehouse'], su['stock.location']).ids
        item = SQL.identifier(alias)
        # The planner prices a count per item in the millions and compiles
        # the query for it: 300 ms of compiling for 20 ms of work, on every
        # page of the list. Off for this request only.
        self.env.cr.execute(SQL("SET LOCAL jit = off"))
        if field_name == 'x_ksw_last_date':
            term = SQL(
                """(SELECT MAX(line.date)
                      FROM stock_move_line line
                      JOIN product_product variant ON variant.id = line.product_id
                     WHERE variant.product_tmpl_id = %(item)s.id AND %(item)s.is_storable
                       AND line.state = 'done'
                       AND (line.location_id = ANY(%(scope)s) OR line.location_dest_id = ANY(%(scope)s)))""",
                item=item, scope=scope)
        else:
            term = SQL(
                """(SELECT COALESCE(SUM(quant.quantity), 0)
                      FROM stock_quant quant
                      JOIN product_product variant ON variant.id = quant.product_id
                     WHERE variant.product_tmpl_id = %(item)s.id AND %(item)s.is_storable
                       AND quant.location_id = ANY(%(scope)s))""",
                item=item, scope=scope)
        return SQL("%s %s NULLS LAST", term, direction)

    def _search_ksw_flag(self, flag, operator, value):
        """The items the figure is true of. Odoo hands a tick box over as
        ``in`` / ``not in`` (gotcha 24): any other operator is not ours."""
        if operator in ('in', 'not in'):
            wanted = (operator == 'in') == any(value)
        elif operator in ('=', '!='):
            wanted = (operator == '=') == bool(value)
        else:
            return NotImplemented
        everything = self.sudo().with_context(active_test=False).search([])
        facts = self.env['ksw.item.card']._template_facts(everything)
        ids = [template_id for template_id, fact in facts.items() if fact[flag]]
        return [('id', 'in' if wanted else 'not in', ids)]

    def _search_ksw_in_stock(self, operator, value):
        return self._search_ksw_flag('in_stock', operator, value)

    def _search_ksw_not_moving(self, operator, value):
        return self._search_ksw_flag('not_moving', operator, value)

    def _search_ksw_below_zero(self, operator, value):
        return self._search_ksw_flag('below_zero', operator, value)

    def _search_ksw_never_moved(self, operator, value):
        return self._search_ksw_flag('never_moved', operator, value)

    # ------------------------------------------------------------------
    # The figures above the list
    # ------------------------------------------------------------------
    @api.model
    def ksw_summary(self, domain):
        """The figures of the items the list currently shows."""
        Card = self.env['ksw.item.card']
        templates = self.search(Domain(domain or []))
        facts = list(Card._template_facts(templates).values())
        integer = lambda value: Card._number(value, digits=0)  # noqa: E731
        count = lambda flag: sum(1 for fact in facts if fact[flag])  # noqa: E731
        in_stock, never, below = count('in_stock'), count('never_moved'), count('below_zero')
        stocks = {row['location_id'] for fact in facts for row in fact['held'] if row['qty'] > 0}
        value = sum(fact['value'] for fact in facts)
        idle = [fact for fact in facts if fact['not_moving']]
        idle_value = sum(fact['value'] for fact in idle)
        figures = [
            Card._figure('items', _('Items'), [{'text': integer(len(templates))}] if templates else []),
            Card._figure(
                'in_stock', _('In Stock'), [{'text': integer(in_stock)}] if in_stock else [],
                note=_('in %s stocks', integer(len(stocks))) if stocks else '', search='f_in_stock'),
            Card._figure('value', _('Stock Value'), [{'text': Card._money(value)}] if value else [],
                         optional=True),
            Card._figure(
                'idle', _('Not Moving'),
                [{'text': Card._money(idle_value) if idle_value else integer(len(idle))}] if idle else [],
                note=_('%(count)s items, %(days)s days or more', count=integer(len(idle)),
                       days=integer(IDLE_DAYS)) if idle else '',
                title=_('In stock, and neither in nor out for %s days or more', integer(IDLE_DAYS)),
                search='f_not_moving', tone='warn', optional=True),
            Card._figure(
                'below', _('Below Zero'), [{'text': integer(below)}] if below else [],
                note=_('more went out than came in') if below else '',
                search='f_below_zero', tone='bad', optional=True),
            Card._figure(
                'never', _('Never Moved'), [{'text': integer(never)}] if never else [],
                note=_('no stock movement yet') if never else '',
                search='f_never_moved', optional=True),
        ]
        return {'figures': figures, 'shortcuts': []}

    # ------------------------------------------------------------------
    # The item opened beside the list, and its own page
    # ------------------------------------------------------------------
    def _ksw_item_products(self):
        return self.sudo().with_context(active_test=False).product_variant_ids.sudo(False)

    def ksw_peek(self):
        self.ensure_one()
        return self.env['ksw.item.card']._peek(self, self._ksw_item_products())

    def ksw_item_overview(self):
        self.ensure_one()
        return self.env['ksw.item.card']._overview(self, self._ksw_item_products())

    def ksw_item_movements(self, location_id=False):
        self.ensure_one()
        return self.env['ksw.item.card']._movements_action(self._ksw_item_products(), location_id)

    def action_ksw_open_item(self):
        self.ensure_one()
        return self.env['ksw.item.card']._open_action(self)

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == 'form':
            self.env['ksw.item.card']._one_page(arch)
        return arch, view


class ProductProduct(models.Model):
    _inherit = 'product.product'

    def ksw_item_overview(self):
        self.ensure_one()
        return self.env['ksw.item.card']._overview(self, self)

    def ksw_item_movements(self, location_id=False):
        self.ensure_one()
        return self.env['ksw.item.card']._movements_action(self, location_id)

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == 'form':
            self.env['ksw.item.card']._one_page(arch)
        return arch, view
