/* sharada_rtf.c - RTF reader producing a structured block stream.
 *
 * Supports: paragraphs, alignment, bold/italic/underline, font sizes (used to
 * detect headings), outline levels, Word list paragraphs, tables
 * (\intbl/\cell/\row), page breaks, \uN unicode escapes with \ucN skipping,
 * \'hh code page 1252 bytes and the usual symbol control words. Ignorable
 * destinations (font table, styles, pictures, fields' instructions, ...) are
 * skipped.
 */
#include <ctype.h>
#include <stdlib.h>
#include <string.h>
#include "sharada_internal.h"

#define RTF_MAX_DEPTH 512

typedef struct {
    int skip;
    int bold, italic, underline;
    int fs;          /* half points */
    int uc;
    int label;       /* inside \\pntext or \\listtext: the bullet or number of a list item */
} rtf_state;

typedef struct {
    char   kind;     /* 'P', 'T', 'B', 'E' (an empty paragraph: a blank line) */
    char  *text;
    char   align;
    int    outline;  /* -1 = none */
    int    is_list;
    int    numbered; /* its label is a number or a letter, not a bullet */
    int    number;   /* that number, 0 when it is a letter */
    size_t chars;
    size_t bold_chars, italic_chars;
    double fs_sum;
} rtf_para;

typedef struct {
    rtf_state stack[RTF_MAX_DEPTH];
    int depth;
    rtf_state st;

    /* paragraph properties */
    char p_align;
    int  p_intbl;
    int  p_outline;
    int  p_list;
    int  p_num, p_number;
    uint32_t label_prev;

    /* current paragraph text + statistics */
    sb_t   text;
    size_t chars, bold_chars, italic_chars;
    double fs_sum;

    /* tables */
    sb_t table;      /* rows (GS) of cells (FS) */
    sb_t row;
    int  row_cells;
    int  table_rows;

    int      uc_skip;
    uint32_t pending_high;

    rtf_para *paras;
    size_t    npara, cap;
    long      fs_hist[400];
} rtf_ctx;

static void push_para(rtf_ctx *c, rtf_para p)
{
    if (c->npara == c->cap) {
        size_t ncap = c->cap ? c->cap * 2 : 64;
        rtf_para *n = (rtf_para *)realloc(c->paras, ncap * sizeof(rtf_para));
        if (!n) { free(p.text); return; }
        c->paras = n;
        c->cap = ncap;
    }
    c->paras[c->npara++] = p;
}

static void reset_text(rtf_ctx *c)
{
    sb_free(&c->text);
    c->chars = c->bold_chars = c->italic_chars = 0;
    c->fs_sum = 0;
    c->p_num = c->p_number = 0;
    c->label_prev = 0;
}

static void add_cp(rtf_ctx *c, uint32_t cp)
{
    if (c->st.skip) {
        if (c->st.label) {                 /* "1." "a)" "iv." number an item; "o" is a bullet */
            uint32_t v = c->label_prev;
            if ((cp >= '0' && cp <= '9') || ((cp == '.' || cp == ')') &&
                ((v >= 'a' && v <= 'z') || (v >= 'A' && v <= 'Z')))) c->p_num = 1;
            if (cp >= '0' && cp <= '9') {  /* the last number of "2.1." */
                int more = v >= '0' && v <= '9' && c->p_number < 100000;
                c->p_number = (more ? c->p_number * 10 : 0) + (int)(cp - '0');
            }
            c->label_prev = cp;
        }
        return;
    }
    if (c->uc_skip > 0) { c->uc_skip--; return; }
    if (cp == 0) return;
    sb_put_cp(&c->text, cp);
    if (!is_space_cp(cp)) {
        c->chars++;
        if (c->st.bold) c->bold_chars++;
        if (c->st.italic) c->italic_chars++;
        c->fs_sum += c->st.fs;
        int fs = c->st.fs;
        if (fs >= 0 && fs < 400) c->fs_hist[fs]++;
    }
}

/* trimmed copy of the current paragraph text */
static char *take_text(rtf_ctx *c)
{
    const char *s = c->text.data ? c->text.data : "";
    size_t n = c->text.len;
    while (n && (s[n - 1] == ' ' || s[n - 1] == '\t' || s[n - 1] == '\n')) n--;
    while (n && (*s == ' ' || *s == '\n')) { s++; n--; }
    return sharada_strndup(s, n);
}

static void flush_table(rtf_ctx *c)
{
    if (c->row_cells > 0) {                         /* row without \row */
        if (c->table_rows) sb_putc(&c->table, SHARADA_GS);
        sb_putn(&c->table, c->row.data, c->row.len);
        c->table_rows++;
        sb_free(&c->row);
        c->row_cells = 0;
    }
    if (c->table_rows > 0) {
        rtf_para p;
        memset(&p, 0, sizeof p);
        p.kind = 'T';
        p.align = 'l';
        p.outline = -1;
        p.text = sharada_strndup(c->table.data ? c->table.data : "", c->table.len);
        if (p.text) push_para(c, p);
    }
    sb_free(&c->table);
    c->table_rows = 0;
}

static void end_paragraph(rtf_ctx *c)
{
    if (c->p_intbl) {                                /* paragraph inside a cell */
        sb_putc(&c->text, ' ');
        return;
    }
    flush_table(c);
    char *t = take_text(c);
    if (t && *t) {
        rtf_para p;
        p.kind = 'P';
        p.text = t;
        p.align = c->p_align;
        p.outline = c->p_outline;
        p.is_list = c->p_list;
        p.numbered = c->p_num;
        p.number = c->p_number;
        p.chars = c->chars;
        p.bold_chars = c->bold_chars;
        p.italic_chars = c->italic_chars;
        p.fs_sum = c->fs_sum;
        push_para(c, p);
    } else {
        /* an empty paragraph is a blank line the author typed: keep it as a marker ('E'),
           the program turns it into the blank lines before the next paragraph */
        free(t);
        rtf_para e;
        memset(&e, 0, sizeof e);
        e.kind = 'E';
        e.align = 'l';
        e.outline = -1;
        e.text = sharada_strndup("", 0);
        if (e.text) push_para(c, e);
    }
    reset_text(c);
}

static void end_cell(rtf_ctx *c)
{
    char *t = take_text(c);
    if (c->row_cells) sb_putc(&c->row, SHARADA_FS);
    if (t) {
        for (char *q = t; *q; q++) if (*q == '\n' || *q == '\t') *q = ' ';
        sb_puts(&c->row, t);
        free(t);
    }
    c->row_cells++;
    reset_text(c);
}

static void end_row(rtf_ctx *c)
{
    if (c->text.len) end_cell(c);
    if (c->row_cells == 0) return;
    if (c->table_rows) sb_putc(&c->table, SHARADA_GS);
    sb_putn(&c->table, c->row.data ? c->row.data : "", c->row.len);
    c->table_rows++;
    sb_free(&c->row);
    c->row_cells = 0;
}

static int is_skip_destination(const char *w)
{
    static const char *dests[] = {
        "fonttbl", "colortbl", "stylesheet", "info", "pict", "header", "footer",
        "headerl", "headerr", "headerf", "footerl", "footerr", "footerf",
        "listtable", "listoverridetable", "rsidtbl", "generator", "xmlnstbl",
        "themedata", "colorschememapping", "latentstyles", "datastore", "object",
        "fldinst", "datafield", "private", "revtbl", "filetbl", "pgdsctbl",
        "footnote", "annotation", "atnid", "atnauthor", "comment", "bkmkstart",
        "bkmkend", "nonshppict", "shpinst", "userprops", "docvar", "mmathPr",
        "wgrffmtfilter", "fchars", "lchars", "pnseclvl", "operator", "author",
        "title", "subject", "keywords", "company", "creatim", "revtim", "printim",
        "buptim", "passwordhash", NULL};
    for (int i = 0; dests[i]; i++)
        if (strcmp(w, dests[i]) == 0) return 1;
    return 0;
}

static void handle_word(rtf_ctx *c, const char *w, int has_param, long param,
                        const char **pp, const char *end)
{
    rtf_state *s = &c->st;
    if (is_skip_destination(w)) { s->skip = 1; return; }
    if (!strcmp(w, "par") || !strcmp(w, "sect")) { end_paragraph(c); return; }
    if (!strcmp(w, "page")) {
        end_paragraph(c);
        rtf_para p;
        memset(&p, 0, sizeof p);
        p.kind = 'B';
        p.align = 'l';
        p.outline = -1;
        p.text = sharada_strndup("", 0);
        if (p.text && !s->skip) push_para(c, p); else free(p.text);
        return;
    }
    if (!strcmp(w, "line")) { add_cp(c, '\n'); return; }
    if (!strcmp(w, "tab")) { add_cp(c, '\t'); return; }
    if (!strcmp(w, "pard")) {
        c->p_align = 'l'; c->p_intbl = 0; c->p_outline = -1; c->p_list = 0;
        return;
    }
    if (!strcmp(w, "plain")) { s->bold = s->italic = s->underline = 0; s->fs = 24; return; }
    if (!strcmp(w, "b")) { s->bold = has_param ? param != 0 : 1; return; }
    if (!strcmp(w, "i")) { s->italic = has_param ? param != 0 : 1; return; }
    if (!strcmp(w, "ul")) { s->underline = has_param ? param != 0 : 1; return; }
    if (!strcmp(w, "ulnone")) { s->underline = 0; return; }
    if (!strcmp(w, "fs")) { if (has_param && param > 0 && param < 400) s->fs = (int)param; return; }
    if (!strcmp(w, "ql")) { c->p_align = 'l'; return; }
    if (!strcmp(w, "qc")) { c->p_align = 'c'; return; }
    if (!strcmp(w, "qr")) { c->p_align = 'r'; return; }
    if (!strcmp(w, "qj")) { c->p_align = 'j'; return; }
    if (!strcmp(w, "intbl")) { c->p_intbl = 1; return; }
    if (!strcmp(w, "cell")) { if (!s->skip) end_cell(c); return; }
    if (!strcmp(w, "row")) { if (!s->skip) end_row(c); return; }
    if (!strcmp(w, "outlinelevel")) { if (has_param && param >= 0 && param < 9) c->p_outline = (int)param; return; }
    if (!strcmp(w, "ls") || !strcmp(w, "ilvl")) { c->p_list = 1; return; }
    if (!strcmp(w, "pntext") || !strcmp(w, "listtext")) {
        c->p_list = 1; s->skip = 1; s->label = 1;
        return;
    }
    if (!strcmp(w, "uc")) { if (has_param && param >= 0 && param < 10) s->uc = (int)param; return; }
    if (!strcmp(w, "u")) {
        long v = param;
        if (v < 0) v += 65536;
        uint32_t cp = (uint32_t)v;
        if (cp >= 0xD800 && cp <= 0xDBFF) {
            c->pending_high = cp;
        } else if (cp >= 0xDC00 && cp <= 0xDFFF && c->pending_high) {
            add_cp(c, 0x10000 + ((c->pending_high - 0xD800) << 10) + (cp - 0xDC00));
            c->pending_high = 0;
        } else {
            add_cp(c, cp);
        }
        c->uc_skip = s->uc;
        return;
    }
    if (!strcmp(w, "bin")) {                       /* raw binary data: skip it */
        if (has_param && param > 0) {
            long left = (long)(end - *pp);
            *pp += param < left ? param : left;
        }
        return;
    }
    struct { const char *w; uint32_t cp; } sym[] = {
        {"emdash", 0x2014}, {"endash", 0x2013}, {"bullet", 0x2022},
        {"lquote", 0x2018}, {"rquote", 0x2019}, {"ldblquote", 0x201C},
        {"rdblquote", 0x201D}, {"emspace", ' '}, {"enspace", ' '},
        {"qmspace", ' '}, {"zwj", 0x200D}, {"zwnj", 0x200C}, {NULL, 0}};
    for (int i = 0; sym[i].w; i++)
        if (!strcmp(w, sym[i].w)) { add_cp(c, sym[i].cp); return; }
    /* everything else is formatting we do not need */
}

static int hexval(char ch)
{
    if (ch >= '0' && ch <= '9') return ch - '0';
    if (ch >= 'a' && ch <= 'f') return ch - 'a' + 10;
    if (ch >= 'A' && ch <= 'F') return ch - 'A' + 10;
    return -1;
}

static int starts_with_bullet(const char *t, size_t *skip)
{
    const char *p = t, *end = t + strlen(t);
    uint32_t cp = utf8_decode(&p, end);
    if (cp == 0x2022 || cp == 0xB7 || cp == 0x25AA || cp == 0x25E6 || cp == 0x2023 ||
        cp == 0xF0B7 || cp == '-' || cp == 'o') {
        int plain = (cp == '-' || cp == 'o');
        if (*p == '\t' || ((*p == ' ' || !*p) && !plain)) {     /* !*p: an item without text */
            while (*p == '\t' || *p == ' ') p++;
            *skip = (size_t)(p - t);
            return 1;
        }
    }
    return 0;
}

SHARADA_API char *sharada_import_rtf(const char *data, size_t len)
{
    rtf_ctx *c = (rtf_ctx *)calloc(1, sizeof(rtf_ctx));
    if (!c) return NULL;
    sb_init(&c->text); sb_init(&c->table); sb_init(&c->row);
    c->st.fs = 24; c->st.uc = 1;
    c->p_align = 'l'; c->p_outline = -1;

    const char *p = data, *end = data + len;
    while (p < end) {
        char ch = *p;
        if (ch == '{') {
            if (c->depth < RTF_MAX_DEPTH) c->stack[c->depth++] = c->st;
            p++;
            /* "{\*\dest" : ignorable destination */
            if (p + 1 < end && p[0] == '\\' && p[1] == '*') { c->st.skip = 1; p += 2; }
        } else if (ch == '}') {
            if (c->depth > 0) c->st = c->stack[--c->depth];
            c->uc_skip = 0;
            p++;
        } else if (ch == '\\') {
            p++;
            if (p >= end) break;
            ch = *p;
            if (isalpha((unsigned char)ch)) {
                char word[40];
                int wl = 0;
                while (p < end && isalpha((unsigned char)*p)) {
                    if (wl < 39) word[wl++] = *p;
                    p++;
                }
                word[wl] = '\0';
                int has_param = 0, neg = 0;
                long param = 0;
                if (p < end && *p == '-') { neg = 1; p++; }
                while (p < end && isdigit((unsigned char)*p)) {
                    has_param = 1;
                    if (param < 100000000L) param = param * 10 + (*p - '0');
                    p++;
                }
                if (neg) param = -param;
                if (p < end && *p == ' ') p++;
                handle_word(c, word, has_param, param, &p, end);
            } else if (ch == '\'') {
                int h1 = p + 1 < end ? hexval(p[1]) : -1;
                int h2 = p + 2 < end ? hexval(p[2]) : -1;
                if (h1 >= 0 && h2 >= 0) {
                    add_cp(c, cp1252_to_unicode((unsigned char)(h1 * 16 + h2)));
                    p += 3;
                } else p++;
            } else {
                switch (ch) {
                case '\\': case '{': case '}': add_cp(c, (unsigned char)ch); break;
                case '~': add_cp(c, 0xA0); break;
                case '_': add_cp(c, 0x2011); break;
                case '\n': case '\r': end_paragraph(c); break;
                case '*': c->st.skip = 1; break;
                default: break;                       /* \- optional hyphen etc. */
                }
                p++;
            }
        } else if (ch == '\r' || ch == '\n') {
            p++;
        } else {
            add_cp(c, cp1252_to_unicode((unsigned char)ch));
            p++;
        }
    }
    if (c->text.len) {
        if (c->p_intbl) { c->p_intbl = 0; }
        end_paragraph(c);
    }
    flush_table(c);

    /* body font size = most used size */
    int body_fs = 24;
    long best = 0;
    for (int i = 1; i < 400; i++)
        if (c->fs_hist[i] > best) { best = c->fs_hist[i]; body_fs = i; }

    /* in a file that marks its own headings, short bold text of the usual size is bold text */
    int marked = 0;
    for (size_t i = 0; i < c->npara; i++) marked |= c->paras[i].kind == 'P' && c->paras[i].outline >= 0;

    sb_t out;
    sb_init(&out);
    for (size_t i = 0; i < c->npara; i++) {
        rtf_para *pp = &c->paras[i];
        if (pp->kind == 'B') { blocks_emit(&out, 'B', 0, 'l', 0, "", 0); continue; }
        if (pp->kind == 'E') { blocks_emit(&out, 'E', 0, 'l', 0, "", 0); continue; }
        if (pp->kind == 'T') { blocks_emit(&out, 'T', 0, 'l', 0, pp->text, strlen(pp->text)); continue; }
        size_t tl = strlen(pp->text);
        int all_bold = pp->chars && pp->bold_chars * 10 >= pp->chars * 9;
        int all_italic = pp->chars && pp->italic_chars * 10 >= pp->chars * 9;
        double avg_fs = pp->chars ? pp->fs_sum / (double)pp->chars : body_fs;
        int ends_period = tl && (pp->text[tl - 1] == '.' || pp->text[tl - 1] == ',' ||
                                 pp->text[tl - 1] == ';');
        size_t skip = 0;
        if (pp->outline >= 0) {
            blocks_emit(&out, 'H', pp->outline + 1, pp->align, 0, pp->text, tl);
        } else if (pp->is_list || starts_with_bullet(pp->text, &skip)) {
            /* the level of a numbered item is its number */
            int numbered = pp->is_list && pp->numbered;
            blocks_emit(&out, 'L', numbered ? pp->number : 0, pp->align,
                        numbered ? SHARADA_FLAG_NUMBERED : 0, pp->text + skip, tl - skip);
        } else if (pp->chars <= 150 && avg_fs >= body_fs * 1.15 && !ends_period) {
            double r = avg_fs / body_fs;
            int lv = r >= 1.6 ? 1 : (r >= 1.3 ? 2 : 3);
            blocks_emit(&out, 'H', lv, pp->align, 0, pp->text, tl);
        } else if (!marked && all_bold && pp->chars <= 80 && !ends_period && pp->chars > 0 &&
                   i + 1 < c->npara) {
            blocks_emit(&out, 'H', 3, pp->align, 0, pp->text, tl);
        } else {
            int fl = (all_bold ? SHARADA_FLAG_BOLD : 0) | (all_italic ? SHARADA_FLAG_ITALIC : 0);
            blocks_emit(&out, 'P', 0, pp->align, fl, pp->text, tl);
        }
    }
    for (size_t i = 0; i < c->npara; i++) free(c->paras[i].text);
    free(c->paras);
    sb_free(&c->text); sb_free(&c->table); sb_free(&c->row);
    free(c);
    return sb_detach(&out);
}
