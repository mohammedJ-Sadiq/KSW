{
    'name': 'KSW Vehicle Custody: Drivers Deposits (أمانات) in the Ledger',
    'version': '19.0.1.0.1',
    'summary': "An Isuzu's valued inspection moves the wear between the drivers' أمانات accounts",
    'description': """
Bridge between the vehicle inspection form and the ledger (user, 2026-12-06),
booked the way Accounting books an Isuzu check («تشييك») in BAS:
debit the driver handing the vehicle over (his أمانات, 2110…) with the total
value, credit the driver receiving it item by item. A vehicle going to or
coming from holding uses the pool account «تشييك سيارات متوقفه للبيع». Each
driver's balance is the wear that happened under him, and is closed at his
leave clearance. Posted in the KSWCO parallel-run ledger (journal AMN), from
the payroll ledger's start date.
    """,
    'author': 'KSW',
    'category': 'Accounting',
    'depends': ['KSW_vehicle_custody', 'KSW_employee_ledger'],
    'data': [
        'views/views.xml',
    ],
    'auto_install': True,
    'installable': True,
    'license': 'LGPL-3',
}
