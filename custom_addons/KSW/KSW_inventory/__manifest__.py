{
    'name': 'KSW Inventory',
    'version': '19.0.1.5.0',
    'author': 'Mohammed Albadr',
    'category': 'Inventory/Inventory',
    'summary': 'BAS warehouses and item classes, perpetual stock valuation, stock issues to an account and cost centre',
    'description': """
Inventory set up the way BAS9 runs it, to the standard of SAP MM / Oracle
Inventory / Odoo Enterprise:

* Warehouses come from BAS (WSHOW, company 10): 21 warehouses and 5 showrooms,
  keyed by their BAS code. Create-only: after the seed Odoo is the master.
* Item classes mirror BAS's stock accounts: tyres 1206010003, desalination
  spare parts 1206010002, membranes 1206010001. Weighted average cost (BAS
  ICTYPE 6) and perpetual valuation, so a vendor bill posts Dr stock / Cr
  supplier like BAS 006.
* Stock Issue (صرف مخزون, BAS 101): one operation per warehouse. Posting at
  validation Dr issue account / Cr stock account. The issue account defaults
  from the item class and can be overridden per issue (BAS charges tyres to a
  driver's own 1207 account). A cost centre is required on every issue.
* Opening stock loads BAS's register (ITMW10/ITMS10) per warehouse at BAS unit
  cost without posting anything.
* BAS purchases linked to items: BAS records a stock purchase as an account
  and free text, so the vendor bills carried no product. A review screen
  suggests the item and quantity per bill line; a person confirms (or splits),
  and the product gets a Vendor Bills history. No stock moves are created.
* Products as a list, not cards: six columns that fit the page, the figures
  above them, an item opened beside the list. An item's own page is one page:
  what is on hand, where, the last movements and the last purchases, then the
  form's tabs as sections. Every figure is the Stock on Hand report's own.
""",
    'depends': ['KSW_form_guide', 'stock_account', 'purchase_stock', 'stock_analytic', 'KSW_bas_gl_import',
                'KSW_stock_movement'],
    'data': [
        'security/ir.model.access.csv',
        'data/stock_data.xml',
        'views/stock_views.xml',
        'views/transfer_views.xml',
        'wizard/bas_inventory_setup_views.xml',
        'views/purchase_link_views.xml',
        'views/item_views.xml',
        'views/menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'KSW_inventory/static/src/item/*',
        ],
    },
    'uninstall_hook': 'uninstall_hook',
    'installable': True,
    'auto_install': False,
    'license': 'LGPL-3',
}
