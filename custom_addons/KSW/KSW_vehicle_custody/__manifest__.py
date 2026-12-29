{
    'name': 'KSW Vehicle Custody (Vehicle Handover Form)',
    'version': '19.0.2.15.0',
    'summary': 'Vehicle handover form and vehicle inspection form: who answers for each vehicle, handed over at the workshop',
    'description': """
Vehicle Custody
===============
The vehicle handover form «نموذج تسليم واستلام المركبة» (was the paper HR-12)
and, apart, the vehicle inspection form «نموذج فحص المركبة».
Custody (عهدة) is who is personally responsible for a vehicle; it is not the
operating driver dispatch moves day to day.

One sequence for every kind (hand in, receive, driver change):
Supervisor (or the GM's decision) → Workshop confirms the handover →
[Vehicle Inspection Form: the workshop's findings, then Accounting's values;
always for an Isuzu, for another vehicle only when misuse is reported] →
Done: custody passes, HR updates logisti.sa and TAMM (and has a period
report). No HR step, no signature, no scan.
    """,
    'author': 'KSW',
    'category': 'Human Resources',
    'depends': ['hr', 'hr_holidays', 'mail', 'KSW_form_guide', 'KSW_fleet', 'KSW_workshop', 'KSW_fleet_allocation', 'KSW_documents'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/sequence.xml',
        'data/mail_activity_type.xml',
        'data/checklist.xml',
        'data/cron.xml',
        'report/report_vehicle_custody.xml',
        'views/ksw_vehicle_custody_views.xml',
        'views/ksw_vehicle_inspection_views.xml',
        'views/request_overview_views.xml',
        'views/integration_views.xml',
        'views/menus.xml',
        'views/document_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'KSW_vehicle_custody/static/src/custody_document/*',
            'KSW_vehicle_custody/static/src/document_scanner/*',
            'KSW_vehicle_custody/static/src/inspection_lines/*',
            'KSW_vehicle_custody/static/src/workshop_receipt/*',
        ],
    },
    'license': 'LGPL-3',
    'installable': True,
    'application': True,
}
