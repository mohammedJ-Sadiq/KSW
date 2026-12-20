{
    'name': 'KSW - Mobile Layout',
    'version': '19.0.2.2.0',
    'author': 'Mohammed Albadr',
    'summary': 'Phone-only layout for the most-used KSW screens; desktop unchanged',
    'description': """
Phone layout rules (pattern taken from SAP Fiori / Oracle Redwood / Odoo Enterprise):

1. Lists you browse or approve open as cards on a phone. Each action gets an
   explicit list-then-kanban view order owned by THIS module, so desktop still
   opens the list and upgrading the owning module does not undo it.
2. Tables you type into keep only their priority columns on a phone: any list
   column with class="ksw_m_hide" is dropped below the small-screen breakpoint
   (static/src/js/list_renderer_patch.js). Header, cells and totals stay aligned.
3. Compact record header and readable long text, phone-width CSS only.
4. Every list has a Cards / Table button on a phone: cards for a handful of
   records, a pinned-header, pinned-name table for reviewing hundreds.
   Remembered per screen on the device (static/src/js/layout_toggle.js).
    """,
    'license': 'LGPL-3',
    'depends': [
        'web',
        'hr_holidays',
        'KSW_attendance_sheet',
        'KSW_annual_leave',
        'KSW_deduction',
        'KSW_commissions',
        'KSW_payroll',
        'KSW_leave_types',
        'hr_attendance',
        'KSW_water_delivery',
        'KSW_backend_theme',
    ],
    'data': [
        'security/ir.model.access.csv',
        'views/attendance_sheet_views.xml',
        'views/hr_leave_views.xml',
        'views/ksw_deduction_views.xml',
        'views/ksw_pay_batch_views.xml',
        'views/hr_attendance_views.xml',
        'views/ksw_commissions_views.xml',
        'views/ksw_payroll_views.xml',
        'views/hr_leave_allocation_views.xml',
        'views/water_delivery_views.xml',
        'views/phone_shell_views.xml',
        'data/push_arrivals.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'KSW_mobile_ui/static/src/js/list_renderer_patch.js',
            'KSW_mobile_ui/static/src/js/layout_toggle.js',
            'KSW_mobile_ui/static/src/scss/mobile.scss',
            'KSW_mobile_ui/static/src/xml/list_renderer_mobile.xml',
            'KSW_mobile_ui/static/src/shell/phone_standard.scss',
            'KSW_mobile_ui/static/src/shell/phone_records.scss',
            'KSW_mobile_ui/static/src/shell/tab_bar.js',
            'KSW_mobile_ui/static/src/shell/tab_bar.xml',
            'KSW_mobile_ui/static/src/shell/todo.js',
            'KSW_mobile_ui/static/src/shell/todo.xml',
            'KSW_mobile_ui/static/src/shell/my_requests.js',
            'KSW_mobile_ui/static/src/shell/my_requests.xml',
            'KSW_mobile_ui/static/src/shell/statusbar_patch.js',
            'KSW_mobile_ui/static/src/shell/statusbar_patch.xml',
            'KSW_mobile_ui/static/src/shell/me.js',
            'KSW_mobile_ui/static/src/shell/me.xml',
            'KSW_mobile_ui/static/src/shell/home_patch.js',
            'KSW_mobile_ui/static/src/shell/home_patch.xml',
            'KSW_mobile_ui/static/src/shell/shell.scss',
        ],
        'web.assets_tests': [
            'KSW_mobile_ui/static/tests/tours/*.js',
        ],
        # Odoo 19 loads the pivot and graph views lazily (web.assets_backend_lazy),
        # so a patch importing @web/views/pivot/pivot_model must ship in that
        # bundle. In web.assets_backend it never applied, and the module loader
        # logged a missing-dependency error on every page load.
        'web.assets_backend_lazy': [
            'KSW_mobile_ui/static/src/js/pivot_model_patch.js',
        ],
    },
    'installable': True,
    'auto_install': False,
    'application': False,
}
