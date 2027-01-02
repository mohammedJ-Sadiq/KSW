"""What the tests of every report page share."""

# What "fits the page" means, for a report page built on o_ksw_rp: no sideways
# scroll, the selection on one line, and no heading, figure or total cut
# short. Put it in front of a browser_js script and call ``fits()``: it
# returns what is wrong, or ''.
FITS_JS = """
    const fits = () => {
        const scroll = document.querySelector('.o_ksw_rp_scroll');
        if (scroll.scrollWidth > scroll.clientWidth + 1) {
            return 'the table scrolls sideways: ' + scroll.scrollWidth + ' > ' + scroll.clientWidth;
        }
        const main = document.querySelector('.o_ksw_rp_main');
        if (main.scrollWidth > main.clientWidth + 1) {
            return 'the page scrolls sideways: ' + main.scrollWidth + ' > ' + main.clientWidth;
        }
        const head = document.querySelector('.o_ksw_rp_head');
        if (head.getBoundingClientRect().height > 60) {
            return 'the selection wraps onto a second line';
        }
        const cut = [...document.querySelectorAll(
            '.o_ksw_rp_table thead th, .o_ksw_rp_table tfoot td, .o_ksw_rp_table td.o_ksw_rp_num, ' +
            '.o_ksw_rp_table .o_ksw_rp_num .o_ksw_cell_main, .o_ksw_rp_table .o_ksw_rp_num .o_ksw_cell_sub'
        )].filter((el) => el.clientWidth && el.scrollWidth > el.clientWidth + 1)
          .map((el) => el.textContent.trim().replace(/\\s+/g, ' ').slice(0, 40));
        return cut.length ? 'cut short: ' + cut.join(' | ') : '';
    };
"""
