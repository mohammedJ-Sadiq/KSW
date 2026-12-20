"""Imitate the commission workbook (reconciled Mar, Aug, Sep, Oct 2026).

* Sales include cash invoices (001) and receipt vouchers that debit the
  customer (018/015): a stored older value of the setting is widened.
* The Company collector's list does not take "payment is target when
  nothing is due" — only the reps' do.
"""


def migrate(cr, version):
    cr.execute("""
        UPDATE ir_config_parameter SET value = '002,001,018,015'
         WHERE key = 'ksw_commissions.sc_sales_doc_types'
           AND value IN ('002', '002,001')
    """)
    cr.execute("""
        UPDATE ksw_bas_sales_rep SET x_target_from_payment = FALSE
         WHERE code = '1001'
    """)
