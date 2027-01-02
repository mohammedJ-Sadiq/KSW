{
    'name': 'KSW Stock Movement',
    'version': '19.0.1.8.0',
    'author': 'Mohammed Albadr',
    'category': 'Inventory/Inventory',
    'summary': 'Stock reports that fit the page: Stock on Hand (what each stock '
               'holds, its value, what is not moving) and Stock Movement (every '
               'movement with opening, in, out and closing)',
    'description': """
The Odoo counterpart of the BAS Item Movement screen, read from Odoo's own
stock moves (Inventory > Reporting > Stock Movement):

* a selection screen first: warehouses or particular stock locations, items,
  item categories, partners, operation types and a period, done moves only or
  also those not yet validated;
* then an interactive grouped list (pivot and graph alongside) with one row per
  side of each movement that touches the chosen stocks, In / Out, and an
  opening-balance row per item and location, so grouping by item shows
  opening + in - out = closing;
* the list fits the page (the report kit, KSW_report_kit): a handful of
  columns of two lines each, the selection and the totals above it, and a
  click on a row opens it beside the list with the documents before and after
  it (order, transfer, invoice), each a link;
* a Balance column, the stock card's: what was left of the item in its stock
  after each movement, and under one item what was left at the end of the
  period;
* deliveries show whether their sale has been invoiced yet.

Stock on Hand (Inventory > Reporting > Stock on Hand, in the place of Odoo's
own Stock list):

* a selection screen first: which stocks, now or at the end of an earlier day,
  which items, and whether to list the stocks that ran out;
* then one row per item and stock: what is on hand, its value at the unit
  cost, the last movement and how long ago it was; reserved quantities and
  what is on its way in or out appear only when there are any;
* above the list, the figures of what is shown: items, quantity per unit,
  value, what has not moved for 90 days (the number of days is asked), stocks
  below zero. Each of the last three narrows the list to itself;
* a click on a row opens it beside the list: the same item in the other
  stocks, its last movements with what was left after each (each a link to
  its document), and the ways on: its movements in the Stock Movement report,
  the count of this stock, the item itself.

Depends on stock only, so it runs wherever Inventory does.
""",
    'depends': ['KSW_form_guide', 'KSW_report_kit', 'stock'],
    'assets': {
        'web.assets_backend': [
            'KSW_stock_movement/static/src/report/*',
        ],
    },
    'data': [
        'security/ir.model.access.csv',
        'views/stock_movement_line_views.xml',
        'wizard/stock_movement_wizard_views.xml',
        'views/stock_onhand_line_views.xml',
        'wizard/stock_onhand_wizard_views.xml',
    ],
    'uninstall_hook': 'uninstall_hook',
    'installable': True,
    'auto_install': False,
    'license': 'LGPL-3',
}
