/* sharada_common.c - string buffer, UTF-8, Unicode helpers and block streams */
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "sharada_internal.h"

#define SHARADA_VERSION "4.6.0"

SHARADA_API const char *sharada_version(void) { return SHARADA_VERSION; }

SHARADA_API void sharada_free(void *p) { free(p); }

/* ------------------------------------------------------------------ */
/* string buffer                                                       */
/* ------------------------------------------------------------------ */
void sb_init(sb_t *b) { b->data = NULL; b->len = 0; b->cap = 0; b->failed = 0; }

void sb_free(sb_t *b) { free(b->data); sb_init(b); }

int sb_reserve(sb_t *b, size_t extra)
{
    if (b->failed) return 0;
    if (b->len + extra + 1 <= b->cap) return 1;
    size_t ncap = b->cap ? b->cap : 256;
    while (ncap < b->len + extra + 1) ncap *= 2;
    char *nd = (char *)realloc(b->data, ncap);
    if (!nd) { b->failed = 1; return 0; }
    b->data = nd;
    b->cap = ncap;
    return 1;
}

void sb_putc(sb_t *b, char c)
{
    if (!sb_reserve(b, 1)) return;
    b->data[b->len++] = c;
    b->data[b->len] = '\0';
}

void sb_putn(sb_t *b, const char *s, size_t n)
{
    if (!n || !sb_reserve(b, n)) return;
    memcpy(b->data + b->len, s, n);
    b->len += n;
    b->data[b->len] = '\0';
}

void sb_puts(sb_t *b, const char *s) { if (s) sb_putn(b, s, strlen(s)); }

void sb_printf(sb_t *b, const char *fmt, ...)
{
    char tmp[512];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(tmp, sizeof tmp, fmt, ap);
    va_end(ap);
    if (n < 0) return;
    if ((size_t)n < sizeof tmp) { sb_putn(b, tmp, (size_t)n); return; }
    if (!sb_reserve(b, (size_t)n)) return;
    va_start(ap, fmt);
    vsnprintf(b->data + b->len, (size_t)n + 1, fmt, ap);
    va_end(ap);
    b->len += (size_t)n;
}

void sb_put_cp(sb_t *b, uint32_t cp)
{
    char u[4];
    if (cp < 0x80) { sb_putc(b, (char)cp); return; }
    if (cp < 0x800) {
        u[0] = (char)(0xC0 | (cp >> 6)); u[1] = (char)(0x80 | (cp & 0x3F));
        sb_putn(b, u, 2); return;
    }
    if (cp >= 0xD800 && cp <= 0xDFFF) cp = 0xFFFD;
    if (cp < 0x10000) {
        u[0] = (char)(0xE0 | (cp >> 12)); u[1] = (char)(0x80 | ((cp >> 6) & 0x3F));
        u[2] = (char)(0x80 | (cp & 0x3F));
        sb_putn(b, u, 3); return;
    }
    if (cp > 0x10FFFF) cp = 0xFFFD;
    u[0] = (char)(0xF0 | (cp >> 18)); u[1] = (char)(0x80 | ((cp >> 12) & 0x3F));
    u[2] = (char)(0x80 | ((cp >> 6) & 0x3F)); u[3] = (char)(0x80 | (cp & 0x3F));
    sb_putn(b, u, 4);
}

char *sb_detach(sb_t *b)
{
    if (b->failed) { sb_free(b); return NULL; }
    if (!b->data) {
        char *e = (char *)malloc(1);
        if (e) e[0] = '\0';
        return e;
    }
    char *d = b->data;
    sb_init(b);
    return d;
}

char *sharada_strndup(const char *s, size_t n)
{
    char *d = (char *)malloc(n + 1);
    if (!d) return NULL;
    memcpy(d, s, n);
    d[n] = '\0';
    return d;
}

/* locale independent float parser ("12.5", "-3", "1e2" not needed) */
double sharada_atof(const char *s)
{
    double v = 0.0, frac = 0.1;
    int neg = 0;
    while (*s == ' ') s++;
    if (*s == '-') { neg = 1; s++; } else if (*s == '+') s++;
    while (*s >= '0' && *s <= '9') v = v * 10.0 + (*s++ - '0');
    if (*s == '.' || *s == ',') {
        s++;
        while (*s >= '0' && *s <= '9') { v += (*s++ - '0') * frac; frac *= 0.1; }
    }
    return neg ? -v : v;
}

/* ------------------------------------------------------------------ */
/* UTF-8                                                               */
/* ------------------------------------------------------------------ */
uint32_t utf8_decode(const char **pp, const char *end)
{
    const unsigned char *p = (const unsigned char *)*pp;
    const unsigned char *e = (const unsigned char *)end;
    uint32_t c = *p;
    int need;
    if (c < 0x80) { *pp += 1; return c; }
    if ((c & 0xE0) == 0xC0) { need = 1; c &= 0x1F; }
    else if ((c & 0xF0) == 0xE0) { need = 2; c &= 0x0F; }
    else if ((c & 0xF8) == 0xF0) { need = 3; c &= 0x07; }
    else { *pp += 1; return 0xFFFD; }
    for (int i = 1; i <= need; i++) {
        if (p + i >= e || (p[i] & 0xC0) != 0x80) { *pp += 1; return 0xFFFD; }
        c = (c << 6) | (p[i] & 0x3F);
    }
    *pp += need + 1;
    return c;
}

size_t utf8_to_u32(const char *s, size_t n, uint32_t **out)
{
    uint32_t *buf = (uint32_t *)malloc((n + 1) * sizeof(uint32_t));
    size_t count = 0;
    const char *p = s, *end = s + n;
    if (!buf) { *out = NULL; return 0; }
    while (p < end) buf[count++] = utf8_decode(&p, end);
    buf[count] = 0;
    *out = buf;
    return count;
}

size_t utf8_cp_len(const char *s, size_t n)
{
    size_t count = 0;
    for (size_t i = 0; i < n; i++)
        if (((unsigned char)s[i] & 0xC0) != 0x80) count++;
    return count;
}

/* ------------------------------------------------------------------ */
/* Unicode classification (deliberately small, script-neutral)         */
/* ------------------------------------------------------------------ */
int is_space_cp(uint32_t cp)
{
    return cp == ' ' || (cp >= 0x09 && cp <= 0x0D) || cp == 0xA0 || cp == 0x1680 ||
           (cp >= 0x2000 && cp <= 0x200A) || cp == 0x2028 || cp == 0x2029 ||
           cp == 0x202F || cp == 0x205F || cp == 0x3000;
}

int is_word_cp(uint32_t cp)
{
    if (cp < 0x80)
        return (cp >= '0' && cp <= '9') || (cp >= 'a' && cp <= 'z') ||
               (cp >= 'A' && cp <= 'Z') || cp == '_';
    if (cp < 0xC0) return cp == 0xAA || cp == 0xB5 || cp == 0xBA;
    if (cp == 0xD7 || cp == 0xF7) return 0;
    if (cp == 0x200C || cp == 0x200D) return 1;           /* ZWNJ / ZWJ: Indic */
    if (cp >= 0x2000 && cp <= 0x206F) return 0;           /* general punctuation */
    if (cp >= 0x2E00 && cp <= 0x2E7F) return 0;
    if (cp >= 0x3000 && cp <= 0x303F) return 0;
    if (cp == 0x0964 || cp == 0x0965) return 0;           /* danda */
    if (cp >= 0x2190 && cp <= 0x2BFF) return 0;           /* arrows, symbols */
    if (cp == 0xFEFF || cp == 0xFFFD) return 0;
    if (cp >= 0xFF01 && cp <= 0xFF0F) return 0;
    return !is_space_cp(cp);
}

uint32_t fold_case_cp(uint32_t cp)
{
    if (cp >= 'A' && cp <= 'Z') return cp + 32;
    if (cp < 0xC0) return cp;
    if (cp <= 0xDE) return cp == 0xD7 ? cp : cp + 32;
    if (cp >= 0x100 && cp <= 0x137) return (cp & 1) ? cp : cp + 1;
    if (cp >= 0x139 && cp <= 0x148) return (cp & 1) ? cp + 1 : cp;
    if (cp >= 0x14A && cp <= 0x177) return (cp & 1) ? cp : cp + 1;
    if (cp == 0x178) return 0xFF;
    if (cp >= 0x179 && cp <= 0x17E) return (cp & 1) ? cp + 1 : cp;
    if (cp >= 0x391 && cp <= 0x3A9 && cp != 0x3A2) return cp + 32;
    if (cp >= 0x410 && cp <= 0x42F) return cp + 32;
    if (cp >= 0x400 && cp <= 0x40F) return cp + 80;
    return cp;
}

int is_upper_cp(uint32_t cp) { return fold_case_cp(cp) != cp; }

int is_lower_cp(uint32_t cp)
{
    if (cp >= 'a' && cp <= 'z') return 1;
    if (cp >= 0xDF && cp <= 0xFF) return cp != 0xF7;
    if (cp >= 0x100 && cp <= 0x17F) return fold_case_cp(cp) == cp && fold_case_cp(cp - 1) == cp;
    if (cp >= 0x3AC && cp <= 0x3CE) return 1;
    if (cp >= 0x430 && cp <= 0x45F) return 1;
    return 0;
}

uint32_t fold_diacritic_cp(uint32_t cp)
{
    static const char latin1[] =
        "AAAAAA\x01" "CEEEEIIIIDNOOOOO\x01" "OUUUUY\x01\x01"
        "aaaaaa\x01" "ceeeeiiiidnooooo\x01" "ouuuuy\x01y";
    if (cp >= 0x300 && cp <= 0x36F) return 0;      /* combining Latin marks */
    if (cp < 0xC0 || cp > 0xFF) return cp;
    char m = latin1[cp - 0xC0];
    return m == '\x01' ? cp : (uint32_t)(unsigned char)m;
}

uint32_t cp1252_to_unicode(unsigned char c)
{
    static const uint16_t hi[32] = {
        0x20AC, 0x0081, 0x201A, 0x0192, 0x201E, 0x2026, 0x2020, 0x2021,
        0x02C6, 0x2030, 0x0160, 0x2039, 0x0152, 0x008D, 0x017D, 0x008F,
        0x0090, 0x2018, 0x2019, 0x201C, 0x201D, 0x2022, 0x2013, 0x2014,
        0x02DC, 0x2122, 0x0161, 0x203A, 0x0153, 0x009D, 0x017E, 0x0178};
    if (c >= 0x80 && c <= 0x9F) return hi[c - 0x80];
    return c;
}

/* ------------------------------------------------------------------ */
/* block streams                                                       */
/* ------------------------------------------------------------------ */
static int bl_push(sharada_blocklist *bl, sharada_block b)
{
    if (bl->count == bl->cap) {
        size_t ncap = bl->cap ? bl->cap * 2 : 32;
        sharada_block *n = (sharada_block *)realloc(bl->items, ncap * sizeof(sharada_block));
        if (!n) return 0;
        bl->items = n;
        bl->cap = ncap;
    }
    bl->items[bl->count++] = b;
    return 1;
}

int blocks_parse(const char *src, sharada_blocklist *out)
{
    memset(out, 0, sizeof *out);
    if (!src) return 1;
    out->storage = sharada_strndup(src, strlen(src));
    if (!out->storage) return 0;
    char *p = out->storage;
    while (*p) {
        char *end = strchr(p, SHARADA_RS);
        if (end) *end = '\0';
        sharada_block b = {'P', 0, 'l', 0, p};
        char *f[4];
        int nf = 0;
        char *q = p;
        while (nf < 4) {
            char *s = strchr(q, SHARADA_US);
            if (!s) break;
            *s = '\0';
            f[nf++] = q;
            q = s + 1;
        }
        if (nf == 4) {
            b.type = f[0][0] ? f[0][0] : 'P';
            b.level = atoi(f[1]);
            b.align = f[2][0] ? f[2][0] : 'l';
            b.flags = atoi(f[3]);
            b.text = q;
        }
        if (b.level < 0) b.level = 0;
        if (b.level > 9) b.level = 9;
        if (!bl_push(out, b)) { blocks_free(out); return 0; }
        if (!end) break;
        p = end + 1;
    }
    return 1;
}

void blocks_free(sharada_blocklist *bl)
{
    free(bl->items);
    free(bl->storage);
    memset(bl, 0, sizeof *bl);
}

void blocks_emit(sb_t *out, char type, int level, char align, int flags,
                 const char *text, size_t len)
{
    if (out->len > 0) sb_putc(out, SHARADA_RS);
    sb_printf(out, "%c%c%d%c%c%c%d%c", type, SHARADA_US, level, SHARADA_US,
              align ? align : 'l', SHARADA_US, flags, SHARADA_US);
    for (size_t i = 0; i < len; i++) {
        char c = text[i];
        if (c == SHARADA_RS || c == SHARADA_US || c == '\0') c = ' ';
        sb_putc(out, c);
    }
}

int split_inplace(char *s, char sep, char ***parts)
{
    int n = 1;
    for (char *p = s; *p; p++) if (*p == sep) n++;
    char **arr = (char **)malloc(sizeof(char *) * (size_t)n);
    if (!arr) { *parts = NULL; return 0; }
    int i = 0;
    arr[i++] = s;
    for (char *p = s; *p; p++)
        if (*p == sep) { *p = '\0'; arr[i++] = p + 1; }
    *parts = arr;
    return n;
}
