{
    'name': 'KSW Vehicle Custody: Spare Parts Deduction',
    'version': '19.0.1.0.0',
    'summary': 'The damage valued on a non-Isuzu vehicle inspection becomes a spare parts deduction',
    'description': """
Bridge between the vehicle inspection form and deductions (user, 2026-12-06):
when Accounting confirms the values of an inspection of a vehicle that is not
an Isuzu, a draft Spare Parts deduction is created for the driver who handed
the vehicle over, for Accounting Data Entry to review and submit. An Isuzu's
damage goes into the driver's leave clearance balance instead (no deduction).
    """,
    'author': 'KSW',
    'category': 'Human Resources',
    'depends': ['KSW_vehicle_custody', 'KSW_deduction'],
    'data': [
        'data/deduction_type.xml',
        'views/inspection_views.xml',
    ],
    'auto_install': True,
    'installable': True,
    'license': 'LGPL-3',
}
