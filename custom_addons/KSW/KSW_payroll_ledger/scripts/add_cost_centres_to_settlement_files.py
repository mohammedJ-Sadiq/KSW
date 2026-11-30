import base64, io, os, openpyxl
from collections import defaultdict
from copy import copy
from markupsafe import Markup
COMMIT = os.environ.get('KSW_COMMIT') == '1'
J = env['ksw.bas.journal']
pad = J._pad
total = 0
for st in env['ksw.pay.settlement'].sudo().search(
        [('state', '=', 'done'), ('posted_manually', '=', False),
         ('origin', '!=', 'baseline'), ('attachment_id', '!=', False)], order='id'):
    book = openpyxl.load_workbook(io.BytesIO(base64.b64decode(st.attachment_id.datas)))
    ws = book.active
    if (ws.cell(2, 10).value or '') == 'cost_Center2':
        print('done already', st.name); continue
    # The fresh rows, by their first eight columns, as build_workbook writes them.
    n = (st.journal_number or '').strip()
    fresh = openpyxl.load_workbook(io.BytesIO(J.build_workbook(
        st._bas_rows(), st.date, sheet_name='x', number=int(n) if n.isdigit() else n))).active
    pool = defaultdict(list)
    for r in fresh.iter_rows(min_row=3, values_only=True):
        pool[tuple(r[:8])].append(r)
    added = trucks = unmatched = 0
    head = ws.cell(2, 9)
    for col, key in ((10, 'cost_Center2'), (11, 'cost_Center3')):
        c = ws.cell(2, col, key)
        c.font, c.fill, c.alignment = copy(head.font), copy(head.fill), copy(head.alignment)
        ws.column_dimensions['JK'[col - 10]].width = 30
    for row in range(3, ws.max_row + 1):
        old = tuple(ws.cell(row, c).value for c in range(1, 10))
        if old[2] in (None, ''):
            continue
        twins = pool.get(old[:8])
        if not twins:
            unmatched += 1
            ws.cell(row, 10, '  '); ws.cell(row, 11, '  ')
            continue
        twin = twins.pop(0)
        if not (old[8] or '').strip() and (twin[8] or '').strip():
            ws.cell(row, 9, twin[8]); trucks += 1
        ws.cell(row, 10, twin[9] if len(twin) > 9 else '  ')
        ws.cell(row, 11, twin[10] if len(twin) > 10 else '  ')
        if len(twin) > 9 and ((twin[9] or '').strip() or (twin[10] or '').strip()):
            added += 1
    print('%-14s %-9s %-9s rows=%3d employee/site on %3d, trucks added %2d, unmatched %d' % (
        st.name, st.origin, st.journal_number, ws.max_row - 2, added, trucks, unmatched))
    if COMMIT and (added or trucks):
        buf = io.BytesIO(); book.save(buf)
        st.attachment_id.write({'raw': buf.getvalue()})
        st.message_post(body=Markup(
            '<strong>Cost centres added to the file</strong><br/>Same lines, same order; '
            'cost_Center2 (employee) / cost_Center3 (site) on %(a)s expense lines, truck on %(t)s.') % {
            'a': added, 't': trucks}, subtype_xmlid='mail.mt_note')
        total += 1
print('files updated:', total)
if COMMIT:
    env.cr.commit(); print('COMMITTED')
else:
    env.cr.rollback(); print('rolled back')
