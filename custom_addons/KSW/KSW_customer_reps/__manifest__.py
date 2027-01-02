{
    'name': 'KSW Customer Reps from BAS',
    'version': '19.0.1.4.0',
    'author': 'Mohammed Albadr',
    'category': 'Sales',
    'summary': "Customer Salesperson and Collection Rep follow BAS's own assignment",
    'description': """
BAS assigns every customer account a salesperson (COD10.SELLER) and a
collector (COD10.SELLER2); the accountants' commission workbooks follow it
(Oct 2026: 397/399 salespersons, 248/248 collectors). This puts that
assignment on the Odoo contact: Salesperson (user_id) and Collection Rep
(x_collection_rep_id), through the rep-code mapping of KSW_commissions
(Sales & Collection > BAS Rep Codes). A code mapped to nobody, or marked
No Commission, leaves the field empty.

The fields follow BAS on every customer sync and every mapping change, until
someone sets one by hand on the contact; from then on BAS leaves that field
alone (same rule as the BAS payment terms). Ticking "from BAS" again hands it
back. Cash customers of the branches and till accounts never get a rep.

Orders and invoices of these customers take the salesperson from the
customer only: Odoo's fallback to the user creating the document (the desk
clerk) is switched off for them, so a cash sale has no salesperson and a
credit sale has the customer's.

Collection Target (Accounting > Reporting > Partner Reports, and Sales &
Collection): per collector and customer, the month's target, what has been
collected, what is left; the commission engine's figures, so it agrees with
the commission sheet and the accountants' workbook.

Sales Target (Sales > Reporting, and Sales & Collection): per salesperson,
the month's and the year's sales against the profile targets, without VAT
as in the commission summary; by month and by customer.
""",
    'depends': ['KSW_commissions', 'KSW_report_kit', 'sale'],
    'data': [
        'views/res_partner_views.xml',
        'views/collection_target_views.xml',
        'views/sales_target_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'KSW_customer_reps/static/src/collection_target/collection_target.js',
            'KSW_customer_reps/static/src/collection_target/collection_target.xml',
            'KSW_customer_reps/static/src/collection_target/collection_target.scss',
            'KSW_customer_reps/static/src/sales_target/sales_target.js',
            'KSW_customer_reps/static/src/sales_target/sales_target.xml',
            'KSW_customer_reps/static/src/sales_target/sales_target.scss',
        ],
    },
    'post_init_hook': '_post_init_hook',
    'installable': True,
    'auto_install': False,
    'license': 'LGPL-3',
}
