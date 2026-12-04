/* sharada_analyze.c - document structure recovery
 *
 *  sharada_analyze_text     plain text / OCR text  -> blocks (headings, lists,
 *                       tables, paragraphs with re-joined wrapped lines)
 *  sharada_clean_ocr_text   OCR clean-up (ligatures, stray spaces, garbage lines)
 *  sharada_structure_lines  PDF text lines with font metrics -> blocks with
 *                       heading levels and paragraph alignment
 *  sharada_detect_encoding  BOM / UTF-16 / UTF-8 / cp1252 detection
 */
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include "sharada_internal.h"

/* ------------------------------------------------------------------ */
/* small text predicates                                               */
/* ------------------------------------------------------------------ */
static uint32_t first_cp(const char *s, size_t n)
{
    const char *p = s;
    return n ? utf8_decode(&p, s + n) : 0;
}

static uint32_t last_cp(const char *s, size_t n)
{
    if (!n) return 0;
    size_t i = n - 1;
    while (i > 0 && ((unsigned char)s[i] & 0xC0) == 0x80) i--;
    const char *p = s + i;
    return utf8_decode(&p, s + n);
}

static int is_bullet_cp(uint32_t cp)
{
    return cp == 0x2022 || cp == 0x25E6 || cp == 0x25AA || cp == 0x25AB || cp == 0x2023 ||
           cp == 0x00B7 || cp == 0x25CF || cp == 0x25CB || cp == 0x25A0 || cp == 0x25A1 ||
           cp == 0x27A2 || cp == 0x25BA || cp == 0x2713 || cp == 0x2714 || cp == 0xF0B7 ||
           cp == 0x2043 || cp == 0x2219;
}

/* returns 1 if the line starts like a list item.
 * *skip = bytes to drop (bullet symbols are dropped, numbers are kept) */
static int list_prefix(const char *s, size_t n, size_t *skip, int *numbered)
{
    const char *p = s, *end = s + n;
    *skip = 0;
    *numbered = 0;
    if (!n) return 0;
    uint32_t cp = utf8_decode(&p, end);
    if (is_bullet_cp(cp) || cp == '-' || cp == '*' || cp == '+') {
        if (p < end && (*p == ' ' || *p == '\t')) {
            while (p < end && (*p == ' ' || *p == '\t')) p++;
            *skip = (size_t)(p - s);
            return 1;
        }
        if (is_bullet_cp(cp) && p < end) { *skip = (size_t)(p - s); return 1; }
        return 0;
    }
    p = s;
    if (*p == '(') p++;
    const char *d = p;
    while (p < end && *p >= '0' && *p <= '9' && p - d < 3) p++;
    if (p > d) {
        if (p < end && (*p == '.' || *p == ')') && p + 1 < end && (p[1] == ' ' || p[1] == '\t')) {
            *numbered = 1;
            return 1;
        }
        return 0;
    }
    /* a) b) i) */
    if (p < end && ((*p >= 'a' && *p <= 'z') || (*p >= 'A' && *p <= 'Z')) &&
        p + 2 < end && p[1] == ')' && p[2] == ' ') {
        *numbered = 1;
        return 1;
    }
    return 0;
}

/* "1 Title", "2.3 Title", "4.1.2. Title" -> depth (0 if not a section number) */
static int section_number_depth(const char *s, size_t n)
{
    size_t i = 0;
    int depth = 0;
    while (i < n) {
        size_t st = i;
        while (i < n && s[i] >= '0' && s[i] <= '9') i++;
        if (i == st || i - st > 3) return 0;
        depth++;
        if (i < n && s[i] == '.' && i + 1 < n && s[i + 1] >= '0' && s[i + 1] <= '9') { i++; continue; }
        if (i < n && s[i] == '.') i++;
        break;
    }
    if (i >= n || s[i] != ' ') return 0;
    while (i < n && s[i] == ' ') i++;
    if (i >= n) return 0;
    uint32_t cp = first_cp(s + i, n - i);
    if (is_lower_cp(cp) || (cp >= '0' && cp <= '9')) return 0;
    /* "1. Introduction" style (single number with dot) is treated as a list */
    if (depth == 1 && i >= 2 && s[i - 2] == '.') return 0;
    return depth;
}

static int all_caps(const char *s, size_t n)
{
    const char *p = s, *end = s + n;
    int up = 0, low = 0;
    while (p < end) {
        uint32_t cp = utf8_decode(&p, end);
        if (is_upper_cp(cp)) up++;
        else if (is_lower_cp(cp)) low++;
    }
    return up >= 3 && low == 0;
}

static int starts_with_keyword(const char *s, size_t n)
{
    static const char *kw[] = {"Chapter ", "CHAPTER ", "Part ", "PART ", "Section ",
                               "SECTION ", "Appendix", "APPENDIX", "Unit ", "UNIT ",
                               "Lesson ", "LESSON ",
                               "\xE0\xB2\x85\xE0\xB2\xA7\xE0\xB3\x8D\xE0\xB2\xAF\xE0\xB2\xBE\xE0\xB2\xAF", /* Kannada adhyaya */
                               "\xE0\xB2\xAA\xE0\xB2\xBE\xE0\xB2\xA0",                                     /* Kannada paatha */
                               "\xE0\xA4\x85\xE0\xA4\xA7\xE0\xA5\x8D\xE0\xA4\xAF\xE0\xA4\xBE\xE0\xA4\xAF", /* Hindi adhyaya */
                               NULL};
    for (int i = 0; kw[i]; i++) {
        size_t k = strlen(kw[i]);
        if (n >= k && memcmp(s, kw[i], k) == 0) return 1;
    }
    return 0;
}

static int ends_sentence_punct(uint32_t cp)
{
    return cp == '.' || cp == ',' || cp == ';' || cp == '!' || cp == '?' || cp == ':' ||
           cp == 0x0964 || cp == 0x0965;
}

/* join `next` onto buffer `b`, removing an end-of-line hyphen when the word
 * continues on the next line */
static void join_line(sb_t *b, const char *next, size_t n, int dehyphenate, char sep)
{
    if (b->len == 0) { sb_putn(b, next, n); return; }
    if (dehyphenate && b->len >= 2 && b->data[b->len - 1] == '-') {
        uint32_t before = last_cp(b->data, b->len - 1);
        uint32_t after = first_cp(next, n);
        if (is_word_cp(before) && is_lower_cp(after)) {
            b->len--;
            b->data[b->len] = '\0';
            sb_putn(b, next, n);
            return;
        }
    }
    sb_putc(b, sep);
    sb_putn(b, next, n);
}

/* ================================================================== */
/* plain text analysis                                                 */
/* ================================================================== */
enum { LN_BLANK, LN_PAGE, LN_TEXT };

typedef struct {
    const char *s;
    size_t n;        /* trimmed bytes */
    size_t cp;       /* trimmed code points */
    int indent;
    int kind;
    int cols;        /* table columns, 0 if not a row */
    int tabsep;
} line_t;

static int count_columns(const char *s, size_t n, int *tabsep)
{
    int tabs = 0, gaps = 0;
    for (size_t i = 0; i < n; i++) if (s[i] == '\t') tabs++;
    if (tabs) {
        *tabsep = 1;
        int cols = 1;
        for (size_t i = 0; i < n; i++)
            if (s[i] == '\t') { cols++; while (i + 1 < n && s[i + 1] == '\t') i++; }
        return cols;
    }
    *tabsep = 0;
    for (size_t i = 0; i < n; i++) {
        if (s[i] == ' ') {
            size_t j = i;
            while (j < n && s[j] == ' ') j++;
            if (j - i >= 3) gaps++;
            i = j - 1;
        }
    }
    return gaps ? gaps + 1 : 0;
}

static void emit_row_cells(sb_t *t, const line_t *l)
{
    size_t i = 0;
    int first = 1;
    while (i < l->n) {
        size_t st = i;
        if (l->tabsep) {
            while (i < l->n && l->s[i] != '\t') i++;
        } else {
            while (i < l->n) {
                if (l->s[i] == ' ') {
                    size_t j = i;
                    while (j < l->n && l->s[j] == ' ') j++;
                    if (j - i >= 3) break;
                    i = j;
                } else i++;
            }
        }
        size_t en = i;
        while (en > st && l->s[en - 1] == ' ') en--;
        size_t bs = st;
        while (bs < en && l->s[bs] == ' ') bs++;
        if (!first) sb_putc(t, SHARADA_FS);
        sb_putn(t, l->s + bs, en - bs);
        first = 0;
        while (i < l->n && (l->s[i] == '\t' || l->s[i] == ' ')) {
            if (l->tabsep && l->s[i] == '\t') { i++; while (i < l->n && l->s[i] == '\t') i++; break; }
            i++;
        }
    }
}

static void flush_paragraph(sb_t *out, line_t *L, int *idx, int count, int flags)
{
    if (!count) return;
    size_t maxcp = 0;
    for (int k = 0; k < count; k++) if (L[idx[k]].cp > maxcp) maxcp = L[idx[k]].cp;
    int join = (flags & SHARADA_AT_JOIN_LINES) != 0;
    int hard_wrapped = count >= 2 && maxcp <= 120 && maxcp >= 30;
    int short_lines = count >= 2 && maxcp < 30;
    int dehy = (flags & SHARADA_AT_DEHYPHENATE) != 0;
    sb_t cur;
    sb_init(&cur);
    int keep = (flags & SHARADA_AT_KEEP_LINES) != 0;
    for (int k = 0; k < count; k++) {
        line_t *l = &L[idx[k]];
        if (k == 0) { sb_putn(&cur, l->s, l->n); continue; }
        if (keep) {                         /* lines exactly as in the document */
            join_line(&cur, l->s, l->n, 0, '\n');
            continue;
        }
        line_t *prev = &L[idx[k - 1]];
        int hyphen_cont = dehy && prev->n && prev->s[prev->n - 1] == '-' &&
                          is_lower_cp(first_cp(l->s, l->n));
        if (join && (hyphen_cont || (hard_wrapped && (double)prev->cp >= maxcp * 0.6))) {
            join_line(&cur, l->s, l->n, dehy, ' ');
        } else if (join && short_lines) {
            join_line(&cur, l->s, l->n, 0, '\n');
        } else {
            blocks_emit(out, 'P', 0, 'l', 0, cur.data, cur.len);
            cur.len = 0;
            sb_putn(&cur, l->s, l->n);
        }
    }
    if (cur.len) blocks_emit(out, 'P', 0, 'l', 0, cur.data, cur.len);
    sb_free(&cur);
}

SHARADA_API char *sharada_analyze_text(const char *text, int flags)
{
    if (!text) return NULL;
    size_t tlen = strlen(text);
    size_t cap = 64, nl = 0;
    line_t *L = (line_t *)malloc(cap * sizeof(line_t));
    if (!L) return NULL;

    /* ---- split into lines ---- */
    const char *p = text, *end = text + tlen;
    while (p <= end) {
        const char *st = p;
        while (p < end && *p != '\n' && *p != '\f') p++;
        const char *en = p;
        if (en > st && en[-1] == '\r') en--;
        if (nl + 2 >= cap) {
            cap *= 2;
            line_t *n2 = (line_t *)realloc(L, cap * sizeof(line_t));
            if (!n2) { free(L); return NULL; }
            L = n2;
        }
        line_t l;
        memset(&l, 0, sizeof l);
        const char *a = st, *b = en;
        while (a < b && (*a == ' ' || *a == '\t' || (unsigned char)*a == 0xC2)) {
            if ((unsigned char)*a == 0xC2) {               /* NBSP */
                if (a + 1 < b && (unsigned char)a[1] == 0xA0) { a += 2; l.indent++; continue; }
                break;
            }
            l.indent += (*a == '\t') ? 4 : 1;
            a++;
        }
        while (b > a && (b[-1] == ' ' || b[-1] == '\t' || b[-1] == '\r')) b--;
        l.s = a;
        l.n = (size_t)(b - a);
        l.cp = utf8_cp_len(a, l.n);
        l.kind = l.n ? LN_TEXT : LN_BLANK;
        if (l.kind == LN_TEXT && (flags & SHARADA_AT_TABLES)) l.cols = count_columns(a, l.n, &l.tabsep);
        L[nl++] = l;
        if (p < end && *p == '\f') {
            line_t pg;
            memset(&pg, 0, sizeof pg);
            pg.kind = LN_PAGE;
            L[nl++] = pg;
        }
        if (p >= end) break;
        p++;
    }

    sb_t out, item, table;
    sb_init(&out); sb_init(&item); sb_init(&table);
    int *para = (int *)malloc((nl + 1) * sizeof(int));
    int npara = 0;
    int item_open = 0;
    if (!para) { free(L); return NULL; }

#define FLUSH_ALL() do { \
        flush_paragraph(&out, L, para, npara, flags); npara = 0; \
        if (item_open) { blocks_emit(&out, 'L', 0, 'l', 0, item.data, item.len); item.len = 0; item_open = 0; } \
    } while (0)

    for (size_t i = 0; i < nl; i++) {
        line_t *l = &L[i];
        if (l->kind == LN_BLANK) { FLUSH_ALL(); continue; }
        if (l->kind == LN_PAGE) { FLUSH_ALL(); blocks_emit(&out, 'B', 0, 'l', 0, "", 0); continue; }

        int prev_blank = (i == 0) || L[i - 1].kind != LN_TEXT;
        int next_blank = (i + 1 >= nl) || L[i + 1].kind != LN_TEXT;
        int at_start = npara == 0 && !item_open;

        /* ---- tables: >= 2 consecutive rows with the same column count ---- */
        if (l->cols >= 2 && i + 1 < nl && L[i + 1].kind == LN_TEXT && L[i + 1].cols == l->cols) {
            FLUSH_ALL();
            table.len = 0;
            size_t j = i;
            int rows = 0;
            while (j < nl && L[j].kind == LN_TEXT && L[j].cols == l->cols) {
                if (rows) sb_putc(&table, SHARADA_GS);
                emit_row_cells(&table, &L[j]);
                rows++;
                j++;
            }
            blocks_emit(&out, 'T', 0, 'l', 0, table.data, table.len);
            i = j - 1;
            continue;
        }

        uint32_t lc = last_cp(l->s, l->n);
        uint32_t fc = first_cp(l->s, l->n);
        size_t next_cp = 0;
        for (size_t j = i + 1; j < nl; j++)
            if (L[j].kind == LN_TEXT) { next_cp = L[j].cp; break; }
        int weak_heading = (flags & SHARADA_AT_HEADINGS) && prev_blank && next_blank &&
                           l->cp <= 60 && !ends_sentence_punct(lc) && !is_lower_cp(fc) &&
                           next_cp > 40 && next_cp > l->cp + l->cp / 2;

        /* ---- headings ---- */
        if ((flags & SHARADA_AT_HEADINGS) && at_start && l->cp <= 100 && lc != '.') {
            int depth = section_number_depth(l->s, l->n);
            int level = 0;
            if (depth > 0) level = depth > 6 ? 6 : depth;
            else if (starts_with_keyword(l->s, l->n) && l->cp <= 80) level = 1;
            else if (all_caps(l->s, l->n) && l->cp <= 80 && !ends_sentence_punct(lc))
                level = (l->cp <= 40 && prev_blank) ? 1 : 2;
            else if (weak_heading) {
                size_t sk; int num;
                level = list_prefix(l->s, l->n, &sk, &num) && !num ? 0 : 2;
            }
            if (level) {
                FLUSH_ALL();
                blocks_emit(&out, 'H', level, 'l', 0, l->s, l->n);
                continue;
            }
        }

        /* ---- list items ---- */
        if (flags & SHARADA_AT_LISTS) {
            size_t sk; int num;
            if (list_prefix(l->s, l->n, &sk, &num)) {
                FLUSH_ALL();
                sb_putn(&item, l->s + sk, l->n - sk);
                item_open = 1;
                continue;
            }
            if (item_open && l->indent >= 2) {        /* continuation of an item */
                join_line(&item, l->s, l->n, flags & SHARADA_AT_DEHYPHENATE, ' ');
                continue;
            }
        }
        if (item_open) {
            blocks_emit(&out, 'L', 0, 'l', 0, item.data, item.len);
            item.len = 0;
            item_open = 0;
        }
        para[npara++] = (int)i;
    }
    FLUSH_ALL();
#undef FLUSH_ALL

    free(para);
    free(L);
    sb_free(&item);
    sb_free(&table);
    return sb_detach(&out);
}

/* ================================================================== */
/* OCR clean-up                                                        */
/* ================================================================== */
SHARADA_API char *sharada_clean_ocr_text(const char *text, int flags)
{
    if (!text) return NULL;
    size_t n = strlen(text);
    const char *p = text, *end = text + n;
    sb_t a;
    sb_init(&a);
    /* pass 1: character level */
    while (p < end) {
        uint32_t cp = utf8_decode(&p, end);
        if (cp == '\r' || cp == 0xAD || cp == 0x200B || cp == 0xFEFF) continue;
        if (cp < 0x20 && cp != '\n' && cp != '\t' && cp != '\f') continue;
        if (flags & SHARADA_CLEAN_LIGATURES) {
            switch (cp) {
            case 0xFB00: sb_puts(&a, "ff"); continue;
            case 0xFB01: sb_puts(&a, "fi"); continue;
            case 0xFB02: sb_puts(&a, "fl"); continue;
            case 0xFB03: sb_puts(&a, "ffi"); continue;
            case 0xFB04: sb_puts(&a, "ffl"); continue;
            case 0xFB05: case 0xFB06: sb_puts(&a, "st"); continue;
            default: break;
            }
        }
        if (flags & SHARADA_CLEAN_QUOTES) {
            if (cp == 0x2018 || cp == 0x2019 || cp == 0x201A || cp == 0x2032) cp = '\'';
            else if (cp == 0x201C || cp == 0x201D || cp == 0x201E || cp == 0x2033) cp = '"';
        }
        sb_put_cp(&a, cp);
    }

    /* pass 2: line level */
    sb_t o;
    sb_init(&o);
    const char *s = a.data ? a.data : "";
    const char *se = s + a.len;
    while (s <= se) {
        const char *ls = s;
        while (s < se && *s != '\n') s++;
        const char *le = s;
        sb_t line;
        sb_init(&line);
        for (const char *q = ls; q < le; q++) {
            if ((flags & SHARADA_CLEAN_SPACES) && *q == ' ') {
                const char *r = q;
                while (r < le && *r == ' ') r++;
                size_t run = (size_t)(r - q);
                if (r < le && line.len && (*r == ',' || *r == '.' || *r == ';' ||
                                            *r == ':' || *r == '!' || *r == '?') &&
                    run < 3 && (r + 1 >= le || !(r[1] >= '0' && r[1] <= '9'))) {
                    q = r - 1;                       /* "word ," -> "word," */
                    continue;
                }
                sb_putn(&line, "   ", run >= 3 ? 3 : 1);
                q = r - 1;
                continue;
            }
            sb_putc(&line, *q);
        }
        while (line.len && (line.data[line.len - 1] == ' ' || line.data[line.len - 1] == '\t'))
            line.data[--line.len] = '\0';
        int keep = 1;
        if ((flags & SHARADA_CLEAN_GARBAGE_LINES) && line.len) {
            const char *x = line.data, *xe = line.data + line.len;
            size_t cps = 0, words = 0;
            while (x < xe) {
                uint32_t cp = utf8_decode(&x, xe);
                if (is_space_cp(cp)) continue;
                cps++;
                if (is_word_cp(cp)) words++;
            }
            if (cps <= 4 && words == 0) keep = 0;
            if (cps <= 6 && words * 10 < cps * 3) keep = 0;
        }
        if (keep) sb_putn(&o, line.data ? line.data : "", line.len);
        sb_free(&line);
        if (s >= se) break;
        if (keep) sb_putc(&o, '\n');
        s++;
    }
    sb_free(&a);
    return sb_detach(&o);
}

/* ================================================================== */
/* PDF line structuring                                                */
/* ================================================================== */
typedef struct {
    int bid;
    double size;
    int flags;
    double x0, y0, x1, y1;
    char *text;
    size_t n, cp;
} pl_t;

typedef struct {
    int first, last;          /* item range, inclusive */
    double size;              /* char weighted */
    int bold, italic, table;
    double x0, x1, nonlast_min_x1, nonlast_max_x1;
    size_t cp;
    char *text;
    int level;
    char type, align;
} pp_t;

#define PL_BOLD 1
#define PL_ITALIC 2
#define PL_TABLE 64

static char compute_align(const pp_t *p, double left, double right, int nlines)
{
    double W = right - left;
    if (W <= 1) return 'l';
    double lg = p->x0 - left, rg = right - p->x1;
    if (nlines >= 2 && lg < 0.05 * W &&
        right - p->nonlast_min_x1 < 0.02 * W && p->nonlast_max_x1 - p->nonlast_min_x1 < 0.02 * W)
        return 'j';
    if (fabs(lg - rg) <= 0.06 * W && lg > 0.08 * W) return 'c';
    if (rg <= 0.03 * W && lg > 0.4 * W) return 'r';
    return 'l';
}

SHARADA_API char *sharada_structure_lines(const char *lines)
{
    return sharada_structure_lines_ex(lines, 0);
}

/* flags: SHARADA_AT_KEEP_LINES = keep the line breaks of a paragraph (no joining) */
SHARADA_API char *sharada_structure_lines_ex(const char *lines, int flags)
{
    int keep = (flags & SHARADA_AT_KEEP_LINES) != 0;
    if (!lines) return NULL;
    char *buf = sharada_strndup(lines, strlen(lines));
    if (!buf) return NULL;
    char **recs;
    int nrec = *buf ? split_inplace(buf, SHARADA_RS, &recs) : 0;
    pl_t *it = (pl_t *)calloc((size_t)(nrec + 1), sizeof(pl_t));
    pp_t *pp = (pp_t *)calloc((size_t)(nrec + 1), sizeof(pp_t));
    if ((nrec && !recs) || !it || !pp) { free(buf); free(it); free(pp); return NULL; }
    int ni = 0;
    for (int r = 0; r < nrec; r++) {
        char *f[8];
        int nf = 0;
        char *q = recs[r];
        f[nf++] = q;
        while (nf < 8 && (q = strchr(q, SHARADA_US)) != NULL) { *q++ = '\0'; f[nf++] = q; }
        if (nf < 8) continue;
        pl_t *x = &it[ni++];
        x->bid = atoi(f[0]);
        x->size = sharada_atof(f[1]);
        x->flags = atoi(f[2]);
        x->x0 = sharada_atof(f[3]); x->y0 = sharada_atof(f[4]);
        x->x1 = sharada_atof(f[5]); x->y1 = sharada_atof(f[6]);
        x->text = f[7];
        x->n = strlen(f[7]);
        x->cp = utf8_cp_len(f[7], x->n);
    }
    if (nrec) free(recs);

    /* body size and content box */
    double *hist = (double *)calloc(512, sizeof(double));
    double left = 1e9, right = -1e9;
    for (int i = 0; i < ni; i++) {
        if (!it[i].cp) continue;
        if (it[i].x0 < left) left = it[i].x0;           /* tables count for the margins */
        if (it[i].x1 > right) right = it[i].x1;
        if (it[i].flags & PL_TABLE) continue;
        int bin = (int)(it[i].size * 2 + 0.5);
        if (hist && bin >= 0 && bin < 512) hist[bin] += (double)it[i].cp;
    }
    double body = 11.0, best = 0;
    if (hist) {
        for (int b = 1; b < 512; b++) if (hist[b] > best) { best = hist[b]; body = b / 2.0; }
        free(hist);
    }
    if (left > right) { left = 0; right = 600; }
    double W = right - left;

    /* group lines into paragraphs */
    int np = 0;
    pp_t *cur = NULL;
    for (int i = 0; i < ni; i++) {
        pl_t *x = &it[i];
        if (x->flags & PL_TABLE) {
            cur = &pp[np++];
            cur->first = cur->last = i;
            cur->table = 1;
            continue;
        }
        if (!x->cp) { cur = NULL; continue; }
        int start = (cur == NULL) || cur->table;
        if (!start) {
            pl_t *pv = &it[cur->last];
            double lh = pv->y1 - pv->y0;
            size_t sk; int num;
            uint32_t plc = last_cp(pv->text, pv->n);
            if (x->bid != pv->bid) start = 1;
            else if (fabs(x->size - pv->size) > (body * 0.12 > 1.0 ? body * 0.12 : 1.0)) start = 1;
            else if ((x->flags & PL_BOLD) != (pv->flags & PL_BOLD)) start = 1;
            else if (lh > 0 && x->y0 - pv->y1 > lh * 0.8) start = 1;
            else if (list_prefix(x->text, x->n, &sk, &num)) start = 1;
            else if ((plc == '.' || plc == '!' || plc == '?' || plc == ':' || plc == 0x0964) &&
                     pv->x1 < right - 0.15 * W && x->y0 > pv->y0) start = 1;
        }
        if (start) {
            cur = &pp[np++];
            cur->first = i;
            cur->x0 = x->x0;
            cur->x1 = x->x1;
            cur->bold = cur->italic = 1;
            cur->nonlast_min_x1 = 1e9;
            cur->nonlast_max_x1 = -1e9;
        } else {
            pl_t *pv = &it[cur->last];
            if (pv->x1 < cur->nonlast_min_x1) cur->nonlast_min_x1 = pv->x1;
            if (pv->x1 > cur->nonlast_max_x1) cur->nonlast_max_x1 = pv->x1;
        }
        cur->last = i;
        if (x->x0 < cur->x0) cur->x0 = x->x0;
        if (x->x1 > cur->x1) cur->x1 = x->x1;
        cur->size += x->size * (double)x->cp;
        cur->cp += x->cp;
        if (!(x->flags & PL_BOLD)) cur->bold = 0;
        if (!(x->flags & PL_ITALIC)) cur->italic = 0;
    }

    /* text, size and heading candidates */
    double hsizes[64];
    int nh = 0;
    for (int k = 0; k < np; k++) {
        pp_t *P = &pp[k];
        if (P->table) continue;
        P->size = P->cp ? P->size / (double)P->cp : body;
        sb_t t;
        sb_init(&t);
        for (int i = P->first; i <= P->last; i++)
            if (it[i].cp) join_line(&t, it[i].text, it[i].n, !keep, keep ? '\n' : ' ');
        P->text = sb_detach(&t);
        if (P->size >= body * 1.12 && P->cp <= 250) {
            int dup = 0;
            for (int h = 0; h < nh; h++) if (fabs(hsizes[h] - P->size) < 0.75) dup = 1;
            if (!dup && nh < 64) hsizes[nh++] = P->size;
        }
    }
    /* sort heading sizes descending */
    for (int a = 0; a < nh; a++)
        for (int b = a + 1; b < nh; b++)
            if (hsizes[b] > hsizes[a]) { double t = hsizes[a]; hsizes[a] = hsizes[b]; hsizes[b] = t; }

    sb_t out;
    sb_init(&out);
    for (int k = 0; k < np; k++) {
        pp_t *P = &pp[k];
        if (P->table) {
            pl_t *x = &it[P->first];
            blocks_emit(&out, 'T', 0, 'l', 0, x->text, x->n);
            continue;
        }
        if (!P->text) continue;
        size_t tn = strlen(P->text);
        int nlines = P->last - P->first + 1;
        char align = compute_align(P, left, right, nlines);
        uint32_t lc = last_cp(P->text, tn);
        size_t sk; int num;
        if (P->size >= body * 1.12 && P->cp <= 250) {
            int lv = 1;
            for (int h = 0; h < nh; h++) if (fabs(hsizes[h] - P->size) < 0.75) { lv = h + 1; break; }
            if (lv > 6) lv = 6;
            if (keep) for (char *c = P->text; *c; c++) if (*c == '\n') *c = ' ';   /* one line */
            blocks_emit(&out, 'H', lv, align, 0, P->text, tn);
        } else if (P->bold && P->cp <= 120 && nlines <= 2 && P->size >= body * 0.95 &&
                   lc != '.' && lc != ',' && !list_prefix(P->text, tn, &sk, &num)) {
            int lv = nh + 1 > 6 ? 6 : nh + 1;
            if (keep) for (char *c = P->text; *c; c++) if (*c == '\n') *c = ' ';
            blocks_emit(&out, 'H', lv, align, 0, P->text, tn);
        } else if (list_prefix(P->text, tn, &sk, &num)) {
            blocks_emit(&out, 'L', 0, align == 'j' ? 'l' : align, 0, P->text + sk, tn - sk);
        } else {
            int fl = (P->bold ? SHARADA_FLAG_BOLD : 0) | (P->italic ? SHARADA_FLAG_ITALIC : 0);
            blocks_emit(&out, 'P', 0, align, fl, P->text, tn);
        }
    }
    for (int k = 0; k < np; k++) free(pp[k].text);
    free(pp);
    free(it);
    free(buf);
    return sb_detach(&out);
}

/* ================================================================== */
/* encoding detection                                                  */
/* ================================================================== */
SHARADA_API int sharada_detect_encoding(const unsigned char *d, size_t n)
{
    if (n >= 3 && d[0] == 0xEF && d[1] == 0xBB && d[2] == 0xBF) return SHARADA_ENC_UTF8_BOM;
    if (n >= 2 && d[0] == 0xFF && d[1] == 0xFE) return SHARADA_ENC_UTF16LE;
    if (n >= 2 && d[0] == 0xFE && d[1] == 0xFF) return SHARADA_ENC_UTF16BE;
    size_t lim = n < 8192 ? n : 8192, ze = 0, zo = 0;
    for (size_t i = 0; i < lim; i++)
        if (!d[i]) { if (i & 1) zo++; else ze++; }
    if (lim >= 4) {
        if (zo * 10 > lim / 2 * 3 && ze * 10 < lim / 2) return SHARADA_ENC_UTF16LE;
        if (ze * 10 > lim / 2 * 3 && zo * 10 < lim / 2) return SHARADA_ENC_UTF16BE;
    }
    /* strict UTF-8 validation */
    size_t i = 0;
    while (i < n) {
        unsigned char c = d[i];
        int need;
        if (c < 0x80) { i++; continue; }
        if (c >= 0xC2 && c <= 0xDF) need = 1;
        else if (c >= 0xE0 && c <= 0xEF) need = 2;
        else if (c >= 0xF0 && c <= 0xF4) need = 3;
        else return SHARADA_ENC_CP1252;
        for (int k = 1; k <= need; k++) {
            /* the whole file is checked, so a sequence cut off at the end is not UTF-8 */
            if (i + (size_t)k >= n || (d[i + (size_t)k] & 0xC0) != 0x80) return SHARADA_ENC_CP1252;
        }
        i += (size_t)need + 1;
    }
    return SHARADA_ENC_UTF8;
}
