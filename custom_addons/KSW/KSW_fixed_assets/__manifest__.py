{
    'name': 'KSW Fixed Assets',
    'version': '19.0.1.0.0',
    'author': 'Mohammed Albadr',
    'category': 'Accounting',
    'summary': 'Fixed assets that read like SAP / Dynamics: net book value first, overview, roll-forward, guided depreciation run',
    'description': """
The OCA asset register shows "Depreciation Base", "Depreciated Value" and
"Residual Value" - the last one is what is still to depreciate, so a fully
depreciated asset kept at 1 SAR reads 0 and the book value is nowhere.

This module puts net book value first, the way SAP's Manage Fixed Assets,
Dynamics 365's fixed asset workspace and Odoo Enterprise do:

* Assets list and form: cost, accumulated depreciation, net book value,
  monthly charge, remaining months, end date, and a status that says
  "Fully depreciated (1 SAR)" instead of "Close".
* Fixed Assets Overview: totals, status, net book value by class, the IAS 16
  roll-forward (opening, additions, disposals, depreciation, closing) for any
  period, and posted vs planned depreciation by month.
* Run Depreciation (was "Compute Depreciation"): says what it posts and shows
  how many lines and how much before it does.
""",
    'depends': ['account_asset_management', 'KSW_bas_gl_import', 'KSW_accounting_ux'],
    'data': [
        'views/account_asset_views.xml',
        'views/asset_compute_views.xml',
        'views/overview_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'KSW_fixed_assets/static/src/overview/overview.js',
            'KSW_fixed_assets/static/src/overview/overview.xml',
            'KSW_fixed_assets/static/src/overview/overview.scss',
        ],
    },
    'installable': True,
    'license': 'LGPL-3',
}
