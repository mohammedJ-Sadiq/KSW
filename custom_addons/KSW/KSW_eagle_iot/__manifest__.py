{
    'name': 'KSW Eagle IoT',
    'version': '19.0.2.5.0',
    'author': 'KSW - MURTAJA ALBASTI',
    'category': 'Operations/Fleet',
    'summary': 'Live map, assets, trip history, fuel and reports from the Eagle-IoT tracking API',
    'description': """
Eagle-IoT fleet tracking inside Odoo.

Reads the Eagle-IoT REST API (api.eagle-iot.com) and shows:

* Live map: every asset coloured by its real state, geofence overlay, sensors.
* Trip history: route replay for any asset and period, trip log, stops, CSV export.
* Inventory: assets, drivers, GPS devices, geofences, sites, categories, trailers, fuel types.
* Reports: reports generated on Eagle with their CSV/PDF downloads, and scheduled reports.
* CANBUS vehicles: diesel level, engine RPM and temperature, doors, kept as a history.
* Fuel: consumption, cost, CO2 and cost per km for any period.
* API capabilities: every endpoint used, with a live check.

The module only reads from Eagle. It never changes anything on the platform.
""",
    'depends': ['base_setup', 'web', 'mail'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/ir_cron.xml',
        'views/eagle_asset_views.xml',
        'views/eagle_master_views.xml',
        'views/eagle_report_views.xml',
        'views/eagle_day_views.xml',
        'views/eagle_engine_views.xml',
        'views/res_config_settings_views.xml',
        'views/menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'KSW_eagle_iot/static/src/**/*',
        ],
    },
    'external_dependencies': {'python': ['requests']},
    'application': True,
    'installable': True,
    'license': 'LGPL-3',
}
