{
    'name': "KSW Employee Personal Accounts (مديونية and أمانات)",
    'version': '19.0.1.2.0',
    'summary': "Each employee's «مديونية» (1207…) and drivers' «أمانات» (2110…) balances, mirrored from BAS",
    'description': """
Stage 1 of moving the employees' personal accounts into Odoo (user, 2026-12-06):
BAS is still the source. Every BAS journal line on a «مديونية» (1207…) or
«أمانات» (2110…) account is mirrored here, with each account's opening balance,
so the balances are known in Odoo: daily, and for one employee on demand (his
leave request reaching Accounting, Refresh Commissions, a payslip's Compute
Sheet). Nothing is posted to Odoo's general ledger in this stage, so nothing
is counted twice while Accounting keys the vouchers in BAS.
Stage 2 (one setting, when BAS stops): Odoo books these accounts itself.
    """,
    'author': 'KSW',
    'category': 'Accounting',
    'depends': ['KSW_payroll_ledger', 'KSW_payroll', 'hr_holidays'],
    'data': [
        'security/ir.model.access.csv',
        'security/scope_rules.xml',
        'data/cron.xml',
        'views/views.xml',
        'views/ksw_deduction_views.xml',
    ],
    'post_init_hook': '_post_init_hook',
    'installable': True,
    'license': 'LGPL-3',
}
