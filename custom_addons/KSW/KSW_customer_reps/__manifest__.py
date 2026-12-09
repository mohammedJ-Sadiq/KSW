{
    'name': 'KSW Customer Reps from BAS',
    'version': '19.0.1.1.0',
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
""",
    'depends': ['KSW_commissions', 'sale'],
    'data': [
        'views/res_partner_views.xml',
    ],
    'post_init_hook': '_post_init_hook',
    'installable': True,
    'auto_install': False,
    'license': 'LGPL-3',
}
