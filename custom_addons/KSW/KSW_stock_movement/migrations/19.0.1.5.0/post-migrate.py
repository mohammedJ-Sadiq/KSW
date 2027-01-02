"""A report already on someone's screen was taken before a row knew its
operation, its item code and whether its other end is one of our own stocks.
Fill them in, so an open report reads the same as one taken after the update.
(The rows are a snapshot that lives twelve hours; this only spares whoever has
one open from running it again.)"""


def migrate(cr, version):
    cr.execute("""
        UPDATE ksw_stock_movement_line l
           SET item_code = p.default_code
          FROM product_product p
         WHERE p.id = l.product_id AND l.item_code IS NULL AND p.default_code IS NOT NULL
    """)
    cr.execute("""
        UPDATE ksw_stock_movement_line l
           SET operation = CASE t.code WHEN 'incoming' THEN 'receipt'
                                       WHEN 'outgoing' THEN 'delivery'
                                       WHEN 'internal' THEN 'internal'
                                       ELSE 'other' END
          FROM stock_picking_type t
         WHERE t.id = l.picking_type_id AND l.operation IS NULL AND l.kind != 'opening'
    """)
    cr.execute("""
        UPDATE ksw_stock_movement_line l
           SET other_is_stock = (o.usage IN ('internal', 'transit'))
          FROM stock_location o
         WHERE o.id = l.other_location_id AND l.other_is_stock IS NULL
    """)
    # A selection made before the period shortcuts keeps its own dates.
    cr.execute("UPDATE ksw_stock_movement_wizard SET period = 'custom'")
