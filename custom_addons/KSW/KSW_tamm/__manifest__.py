{
    'name': 'KSW TAMM (Actual Driver)',
    'version': '19.0.1.0.0',
    'summary': 'Keeps the vehicle\'s actual driver in TAMM (Elm) in step with its custodian',
    'description': """
TAMM Actual Driver
==================
When a vehicle's custodian changes (HR-12, transfer, stopped vehicle...),
TAMM's actual driver (المستخدم الفعلي) must change too. Every custody change
queues one TAMM update for the vehicle:

* Hand in (custodian → nobody): the actual driver is removed in TAMM by the
  scheduler. No one has to act.
* New custodian: TAMM sends a one-time code (OTP) before it adds a driver,
  so a TAMM Operator presses "Send to TAMM" at the handover, then types the
  code. The step waits on their Home until it is done.

A newer custody change of the same vehicle replaces an update not yet done.
Connection details are in Settings ▸ TAMM.
    """,
    'author': 'KSW',
    'category': 'Human Resources',
    'depends': ['mail', 'KSW_fleet', 'KSW_vehicle_custody', 'KSW_backend_theme'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/sequence.xml',
        'data/cron.xml',
        'wizard/ksw_tamm_otp_wizard_views.xml',
        'views/ksw_tamm_request_views.xml',
        'views/ksw_fleet_vehicle_views.xml',
        'views/res_config_settings_views.xml',
        'views/menus.xml',
    ],
    'post_init_hook': '_post_init_hook',
    'license': 'LGPL-3',
    'installable': True,
}
