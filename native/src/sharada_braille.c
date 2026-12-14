/* sharada_braille.c - braille translation with liblouis and braille page layout (BRF).
 *
 * liblouis (LGPL, https://liblouis.io) is loaded at run time with LoadLibrary, so
 * the C core still builds with GCC alone and runs without it. Text is translated
 * to braille dots (liblouis mode dotsIO | ucBrl), and the page layout is done here:
 *
 *   - 40 cells x 25 lines per page by default (any size, or one endless page)
 *   - paragraphs in cell 3, runover in cell 1; verse lines in cell 1, runover cell 3
 *   - headings: centred / cell 5 / cell 7 (BANA style), all centred, or as printed
 *   - centred and right-aligned text stays centred / right-aligned
 *   - lists 1-3, tables in columns when they fit, otherwise linear
 *   - braille page numbers, print page numbers and print page change lines
 *   - mixed scripts: every script (Kannada, Devanagari, Latin...) with its own table
 *
 * Output: North American Braille ASCII (.brf, CR LF, form feed after each page -
 * read by Duxbury DBT, embossers and braille notetakers) or Unicode braille text.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#  include <windows.h>
#else
#  include <dlfcn.h>
#endif
#include "sharada_internal.h"

/* North American Braille ASCII, indexed by dot bits (dot1 = 1 ... dot6 = 32) */
static const char BRF[65] =
    " A1B'K2L@CIF/MSP\"E3H9O6R^DJG>NTQ,*5<-U8V.%[$+X!&;:4\\0Z7(_?W]#Y)=";

#define DOTS_NUMBER  60      /* dots 3456: numeric indicator */
#define DOTS_LETTER  48      /* dots 56: letter sign after a number */
#define DOTS_36      36      /* dots 36: print page change line */
#define DOTS_25      18      /* dots 25: separator in linear tables */
#define MAX_WIDTH   200
#define TABLE_DOTS  "unicode-braille"   /* pseudo table: the text already is braille */

/* ------------------------------------------------------------------ */
/* liblouis, loaded at run time                                        */
/* ------------------------------------------------------------------ */
typedef int (*lou_translate_fn)(const char *, const void *, int *, void *, int *,
                                unsigned short *, char *, int);
typedef const char *(*lou_version_fn)(void);
typedef int (*lou_charsize_fn)(void);
typedef void (*lou_log_cb)(int, const char *);
typedef void (*lou_reglog_fn)(lou_log_cb);
typedef void (*lou_level_fn)(int);
typedef void (*lou_free_fn)(void);

static struct {
    void *dll;
    lou_translate_fn translate;
    lou_free_fn release;
    int wsize;                      /* sizeof(widechar): 2 or 4 */
    char tables[1024];              /* folder with the .ctb / .utb tables */
    char version[64];
    char error[600];
} LOU;

#define LOU_MODE (4 | 64 | 128)     /* dotsIO | ucBrl | noUndefined */
#define LOU_LOG_ERROR 40000

static void set_error(const char *msg)
{
    snprintf(LOU.error, sizeof LOU.error, "%s", msg ? msg : "");
}

static void lou_log(int level, const char *msg)
{
    if (level < LOU_LOG_ERROR || !msg) return;
    size_t n = strlen(LOU.error);
    if (n + 4 >= sizeof LOU.error) return;
    snprintf(LOU.error + n, sizeof LOU.error - n, "%s%s", n ? "; " : "", msg);
}

static void *sym(void *dll, const char *name)
{
#ifdef _WIN32
    return (void *)GetProcAddress((HMODULE)dll, name);
#else
    return dlsym(dll, name);
#endif
}

static void unload(void)
{
    if (!LOU.dll) return;
    if (LOU.release) LOU.release();
#ifdef _WIN32
    FreeLibrary((HMODULE)LOU.dll);
#else
    dlclose(LOU.dll);
#endif
    memset(&LOU, 0, sizeof LOU);
}

/* Load liblouis.dll and remember the folder of its tables. 1 = ok. */
SHARADA_API int sharada_braille_load(const char *dll_path, const char *table_dir)
{
    unload();
    if (!dll_path || !*dll_path) { set_error("no liblouis library given"); return 0; }
#ifdef _WIN32
    wchar_t wpath[1024];
    if (!MultiByteToWideChar(CP_UTF8, 0, dll_path, -1, wpath, 1024)) {
        set_error("bad liblouis path"); return 0;
    }
    void *dll = (void *)LoadLibraryExW(wpath, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
#else
    void *dll = dlopen(dll_path, RTLD_NOW);
#endif
    if (!dll) { set_error("liblouis could not be loaded (missing, or not 64-bit)"); return 0; }
    LOU.dll = dll;
    LOU.translate = (lou_translate_fn)sym(dll, "lou_translateString");
    LOU.release = (lou_free_fn)sym(dll, "lou_free");
    lou_version_fn ver = (lou_version_fn)sym(dll, "lou_version");
    lou_charsize_fn cs = (lou_charsize_fn)sym(dll, "lou_charSize");
    lou_reglog_fn reg = (lou_reglog_fn)sym(dll, "lou_registerLogCallback");
    lou_level_fn lvl = (lou_level_fn)sym(dll, "lou_setLogLevel");
    if (!LOU.translate || !ver) {
        unload();
        set_error("this library is not liblouis");
        return 0;
    }
    LOU.wsize = cs ? cs() : 2;
    if (LOU.wsize != 2 && LOU.wsize != 4) LOU.wsize = 2;
    if (reg) reg(lou_log);              /* errors to us, not to stderr */
    if (lvl) lvl(LOU_LOG_ERROR);
    snprintf(LOU.version, sizeof LOU.version, "%s", ver());
    snprintf(LOU.tables, sizeof LOU.tables, "%s", table_dir ? table_dir : "");
    size_t n = strlen(LOU.tables);
    while (n && (LOU.tables[n - 1] == '\\' || LOU.tables[n - 1] == '/')) LOU.tables[--n] = 0;
    LOU.error[0] = 0;
    return 1;
}

/* liblouis version ("3.39.0"), or NULL when it is not loaded */
SHARADA_API const char *sharada_braille_version(void)
{
    return LOU.dll ? LOU.version : NULL;
}

SHARADA_API const char *sharada_braille_error(void)
{
    return LOU.error;
}

/* "a.ctb,b.utb" -> "<tables>\a.ctb,<tables>\b.utb" (absolute names stay) */
static int resolve_tables(const char *list, char *out, size_t cap)
{
    size_t o = 0;
    const char *p = list;
    out[0] = 0;
    while (*p) {
        while (*p == ' ' || *p == ',') p++;
        const char *s = p;
        while (*p && *p != ',') p++;
        const char *e = p;
        while (e > s && e[-1] == ' ') e--;
        if (e == s) continue;
        int absolute = (e - s > 1 && s[1] == ':') || s[0] == '\\' || s[0] == '/';
        int w = snprintf(out + o, cap - o, "%s%s%s%.*s", o ? "," : "",
                         absolute ? "" : LOU.tables, absolute ? "" : "\\", (int)(e - s), s);
        if (w < 0 || (size_t)w >= cap - o) return 0;
        o += (size_t)w;
    }
    return o > 0;
}

static unsigned char cell_of(uint32_t c)
{
    if (c >= 0x2800 && c <= 0x28FF) return (unsigned char)(c & 0x3F);   /* drop dots 7, 8 */
    if (c >= 0x20 && c < 0x80) {
        uint32_t u = (c >= 'a' && c <= 'z') ? c - 32 : c;
        const char *hit = strchr(BRF, (int)u);
        if (hit) return (unsigned char)(hit - BRF);
    }
    return 0;
}

/* translate text[0..n) with `tables` and append the cells (0..63, 0 = blank) to out */
static int translate_cells(const char *tables, const uint32_t *text, size_t n, int emphasis,
                           sb_t *out)
{
    if (!n) return 1;
    if (strcmp(tables, TABLE_DOTS) == 0) {
        for (size_t i = 0; i < n; i++) sb_putc(out, (char)cell_of(text[i]));
        return !out->failed;
    }
    if (!LOU.dll) { set_error("liblouis is not loaded"); return 0; }
    char full[4096];
    if (!resolve_tables(tables, full, sizeof full)) { set_error("no braille table chosen"); return 0; }

    int ws = LOU.wsize;
    unsigned char *in = (unsigned char *)malloc((n * 2 + 1) * (size_t)ws);
    unsigned short *tf = emphasis ? (unsigned short *)malloc((n * 2 + 1) * sizeof *tf) : NULL;
    if (!in || (emphasis && !tf)) { free(in); free(tf); return 0; }
    int inlen = 0;
    for (size_t i = 0; i < n; i++) {
        uint32_t c = text[i];
        if (ws == 4) { ((uint32_t *)in)[inlen++] = c; continue; }
        if (c > 0xFFFF) {
            c -= 0x10000;
            ((uint16_t *)in)[inlen++] = (uint16_t)(0xD800 + (c >> 10));
            ((uint16_t *)in)[inlen++] = (uint16_t)(0xDC00 + (c & 0x3FF));
        } else {
            ((uint16_t *)in)[inlen++] = (uint16_t)c;
        }
    }
    int ok = 0;
    size_t cap = (size_t)inlen * 4 + 64;
    for (int attempt = 0; attempt < 4 && !ok; attempt++, cap *= 2) {
        unsigned char *obuf = (unsigned char *)malloc(cap * (size_t)ws);
        if (!obuf) break;
        int il = inlen, ol = (int)cap;
        if (tf) for (int i = 0; i < inlen; i++) tf[i] = (unsigned short)emphasis;
        LOU.error[0] = 0;
        if (!LOU.translate(full, in, &il, obuf, &ol, tf, NULL, LOU_MODE)) {
            if (!LOU.error[0]) set_error("braille translation failed");
            free(obuf);
            break;
        }
        if (ol >= (int)cap && il < inlen) { free(obuf); continue; }   /* output too small */
        for (int i = 0; i < ol; i++) {
            uint32_t c = ws == 4 ? ((uint32_t *)obuf)[i] : ((uint16_t *)obuf)[i];
            sb_putc(out, (char)cell_of(c));
        }
        free(obuf);
        ok = !out->failed;
    }
    free(in);
    free(tf);
    return ok;
}

/* ------------------------------------------------------------------ */
/* options                                                             */
/* ------------------------------------------------------------------ */
enum { SC_LATIN, SC_DEVANAGARI, SC_BENGALI, SC_GURMUKHI, SC_GUJARATI, SC_ORIYA, SC_TAMIL,
       SC_TELUGU, SC_KANNADA, SC_MALAYALAM, SC_COUNT };
static const char *SCRIPT_KEYS[SC_COUNT] = {
    "Latin", "Devanagari", "Bengali", "Gurmukhi", "Gujarati", "Oriya", "Tamil", "Telugu",
    "Kannada", "Malayalam"};

static int script_of(uint32_t c)
{
    if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
        (c >= 0xC0 && c <= 0x24F && c != 0xD7 && c != 0xF7)) return SC_LATIN;
    if (c == 0x0964 || c == 0x0965) return -1;           /* dandas: shared by Indian scripts */
    if ((c >= 0x0900 && c <= 0x097F) || (c >= 0xA8E0 && c <= 0xA8FF) ||
        (c >= 0x1CD0 && c <= 0x1CFF)) return SC_DEVANAGARI;
    if (c >= 0x0980 && c <= 0x0D7F) return SC_BENGALI + (int)((c - 0x0980) >> 7);
    return -1;                                           /* digits, spaces, punctuation */
}

enum { NUM_NONE, NUM_TOP, NUM_BOTTOM };
enum { PRINT_LINE = 1, PRINT_TOP = 2, PRINT_PAGE = 4 };
enum { HEAD_BANA, HEAD_CENTRED, HEAD_SOURCE };

typedef struct {
    char table[512];
    char script_table[SC_COUNT][256];
    int width, height, numbers, print, first_page, headings;
    int para_indent, runover, blank_paras, line_breaks, linear_tables, emphasis;
    int unicode, lower, formfeed;
    char print_first[32];
} bopts_t;

static int opt_get(const char *opts, const char *key, char *buf, size_t cap)
{
    size_t kl = strlen(key);
    const char *p = opts;
    while (p && *p) {
        const char *eol = strchr(p, '\n');
        size_t ll = eol ? (size_t)(eol - p) : strlen(p);
        if (ll > kl && strncmp(p, key, kl) == 0 && p[kl] == '=') {
            size_t vl = ll - kl - 1;
            while (vl && (p[kl + vl] == '\r' || p[kl + vl] == ' ')) vl--;
            if (vl >= cap) vl = cap - 1;
            memcpy(buf, p + kl + 1, vl);
            buf[vl] = 0;
            return 1;
        }
        p = eol ? eol + 1 : NULL;
    }
    buf[0] = 0;
    return 0;
}

static int opt_int(const char *opts, const char *key, int def, int lo, int hi)
{
    char b[32];
    if (!opt_get(opts, key, b, sizeof b) || !b[0]) return def;
    int v = atoi(b);
    return v < lo ? lo : v > hi ? hi : v;
}

static int opt_is(const char *opts, const char *key, const char *value)
{
    char b[64];
    return opt_get(opts, key, b, sizeof b) && strcmp(b, value) == 0;
}

static void parse_options(const char *opts, bopts_t *o)
{
    memset(o, 0, sizeof *o);
    opt_get(opts, "table", o->table, sizeof o->table);
    for (int s = 0; s < SC_COUNT; s++) {
        char key[40];
        snprintf(key, sizeof key, "table.%s", SCRIPT_KEYS[s]);
        opt_get(opts, key, o->script_table[s], sizeof o->script_table[s]);
    }
    o->width = opt_int(opts, "width", 40, 10, MAX_WIDTH);
    o->height = opt_int(opts, "height", 25, 0, 200);
    if (o->height == 1) o->height = 2;
    o->numbers = opt_is(opts, "page_numbers", "none") ? NUM_NONE :
                 opt_is(opts, "page_numbers", "top") ? NUM_TOP : NUM_BOTTOM;
    o->print = opt_is(opts, "print_pages", "none") ? 0 :
               opt_is(opts, "print_pages", "line") ? PRINT_LINE :
               opt_is(opts, "print_pages", "page") ? PRINT_PAGE | PRINT_TOP :
               opt_is(opts, "print_pages", "top") ? PRINT_TOP : PRINT_LINE | PRINT_TOP;
    o->first_page = opt_int(opts, "first_page", 1, 1, 99999);
    o->headings = opt_is(opts, "headings", "centred") ? HEAD_CENTRED :
                  opt_is(opts, "headings", "source") ? HEAD_SOURCE : HEAD_BANA;
    o->para_indent = opt_int(opts, "para_indent", 2, 0, 20);
    o->runover = opt_int(opts, "runover", 0, 0, 20);
    o->blank_paras = opt_int(opts, "blank_paragraphs", 0, 0, 1);
    o->line_breaks = opt_int(opts, "line_breaks", 1, 0, 1);
    o->linear_tables = opt_is(opts, "tables", "linear");
    o->emphasis = opt_int(opts, "emphasis", 0, 0, 1);
    o->unicode = opt_is(opts, "output", "unicode");
    o->lower = opt_is(opts, "case", "lower");
    o->formfeed = opt_int(opts, "formfeed", 1, 0, 1);
    opt_get(opts, "print_first", o->print_first, sizeof o->print_first);
    if (!o->height) o->numbers = NUM_NONE;
    if (!o->height && (o->print & PRINT_PAGE)) o->print = PRINT_LINE;   /* one long page */
    if (!o->height) o->print &= ~PRINT_TOP;
}

static const char *table_for(const bopts_t *o, int script)
{
    if (script >= 0 && o->script_table[script][0]) return o->script_table[script];
    return o->table;
}

/* translate text[0..n) and make sure the spaces between words stay blank cells.
 * Some tables (or liblouis builds) have no rule for a space, and with noUndefined the
 * space is then dropped, so every word runs into the next. When far fewer blank cells
 * come out than there are gaps between words, the text is translated again word by
 * word, with one blank cell for every space. */
static int translate_spaced(const char *tables, const uint32_t *text, size_t n, int emphasis,
                            sb_t *out)
{
    size_t gaps = 0;
    for (size_t k = 0; k < n; k++)
        if (text[k] == ' ' && (k == 0 || text[k - 1] != ' ')) gaps++;
    size_t start = out->len;
    if (!translate_cells(tables, text, n, emphasis, out)) return 0;
    if (!gaps) return 1;
    size_t blanks = 0;
    for (size_t k = start; k < out->len; k++)
        if (out->data[k] == 0) blanks++;
    if (blanks * 2 >= gaps) return 1;
    out->len = start;                                   /* spaces were lost: word by word */
    size_t i = 0;
    while (i < n) {
        if (text[i] == ' ') {
            sb_putc(out, 0);
            i++;
            continue;
        }
        size_t j = i;
        while (j < n && text[j] != ' ') j++;
        if (!translate_cells(tables, text + i, j - i, emphasis, out)) return 0;
        i = j;
    }
    return !out->failed;
}

/* translate a UTF-8 piece; every script goes through its own table */
static int translate_utf8(const bopts_t *o, const char *s, size_t len, int emphasis, sb_t *cells)
{
    uint32_t *t;
    size_t n = utf8_to_u32(s, len, &t);
    if (!t) return 0;
    /* a tab, a no-break space or any other space between words is an ordinary space:
       not every table knows them all, and an unknown one would be dropped */
    for (size_t k = 0; k < n; k++)
        if (t[k] != '\n' && is_space_cp(t[k])) t[k] = ' ';
    int ok = 1;
    size_t i = 0;
    while (ok && i < n) {
        int sc = -1;
        for (size_t k = i; k < n && sc < 0; k++) sc = script_of(t[k]);
        const char *tab = table_for(o, sc);
        if (!tab[0]) {
            set_error("no braille table chosen");
            ok = 0;
            break;
        }
        size_t j = i;
        while (j < n) {
            int s2 = script_of(t[j]);
            if (s2 >= 0 && strcmp(table_for(o, s2), tab) != 0) break;
            j++;
        }
        ok = translate_spaced(tab, t + i, j - i, emphasis, cells);
        i = j;
    }
    free(t);
    return ok;
}

/* "12", "iv", "१२" -> braille cells of a page number */
static int number_cells(const char *label, unsigned char *out, int cap)
{
    int n = 0, in_num = 0;
    const char *p = label, *end = label + strlen(label);
    static const unsigned char DIGIT[10] = {26, 1, 3, 9, 25, 17, 11, 27, 19, 10};
    while (p < end && n < cap - 2) {
        uint32_t c = utf8_decode(&p, end);
        int d = -1;
        if (c >= '0' && c <= '9') d = (int)(c - '0');
        else if (c >= 0x0966 && c <= 0x0D6F && (c & 0x7F) >= 0x66 && (c & 0x7F) <= 0x6F)
            d = (int)((c & 0x7F) - 0x66);                 /* Indian digits */
        if (d >= 0) {
            if (!in_num) out[n++] = DOTS_NUMBER;
            out[n++] = DIGIT[d];
            in_num = 1;
        } else if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z')) {
            if (in_num && (c | 32) <= 'j') out[n++] = DOTS_LETTER;   /* "12a": not "123" */
            out[n++] = cell_of(c);
            in_num = 0;
        } else if (c == '-') {
            out[n++] = DOTS_36;
            in_num = 0;
        }
    }
    return n;
}

/* ------------------------------------------------------------------ */
/* page layout                                                         */
/* ------------------------------------------------------------------ */
typedef struct {
    unsigned char c[MAX_WIDTH];
    int n;
} row_t;

typedef struct {
    const bopts_t *o;
    row_t *rows;
    int line;                 /* next free row on this braille page */
    int at_top;               /* nothing on this braille page yet */
    int want_blank;
    int bpage;                /* braille page number */
    int print_no;
    char print_label[32];     /* current print page */
    char page_label[32];      /* print page shown at the top of this braille page */
    sb_t out;
} lay_t;

static void write_cells(lay_t *L, const unsigned char *c, int n)
{
    for (int i = 0; i < n; i++) {
        unsigned char d = c[i] & 0x3F;
        if (L->o->unicode) {
            sb_put_cp(&L->out, 0x2800 + d);
        } else {
            char ch = BRF[d];
            if (L->o->lower && ch >= 0x40 && ch <= 0x5F) ch = (char)(ch + 32);
            sb_putc(&L->out, ch);
        }
    }
}

static void write_line(lay_t *L, const unsigned char *c, int n)
{
    while (n > 0 && c[n - 1] == 0) n--;
    write_cells(L, c, n);
    sb_puts(&L->out, "\r\n");
}

/* cells of what is printed at the right end of row `row` (page numbers) */
static int row_suffix(const lay_t *L, int row, unsigned char *out)
{
    const bopts_t *o = L->o;
    int n = 0;
    if (!o->height) return 0;
    int top = row == 0, bottom = row == o->height - 1;
    if ((o->print & PRINT_TOP) && top && L->page_label[0])
        n += number_cells(L->page_label, out + n, 30);
    if ((o->numbers == NUM_TOP && top) || (o->numbers == NUM_BOTTOM && bottom)) {
        char num[16];
        snprintf(num, sizeof num, "%d", L->bpage);
        if (n) out[n++] = 0;
        n += number_cells(num, out + n, 14);
    }
    return n;
}

/* cells free for text on the current row */
static int row_room(const lay_t *L)
{
    unsigned char tmp[64];
    int s = row_suffix(L, L->line, tmp);
    return L->o->width - (s ? s + 3 : 0);          /* 3 blank cells before the number */
}

static void flush_page(lay_t *L)
{
    const bopts_t *o = L->o;
    if (!o->height) return;
    int last = o->height - 1;
    if (o->formfeed)                                   /* do not write empty lines at the end */
        while (last >= 0 && L->rows[last].n == 0 && !row_suffix(L, last, (unsigned char[64]){0}))
            last--;
    for (int r = 0; r <= last; r++) {
        unsigned char line[MAX_WIDTH];
        int n = L->rows[r].n;
        memcpy(line, L->rows[r].c, (size_t)n);
        unsigned char suf[64];
        int s = row_suffix(L, r, suf);
        if (s) {
            int at = o->width - s;
            for (int i = n; i < at; i++) line[i] = 0;
            memcpy(line + at, suf, (size_t)s);
            n = o->width;
        }
        write_line(L, line, n);
    }
    if (o->formfeed) sb_putc(&L->out, '\f');
    for (int r = 0; r < o->height; r++) L->rows[r].n = 0;
    L->line = 0;
    L->at_top = 1;
    L->bpage++;
    snprintf(L->page_label, sizeof L->page_label, "%s", L->print_label);
}

static void put_row(lay_t *L, const unsigned char *c, int n, int pad)
{
    const bopts_t *o = L->o;
    if (o->height && L->line >= o->height) flush_page(L);
    row_t tmp;
    row_t *r = o->height ? &L->rows[L->line] : &tmp;
    int k = 0;
    for (int i = 0; i < pad && k < o->width; i++) r->c[k++] = 0;
    for (int i = 0; i < n && k < o->width; i++) r->c[k++] = c[i];
    r->n = k;
    if (!o->height) { write_line(L, r->c, r->n); r->n = 0; }
    else L->line++;
    L->at_top = 0;
}

static void blank_line(lay_t *L)
{
    if (!L->at_top) put_row(L, NULL, 0, 0);
}

static void start_text(lay_t *L)
{
    if (L->o->height && L->line >= L->o->height) flush_page(L);
    if (L->want_blank && !L->at_top) {
        blank_line(L);
        if (L->o->height && L->line >= L->o->height) flush_page(L);
    }
    L->want_blank = 0;
}

/* word-wrap cells; first / runover = indents in cells, align l c r */
static void put_text(lay_t *L, const unsigned char *c, int n, int first, int runover, char align)
{
    const bopts_t *o = L->o;
    int i = 0, ind = first;
    while (i < n && c[i] == 0) i++;
    if (i >= n) return;
    start_text(L);
    while (i < n) {
        if (o->height && L->line >= o->height) flush_page(L);
        int room = row_room(L);
        int avail = (align == 'c') ? room - 4 : (align == 'r') ? room : room - ind;
        int word = 0;
        while (i + word < n && c[i + word] != 0) word++;
        if (avail <= 0 || (word > avail && word <= o->width - ind)) {
            put_row(L, NULL, 0, 0);           /* beside a page number there is no room */
            continue;
        }
        int end = i + avail;
        if (end >= n) {
            end = n;
        } else {
            int b = end;
            while (b > i && c[b] != 0) b--;
            if (b > i) end = b;              /* else: a word longer than the line */
        }
        int e = end;
        while (e > i && c[e - 1] == 0) e--;
        int len = e - i, pad = ind;
        if (align == 'c') pad = (room - len) / 2;
        else if (align == 'r') pad = room - len;
        if (pad < 0) pad = 0;
        put_row(L, c + i, len, pad);
        i = end;
        while (i < n && c[i] == 0) i++;
        ind = runover;
    }
}

/* start a new braille page unless `lines` more rows fit on this one */
static void keep_together(lay_t *L, int lines)
{
    if (L->o->height && !L->at_top && L->line + lines > L->o->height) {
        while (L->line < L->o->height) L->line++;
        flush_page(L);
    }
}

static int emphasis_of(int flags)
{
    int e = 0;                                /* liblouis: 1 italic, 2 underline, 4 bold */
    if (flags & SHARADA_FLAG_ITALIC) e |= 1;
    if (flags & SHARADA_FLAG_UNDERLINE) e |= 2;
    if (flags & SHARADA_FLAG_BOLD) e |= 4;
    return e;
}

static int lay_heading(lay_t *L, const sharada_block *b)
{
    const bopts_t *o = L->o;
    sb_t cells;
    sb_init(&cells);
    for (char *p = b->text; *p; p++) if (*p == '\n') *p = ' ';
    if (!translate_utf8(o, b->text, strlen(b->text), 0, &cells)) { sb_free(&cells); return 0; }
    int n = (int)cells.len, lvl = b->level < 1 ? 1 : b->level;
    char align = 'l';
    int indent = 0, blank_after = 0;
    if (o->headings == HEAD_BANA) {
        if (lvl == 1) { align = 'c'; blank_after = 1; }
        else indent = lvl == 2 ? 4 : 6;      /* cell 5 / cell 7 */
    } else if (o->headings == HEAD_CENTRED) {
        align = 'c';
        blank_after = lvl <= 2;
    } else {
        align = (b->align == 'c' || b->align == 'r') ? b->align : 'l';
    }
    L->want_blank = 1;
    keep_together(L, (n / (o->width - 6)) + 3);    /* heading + blank + a line of text */
    put_text(L, (unsigned char *)cells.data, n, indent, indent, align);
    L->want_blank = blank_after;
    sb_free(&cells);
    return 1;
}

static int lay_paragraph(lay_t *L, const sharada_block *b, int list)
{
    const bopts_t *o = L->o;
    int emph = o->emphasis ? emphasis_of(b->flags) : 0;
    char align = (b->align == 'c' || b->align == 'r') ? b->align : 'l';
    int verse = o->line_breaks && strchr(b->text, '\n') != NULL;
    if (!o->line_breaks) for (char *p = b->text; *p; p++) if (*p == '\n') *p = ' ';
    if (o->blank_paras && !list) L->want_blank = 1;
    char *line = b->text;
    int ok = 1;
    while (ok && line) {
        char *nl = strchr(line, '\n');
        size_t len = nl ? (size_t)(nl - line) : strlen(line);
        sb_t cells;
        sb_init(&cells);
        ok = translate_utf8(o, line, len, emph, &cells);
        if (ok) {
            int first, run;
            if (list)       { first = 0; run = 2; }
            else if (verse) { first = 0; run = 2; }
            else            { first = o->para_indent; run = o->runover; }
            put_text(L, (unsigned char *)cells.data, (int)cells.len, first, run, align);
        }
        sb_free(&cells);
        line = nl ? nl + 1 : NULL;
    }
    return ok;
}

static int lay_table(lay_t *L, sharada_block *b)
{
    const bopts_t *o = L->o;
    char **rows;
    int nrows = split_inplace(b->text, SHARADA_GS, &rows);
    if (!rows) return 0;
    int ok = 1, ncols = 0;
    sb_t **cells = (sb_t **)calloc((size_t)nrows, sizeof *cells);
    int *counts = (int *)calloc((size_t)nrows, sizeof *counts);
    int colw[64] = {0};
    if (!cells || !counts) { free(cells); free(counts); free(rows); return 0; }
    for (int r = 0; ok && r < nrows; r++) {
        char **cols;
        int nc = split_inplace(rows[r], SHARADA_FS, &cols);
        if (!cols) { ok = 0; break; }
        if (nc > 64) nc = 64;
        cells[r] = (sb_t *)calloc((size_t)nc, sizeof(sb_t));
        counts[r] = nc;
        for (int c = 0; ok && c < nc; c++) {
            sb_init(&cells[r][c]);
            ok = translate_utf8(o, cols[c], strlen(cols[c]), 0, &cells[r][c]);
            if ((int)cells[r][c].len > colw[c]) colw[c] = (int)cells[r][c].len;
        }
        if (nc > ncols) ncols = nc;
        free(cols);
    }
    if (ok) {
        int total = 0;
        for (int c = 0; c < ncols; c++) total += colw[c] + (c ? 2 : 0);
        int columns = !o->linear_tables && total <= o->width - 6 && ncols > 1;
        L->want_blank = 1;
        if (columns) keep_together(L, nrows < 4 ? nrows + 1 : 3);
        for (int r = 0; r < nrows; r++) {
            sb_t line;
            sb_init(&line);
            for (int c = 0; c < counts[r]; c++) {
                if (columns) {
                    if (c) { sb_putc(&line, 0); sb_putc(&line, 0); }
                    sb_putn(&line, cells[r][c].data ? cells[r][c].data : "", cells[r][c].len);
                    if (c + 1 < counts[r])
                        for (int k = (int)cells[r][c].len; k < colw[c]; k++) sb_putc(&line, 0);
                } else {
                    if (c) { sb_putc(&line, 0); sb_putc(&line, DOTS_25); sb_putc(&line, 0); }
                    sb_putn(&line, cells[r][c].data ? cells[r][c].data : "", cells[r][c].len);
                }
            }
            if (columns) {
                start_text(L);
                if ((int)line.len > row_room(L)) put_row(L, NULL, 0, 0);
                put_row(L, (unsigned char *)line.data, (int)line.len, 0);
            } else {
                put_text(L, (unsigned char *)line.data, (int)line.len, 0, 2, 'l');
            }
            sb_free(&line);
        }
        L->want_blank = 1;
    }
    for (int r = 0; r < nrows; r++) {
        if (!cells[r]) continue;
        for (int c = 0; c < counts[r]; c++) sb_free(&cells[r][c]);
        free(cells[r]);
    }
    free(cells);
    free(counts);
    free(rows);
    return ok;
}

static void lay_print_page(lay_t *L, const char *label)
{
    const bopts_t *o = L->o;
    L->print_no++;
    if (label && *label) snprintf(L->print_label, sizeof L->print_label, "%s", label);
    else snprintf(L->print_label, sizeof L->print_label, "%d", L->print_no);
    if ((o->print & PRINT_PAGE) && o->height && !L->at_top) {   /* a new braille page */
        while (L->line < o->height) L->line++;
        flush_page(L);
    }
    if (o->height && L->at_top) {
        snprintf(L->page_label, sizeof L->page_label, "%s", L->print_label);
        if (o->print & PRINT_TOP) return;    /* shown at the top: no change line needed */
    }
    if (!(o->print & PRINT_LINE)) return;
    unsigned char num[32];
    int nn = number_cells(L->print_label, num, 30);
    if (o->height && L->line >= o->height) flush_page(L);
    if (row_room(L) < o->width) put_row(L, NULL, 0, 0);   /* not on a page-number row */
    if (o->height && L->line >= o->height) flush_page(L);
    unsigned char line[MAX_WIDTH];
    int n = 0;
    while (n < o->width - nn) line[n++] = DOTS_36;
    memcpy(line + n, num, (size_t)nn);
    put_row(L, line, n + nn, 0);
    L->want_blank = 0;
}

/* 'S' block: a break in the text (a section break, or the blank lines between verses). Empty:
 * a blank line before the next text, as print shows it. With text (a line such as "* * *" that
 * separates sections in print): that line, centred. */
static int lay_section(lay_t *L, const sharada_block *b)
{
    if (!b->text[0]) {
        L->want_blank = 1;
        return 1;
    }
    sb_t cells;
    sb_init(&cells);
    for (char *p = b->text; *p; p++) if (*p == '\n') *p = ' ';
    int ok = translate_utf8(L->o, b->text, strlen(b->text), 0, &cells);
    if (ok) put_text(L, (unsigned char *)cells.data, (int)cells.len, 0, 0, 'c');
    sb_free(&cells);
    return ok;
}

/* blocks -> BRF (or Unicode braille). options: "key=value" lines, see parse_options.
 * Block types: H heading, P paragraph, L list item, T table, B print page break (text = the
 * print page number), S break in the text (see lay_section). */
SHARADA_API char *sharada_export_brf(const char *blocks, const char *options)
{
    bopts_t o;
    parse_options(options ? options : "", &o);
    if (!o.table[0]) snprintf(o.table, sizeof o.table, "%s", "en-ueb-g1.ctb");
    sharada_blocklist bl;
    if (!blocks_parse(blocks, &bl)) return NULL;
    lay_t L;
    memset(&L, 0, sizeof L);
    L.o = &o;
    L.rows = (row_t *)calloc(o.height ? (size_t)o.height : 1, sizeof(row_t));
    L.at_top = 1;
    L.bpage = o.first_page;
    L.print_no = 1;
    snprintf(L.print_label, sizeof L.print_label, "%s", o.print_first[0] ? o.print_first : "1");
    snprintf(L.page_label, sizeof L.page_label, "%s", L.print_label);
    sb_init(&L.out);
    int ok = L.rows != NULL;
    for (size_t i = 0; ok && i < bl.count; i++) {
        sharada_block *b = &bl.items[i];
        switch (b->type) {
        case 'H': ok = lay_heading(&L, b); break;
        case 'T': ok = lay_table(&L, b); break;
        case 'B': lay_print_page(&L, b->text); break;
        case 'S': ok = lay_section(&L, b); break;
        case 'L': {
            int first = i == 0 || bl.items[i - 1].type != 'L';
            int last = i + 1 >= bl.count || bl.items[i + 1].type != 'L';
            if (first) L.want_blank = 1;
            ok = lay_paragraph(&L, b, 1);
            if (last) L.want_blank = 1;
            break;
        }
        default: ok = lay_paragraph(&L, b, 0);
        }
    }
    if (ok && o.height && !L.at_top) {
        while (L.line < o.height) L.line++;
        flush_page(&L);
    }
    free(L.rows);
    blocks_free(&bl);
    if (!ok || L.out.failed) { sb_free(&L.out); return NULL; }
    return sb_detach(&L.out);
}

/* text -> Unicode braille (UTF-8), one table list or per-script options */
SHARADA_API char *sharada_braille_translate(const char *text, const char *options)
{
    bopts_t o;
    parse_options(options ? options : "", &o);
    if (!o.table[0]) snprintf(o.table, sizeof o.table, "%s", "en-ueb-g1.ctb");
    sb_t cells, out;
    sb_init(&cells);
    sb_init(&out);
    const char *p = text ? text : "";
    int ok = 1;
    while (ok && *p) {                                    /* line by line */
        const char *nl = strchr(p, '\n');
        size_t len = nl ? (size_t)(nl - p) : strlen(p);
        cells.len = 0;
        ok = translate_utf8(&o, p, len, 0, &cells);
        for (size_t i = 0; ok && i < cells.len; i++)
            sb_put_cp(&out, 0x2800 + ((unsigned char)cells.data[i] & 0x3F));
        if (nl) sb_putc(&out, '\n');
        p = nl ? nl + 1 : p + len;
    }
    sb_free(&cells);
    if (!ok) { sb_free(&out); return NULL; }
    return sb_detach(&out);
}
