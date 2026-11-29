"""Flag the defaulted-accounts rep code (BAS "Sales manager", المتعثر).

The sheet's defaulted target used every No Commission code, which added the
projects department (عملاء قسم المشاريع) to a figure the workbook takes from
the "Sales manager" code alone.
"""


def migrate(cr, version):
    cr.execute("""
        UPDATE ksw_bas_sales_rep
           SET x_is_defaulted = TRUE
         WHERE COALESCE(is_house, FALSE)
           AND bas_name ~* 'sales\\s+manager'
    """)
