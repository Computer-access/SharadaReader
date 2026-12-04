/* sharada_indic.c - purification of OCR output for Indian scripts and script detection.
 *
 * sharada_clean_indic() repairs errors that OCR engines (Tesseract in particular)
 * make systematically in Devanagari (Sanskrit, Hindi, Marathi, Nepali), Bengali,
 * Gurmukhi, Gujarati, Odia, Tamil, Telugu, Kannada and Malayalam text:
 *   - invisible ZWNJ / ZWJ left after a word-final virama or at word edges
 *   - old-style Malayalam chillu sequences (NA + VIRAMA + ZWJ) -> atomic chillu
 *   - anusvara read as the digit zero (Kannada, Telugu, Malayalam, Gujarati, Odia)
 *   - spaces wrongly inserted before vowel signs, virama, anusvara, nukta
 *   - doubled vowel signs / viramas, dotted circles
 *   - '|' and '||' instead of danda / double danda
 *   - stray symbols ("*", "_", ";", quotes...) floating between Indic words
 * Input should already be NFC normalised (done in Python).
 */
#include <stdlib.h>
#include <string.h>
#include "sharada_internal.h"

#define IND_FIRST 0x0900
#define IND_LAST  0x0D7F

static int is_indic(uint32_t cp) { return cp >= IND_FIRST && cp <= IND_LAST; }
static uint32_t block_of(uint32_t cp) { return cp & ~0x7Fu; }

/* vowel signs, virama, nukta, anusvara, candrabindu, visarga, length marks */
static int is_indic_mark(uint32_t cp)
{
    if (!is_indic(cp)) return 0;
    uint32_t o = cp & 0x7F;
    return (o <= 0x03) || (o >= 0x3A && o <= 0x4F && o != 0x3D) ||
           (o >= 0x51 && o <= 0x57) || (o >= 0x62 && o <= 0x63);
}

static int is_indic_digit(uint32_t cp)
{
    return is_indic(cp) && (cp & 0x7F) >= 0x66 && (cp & 0x7F) <= 0x6F;
}

static int is_indic_letter(uint32_t cp)
{
    if (!is_indic(cp) || is_indic_mark(cp) || is_indic_digit(cp)) return 0;
    if (cp == 0x0964 || cp == 0x0965) return 0;            /* dandas */
    uint32_t o = cp & 0x7F;
    return (o >= 0x04 && o <= 0x39) || o == 0x3D || (o >= 0x58 && o <= 0x61) ||
           (o >= 0x72 && o <= 0x7F);                        /* incl. Malayalam chillus */
}

static int is_stray_symbol(uint32_t cp)
{
    static const uint32_t s[] = {'*', '_', '~', '^', '`', '|', '<', '>', '{', '}', '[', ']',
                                 '(', ')', '"', '\'', ';', ':', ',', '!', '#', '@', '$',
                                 '%', '&', '+', '=', '\\', '/', 0x201C, 0x201D, 0x2018,
                                 0x2019, 0xAB, 0xBB, 0xA6, 0x2022, 0};
    for (int i = 0; s[i]; i++) if (s[i] == cp) return 1;
    return 0;
}

/* symbols that never start or end an Indic word in real text */
static int is_glued_junk(uint32_t cp)
{
    return cp == '[' || cp == ']' || cp == '{' || cp == '}' || cp == '_' || cp == '*' ||
           cp == '~' || cp == '^' || cp == '`' || cp == '|' || cp == '\\' || cp == 0xA6;
}

/* scripts whose anusvara looks like the native digit zero */
static int zero_like_anusvara(uint32_t blk)
{
    return blk == 0x0A80 || blk == 0x0B00 || blk == 0x0C00 || blk == 0x0C80 || blk == 0x0D00;
}

static uint32_t chillu_for(uint32_t c)
{
    switch (c) {
    case 0x0D23: return 0x0D7A;  /* NNA */
    case 0x0D28: return 0x0D7B;  /* NA  */
    case 0x0D30: return 0x0D7C;  /* RA  */
    case 0x0D32: return 0x0D7D;  /* LA  */
    case 0x0D33: return 0x0D7E;  /* LLA */
    case 0x0D15: return 0x0D7F;  /* KA  */
    default: return 0;
    }
}

/* nearest non-space code point before index i in out[0..n) */
static uint32_t prev_nonspace(const uint32_t *t, size_t i)
{
    while (i > 0) {
        i--;
        if (t[i] != ' ' && t[i] != '\t') return t[i];
    }
    return 0;
}

SHARADA_API char *sharada_clean_indic(const char *text)
{
    if (!text) return NULL;
    uint32_t *in = NULL;
    size_t n = utf8_to_u32(text, strlen(text), &in);
    if (!in) return NULL;
    uint32_t *out = (uint32_t *)malloc((n + 1) * sizeof(uint32_t));
    if (!out) { free(in); return NULL; }
    size_t k = 0;

    for (size_t i = 0; i < n; i++) {
        uint32_t c = in[i];
        uint32_t next = i + 1 < n ? in[i + 1] : 0;
        uint32_t prev = k ? out[k - 1] : 0;

        if (c == 0x25CC) continue;                                   /* dotted circle */

        /* Malayalam: consonant + virama + ZWJ -> atomic chillu */
        if (c == 0x0D4D && next == 0x200D && chillu_for(prev)) {
            out[k - 1] = chillu_for(prev);
            i++;
            continue;
        }

        /* joiners only make sense between two letters / signs of a word */
        if (c == 0x200C || c == 0x200D) {
            uint32_t nx = next;
            if (!(is_indic(prev) && (is_indic_letter(nx) || is_indic_mark(nx)))) continue;
            if (prev == c) continue;
            out[k++] = c;
            continue;
        }

        /* anusvara recognised as zero ('೦', '0', 'o', 'O') right after a letter/sign */
        if (k && is_indic(prev) && !is_indic_digit(prev) && zero_like_anusvara(block_of(prev)) &&
            (is_indic_letter(prev) || is_indic_mark(prev)) && prev != (block_of(prev) | 0x02)) {
            uint32_t blk = block_of(prev);
            int zero = (c == (blk | 0x66)) || c == '0' || c == 'o' || c == 'O';
            int next_ok = !(next >= '0' && next <= '9') && !is_indic_digit(next) &&
                          !(next >= 'a' && next <= 'z') && !(next >= 'A' && next <= 'Z');
            if (zero && next_ok) { out[k++] = blk | 0x02; continue; }
        }

        /* combining sign separated from its letter by a space */
        if (is_indic_mark(c) && k >= 2 && (prev == ' ') &&
            (is_indic_letter(out[k - 2]) || is_indic_mark(out[k - 2])) &&
            block_of(out[k - 2]) == block_of(c)) {
            k--;
        }
        prev = k ? out[k - 1] : 0;

        /* doubled vowel sign or virama */
        if (is_indic_mark(c) && c == prev && (c & 0x7F) >= 0x3E) continue;

        /* '|' -> danda, '||' -> double danda (scripts that use dandas) */
        if (c == '|') {
            uint32_t p = prev_nonspace(out, k);
            if (p >= 0x0900 && p <= 0x0B7F) {            /* Devanagari .. Odia, dandas */
                if (next == '|') { out[k++] = 0x0965; i++; continue; }
                c = 0x0964;
            }
        }
        if (c == 0x0964 && k && out[k - 1] == 0x0964) { out[k - 1] = 0x0965; continue; }

        out[k++] = c;
    }

    /* second pass: drop short tokens made only of stray symbols between Indic words */
    sb_t o;
    sb_init(&o);
    size_t i = 0;
    while (i < k) {
        if (out[i] == ' ' || out[i] == '\t' || out[i] == '\n') { sb_put_cp(&o, out[i]); i++; continue; }
        size_t s = i;
        while (i < k && out[i] != ' ' && out[i] != '\t' && out[i] != '\n') i++;
        size_t len = i - s;
        int stray = len <= 2;
        for (size_t j = s; j < i && stray; j++) if (!is_stray_symbol(out[j])) stray = 0;
        if (stray) {
            /* neighbouring words */
            size_t a = s;
            while (a > 0 && (out[a - 1] == ' ' || out[a - 1] == '\t')) a--;
            size_t b = i;
            while (b < k && (out[b] == ' ' || out[b] == '\t')) b++;
            int left_ind = a > 0 && is_indic(out[a - 1]);
            int right_ind = b < k && is_indic(out[b]);
            int line_edge = (a == 0 || out[a - 1] == '\n') || (b >= k || out[b] == '\n');
            if ((left_ind && right_ind) || (line_edge && (left_ind || right_ind))) {
                /* remove token and one adjacent space */
                while (o.len && (o.data[o.len - 1] == ' ' || o.data[o.len - 1] == '\t')) o.len--;
                if (o.data) o.data[o.len] = '\0';
                if (!line_edge || (a > 0 && out[a - 1] != '\n' && b < k && out[b] != '\n'))
                    sb_putc(&o, ' ');
                while (i < k && (out[i] == ' ' || out[i] == '\t')) i++;
                continue;
            }
        }
        /* junk symbols glued to the start / end of an Indic word ("[ప్రతి", "ಕನ್ನಡ_") */
        size_t ws = s, we = i;
        while (we - ws > 1 && is_glued_junk(out[ws]) && is_indic(out[ws + 1])) ws++;
        while (we - ws > 1 && is_glued_junk(out[we - 1]) && is_indic(out[we - 2])) we--;
        for (size_t j = ws; j < we; j++) sb_put_cp(&o, out[j]);
    }
    free(in);
    free(out);
    /* trim spaces at line ends created by removals */
    sb_t f;
    sb_init(&f);
    for (size_t j = 0; j < o.len; j++) {
        if (o.data[j] == ' ' && (j + 1 == o.len || o.data[j + 1] == '\n')) continue;
        sb_putc(&f, o.data[j]);
    }
    sb_free(&o);

    /* drop decoration lines read from ornamental borders: "^^ ~^ ^ ... ^-^ ^^ ^+" */
    sb_t g;
    sb_init(&g);
    const char *p = f.data ? f.data : "", *end = p + f.len;
    int first = 1;
    while (p <= end) {
        const char *ls = p;
        while (p < end && *p != '\n') p++;
        const char *q = ls;
        int symbols = 0, visible = 0;
        while (q < p) {
            uint32_t c = utf8_decode(&q, p);
            if (is_space_cp(c)) continue;
            visible++;
            if (!is_word_cp(c) && c != 0x0964 && c != 0x0965 && c != '.' && c != ',') symbols++;
        }
        int decoration = symbols >= 6 && symbols * 2 >= visible;
        if (!decoration) {
            if (!first) sb_putc(&g, '\n');
            sb_putn(&g, ls, (size_t)(p - ls));
            first = 0;
        }
        if (p >= end) break;
        p++;
    }
    sb_free(&f);
    return sb_detach(&g);
}

/* ------------------------------------------------------------------ */
/* garbled text detection                                              */
/* ------------------------------------------------------------------ */
/* Text typed with old non-Unicode Indian fonts (Nudi, Baraha, Kruti Dev, Shree...)
 * comes out of a PDF as Latin "garbage": "PÀ£ÀßqÀ" (Kannada in Nudi) or
 * "Hkkjr ,d fo'kky ns'k gS" (Hindi in Kruti Dev). Returns the percentage (0-100)
 * of words that look like such garbage; -1 when there are too few words to judge. */
static int is_ascii_vowel(uint32_t c)
{
    return c == 'a' || c == 'e' || c == 'i' || c == 'o' || c == 'u' || c == 'y' ||
           c == 'A' || c == 'E' || c == 'I' || c == 'O' || c == 'U' || c == 'Y';
}

SHARADA_API int sharada_text_garbage_score(const char *text)
{
    if (!text) return -1;
    uint32_t *t = NULL;
    size_t n = utf8_to_u32(text, strlen(text), &t);
    if (!t) return -1;
    long words = 0, bad = 0;
    size_t i = 0;
    while (i < n) {
        while (i < n && is_space_cp(t[i])) i++;
        size_t s = i;
        while (i < n && !is_space_cp(t[i])) i++;
        size_t e = i;
        int letters = 0, indic = 0, ext = 0, vowels = 0, upper = 0, lower = 0, flip = 0;
        for (size_t k = s; k < e; k++) {
            uint32_t c = t[k];
            int asc_upper = c >= 'A' && c <= 'Z', asc_lower = c >= 'a' && c <= 'z';
            if (asc_upper || asc_lower) {
                letters++;
                if (is_ascii_vowel(c)) vowels++;
                if (asc_upper) {
                    upper++;
                    if (k > s && t[k - 1] >= 'a' && t[k - 1] <= 'z') flip = 1;   /* "gS", "fgUnh" */
                } else lower++;
            } else if (c >= 0x80 && c <= 0x2FF) {
                ext++;                                   /* À £ ß ¸ ¥ ... */
                letters++;
            } else if (is_indic(c) || (c >= 0x0D80 && c <= 0x0DFF)) {
                indic++;
                letters++;
            } else if (is_word_cp(c) && !(c >= '0' && c <= '9')) {
                letters++;
            }
        }
        if (letters < 2) continue;
        words++;
        if (indic) continue;                              /* real Unicode Indic text */
        int garbage = 0;
        if (ext >= 2 || (ext && ext * 3 >= letters)) garbage = 1;
        else if (letters >= 3 && !vowels && lower) garbage = 1;   /* "Hkkjr", "tkrh" (not "PDF") */
        else if (flip && lower && upper && !(upper == 1 && t[s] >= 'A' && t[s] <= 'Z')) garbage = 1;
        if (garbage) bad++;
    }
    free(t);
    if (words < 5) return -1;
    return (int)(bad * 100 / words);
}

/* ------------------------------------------------------------------ */
/* script detection                                                    */
/* ------------------------------------------------------------------ */
static const struct { uint32_t lo, hi; const char *name; } SCRIPTS[] = {
    {0x0900, 0x097F, "Devanagari"}, {0x0980, 0x09FF, "Bengali"}, {0x0A00, 0x0A7F, "Gurmukhi"},
    {0x0A80, 0x0AFF, "Gujarati"},   {0x0B00, 0x0B7F, "Oriya"},   {0x0B80, 0x0BFF, "Tamil"},
    {0x0C00, 0x0C7F, "Telugu"},     {0x0C80, 0x0CFF, "Kannada"}, {0x0D00, 0x0D7F, "Malayalam"},
    {0x0D80, 0x0DFF, "Sinhala"},    {0x0600, 0x06FF, "Arabic"},  {0x0400, 0x04FF, "Cyrillic"},
    {0x0041, 0x024F, "Latin"},      {0x0370, 0x03FF, "Greek"},   {0x4E00, 0x9FFF, "Han"},
    {0, 0, NULL}};

/* returns "Script:count;Script:count;..." sorted by count (letters only) */
SHARADA_API char *sharada_detect_script(const char *text)
{
    if (!text) return NULL;
    long counts[32] = {0};
    const char *p = text, *end = text + strlen(text);
    while (p < end) {
        uint32_t cp = utf8_decode(&p, end);
        if (cp < 0x80 && !((cp >= 'a' && cp <= 'z') || (cp >= 'A' && cp <= 'Z'))) continue;
        if (is_indic(cp) && !is_indic_letter(cp)) continue;       /* count letters only */
        for (int s = 0; SCRIPTS[s].name; s++)
            if (cp >= SCRIPTS[s].lo && cp <= SCRIPTS[s].hi) { counts[s]++; break; }
    }
    sb_t o;
    sb_init(&o);
    for (;;) {
        int best = -1;
        for (int s = 0; SCRIPTS[s].name; s++)
            if (counts[s] > 0 && (best < 0 || counts[s] > counts[best])) best = s;
        if (best < 0) break;
        sb_printf(&o, "%s:%ld;", SCRIPTS[best].name, counts[best]);
        counts[best] = 0;
    }
    return sb_detach(&o);
}

/* ------------------------------------------------------------------ */
/* page furniture: running headers, footers and page numbers           */
/* ------------------------------------------------------------------ */
enum { TK_PUNCT, TK_NUMBER, TK_ROMAN, TK_PAGEWORD, TK_WORD };

#define MAX_TOKENS 64

typedef struct {
    size_t s, e;          /* token range in the u32 text (raw, with punctuation) */
    int kind;
    int marker;           /* number written like a list / footnote marker: "1." "1)" */
} token_t;

typedef struct {
    size_t s, e;          /* line range */
    token_t tok[MAX_TOKENS];
    int ntok, meaningful, words, numbers, dandas;
    long letters;
} line_t;

static int is_any_digit(uint32_t c) { return (c >= '0' && c <= '9') || is_indic_digit(c); }

static int is_frame_punct(uint32_t c)
{
    static const uint32_t s[] = {'-', 0x2013, 0x2014, 0x2012, 0x2015, '(', ')', '[', ']', '{', '}',
                                 '.', ',', '|', 0x0964, 0x0965, ':', ';', '*', '_', '~', '\'', '"',
                                 0x2018, 0x2019, 0x201C, 0x201D, '<', '>', '/', '\\', '=', '+',
                                 0xAB, 0xBB, 0xB7, 0x2022, '^', '`', '!', '?', 0};
    for (int i = 0; s[i]; i++) if (s[i] == c) return 1;
    return 0;
}

static int is_line_space(uint32_t c) { return c == ' ' || c == '\t' || c == 0xA0 || c == '\r'; }

/* words used next to a page number: "Page 12", "पृष्ठ १२", "ಪುಟ ೧೨" ... */
static const char *PAGE_WORDS[] = {
    "page", "pg", "p", "pp", "\xE0\xA4\xAA\xE0\xA5\x83\xE0\xA4\xB7\xE0\xA5\x8D\xE0\xA4\xA0", /* पृष्ठ */
    "\xE0\xA4\xAA\xE0\xA5\x83", /* पृ */
    "\xE0\xA4\xAA\xE0\xA5\x83\xE0\xA4\xB7\xE0\xA5\x8D\xE0\xA4\xA0\xE0\xA4\xAE\xE0\xA5\x8D", /* पृष्ठम् */
    "\xE0\xB2\xAA\xE0\xB3\x81\xE0\xB2\x9F", /* ಪುಟ */
    "\xE0\xB0\xAA\xE0\xB1\x81\xE0\xB0\x9F", /* పుట */
    "\xE0\xB0\xAA\xE0\xB1\x87\xE0\xB0\x9C\xE0\xB1\x80", /* పేజీ */
    "\xE0\xAE\xAA\xE0\xAE\x95\xE0\xAF\x8D\xE0\xAE\x95\xE0\xAE\xAE\xE0\xAF\x8D", /* பக்கம் */
    "\xE0\xB4\xAA\xE0\xB5\x87\xE0\xB4\x9C\xE0\xB5\x8D", /* പേജ് */
    "\xE0\xA6\xAA\xE0\xA7\x83\xE0\xA6\xB7\xE0\xA7\x8D\xE0\xA6\xA0\xE0\xA6\xBE", /* পৃষ্ঠা */
    NULL};

static int token_equals(const uint32_t *t, size_t s, size_t e, const char *word)
{
    const char *p = word, *end = word + strlen(word);
    size_t i = s;
    while (p < end && i < e) {
        uint32_t w = utf8_decode(&p, end), c = t[i++];
        if (c >= 'A' && c <= 'Z') c += 32;
        if (c != w) return 0;
    }
    return p == end && i == e;
}

static int classify_token(const uint32_t *t, size_t s, size_t e, int *marker)
{
    size_t a = s, b = e;
    while (a < b && is_frame_punct(t[a])) a++;
    while (b > a && is_frame_punct(t[b - 1])) b--;
    *marker = 0;
    if (a == b) return TK_PUNCT;
    int digits = 1, roman = 1;
    for (size_t i = a; i < b; i++) {
        uint32_t c = t[i];
        if (!is_any_digit(c)) digits = 0;
        if (!(c == 'i' || c == 'v' || c == 'x' || c == 'I' || c == 'V' || c == 'X')) roman = 0;
    }
    if (digits && b - a <= 4) {
        *marker = b < e && (t[b] == '.' || t[b] == ')');
        return TK_NUMBER;
    }
    for (int i = 0; PAGE_WORDS[i]; i++)
        if (token_equals(t, a, b, PAGE_WORDS[i])) return TK_PAGEWORD;
    if (roman && b - a <= 7) return TK_ROMAN;
    return TK_WORD;
}

static void scan_line(const uint32_t *t, size_t s, size_t e, line_t *L)
{
    memset(L, 0, sizeof(*L));
    L->s = s;
    L->e = e;
    size_t i = s;
    while (i < e) {
        while (i < e && is_line_space(t[i])) i++;
        if (i >= e) break;
        size_t ts = i;
        while (i < e && !is_line_space(t[i])) i++;
        if (L->ntok == MAX_TOKENS) { L->meaningful = 999; continue; }   /* far too long */
        token_t *k = &L->tok[L->ntok++];
        k->s = ts;
        k->e = i;
        k->kind = classify_token(t, ts, i, &k->marker);
        if (k->kind != TK_PUNCT) L->meaningful++;
        if (k->kind == TK_NUMBER) L->numbers++;
        if (k->kind == TK_WORD || k->kind == TK_ROMAN) L->words++;
        for (size_t j = ts; j < i; j++) {
            if (!is_any_digit(t[j]) && !is_frame_punct(t[j])) L->letters++;
            if (t[j] == 0x0964) L->dandas++;
            if (t[j] == 0x0965) L->dandas += 2;
        }
    }
}

/* first / last token that is not punctuation; -1 when none */
static int edge_token(const line_t *L, int last)
{
    if (last) {
        for (int i = L->ntok - 1; i >= 0; i--) if (L->tok[i].kind != TK_PUNCT) return i;
    } else {
        for (int i = 0; i < L->ntok; i++) if (L->tok[i].kind != TK_PUNCT) return i;
    }
    return -1;
}

/* the whole line is a page number: "12", "- 12 -", "[१२]", "Page 12", "xiv" */
static int line_is_page_number(const line_t *L)
{
    if (L->meaningful == 0 || L->meaningful > 2) return 0;
    if (L->dandas >= 2) return 0;                       /* "॥ १२ ॥" is a verse number */
    int num = 0, word = 0, roman = 0, other = 0;
    for (int i = 0; i < L->ntok; i++) {
        switch (L->tok[i].kind) {
        case TK_NUMBER: num++; break;
        case TK_PAGEWORD: word++; break;
        case TK_ROMAN: roman++; break;
        case TK_WORD: other++; break;
        default: break;
        }
    }
    if (num == 1 && L->letters <= 2) return 1;          /* number + OCR specks: "१६. च" */
    if (other) return 0;
    if (num == 1 && word <= 1 && !roman) return 1;
    if (roman == 1 && L->meaningful == 1) return 1;
    return 0;
}

/* short line with a page number at one end: "१२  व्युत्पत्तिवादः", "Chapter title 45" */
static int line_number_edge(const line_t *L)
{
    if (L->meaningful < 2 || L->meaningful > 9 || L->letters > 90 || L->dandas >= 2) return -1;
    int a = edge_token(L, 0), b = edge_token(L, 1);
    if (b >= 0 && L->tok[b].kind == TK_NUMBER) return b;
    if (a >= 0 && L->tok[a].kind == TK_NUMBER && !L->tok[a].marker) return a;  /* "1." = footnote */
    return -1;
}

/* letters of a range without digits, punctuation and spaces */
static size_t letters_of(const uint32_t *t, size_t s, size_t e, uint32_t *out, size_t cap)
{
    size_t n = 0;
    for (size_t i = s; i < e && n < cap; i++) {
        uint32_t c = t[i];
        if (is_line_space(c) || is_any_digit(c) || is_frame_punct(c)) continue;
        if (c >= 'A' && c <= 'Z') c += 32;
        out[n++] = c;
    }
    return n;
}

/* Dice similarity of letter bigrams, 0..100 */
static int bigram_similarity(const uint32_t *a, size_t na, const uint32_t *b, size_t nb)
{
    if (na < 2 || nb < 2) return (na == nb && na && a[0] == b[0]) ? 100 : 0;
    size_t ba = na - 1, bb = nb - 1, common = 0;
    unsigned char used[160] = {0};
    for (size_t i = 0; i < ba; i++)
        for (size_t j = 0; j < bb && j < sizeof(used); j++)
            if (!used[j] && a[i] == b[j] && a[i + 1] == b[j + 1]) { used[j] = 1; common++; break; }
    return (int)(200 * common / (ba + bb));
}

/* does the line look like one of the headers / footers seen on other pages? */
static int matches_known(const uint32_t *t, const line_t *L, const uint32_t *known, size_t nk)
{
    uint32_t a[160], b[160];
    size_t na = letters_of(t, L->s, L->e, a, 160);
    if (na < 3) return 0;
    size_t i = 0;
    while (i < nk) {
        size_t s = i;
        while (i < nk && known[i] != '\n') i++;
        size_t nb = letters_of(known, s, i, b, 160);
        i++;
        if (nb >= 3 && bigram_similarity(a, na, b, nb) >= 55) return 1;
    }
    return 0;
}

static int is_header_line(const uint32_t *t, const line_t *L, const uint32_t *known, size_t nk)
{
    if (L->meaningful == 0) return 0;
    if (line_number_edge(L) >= 0 && L->words >= 1) return 1;
    if (L->meaningful <= 9 && L->letters <= 90 && known && matches_known(t, L, known, nk)) return 1;
    return 0;
}

/*
 * Remove the page furniture of one OCR page.
 * flags: SHARADA_FURN_NUMBERS - page numbers (alone, or cut from a header that is kept)
 *        SHARADA_FURN_HEADERS - running headers at the top and footers at the bottom
 * known: running headers/footers seen on other pages of the book, one per line (may be NULL).
 * At most two lines are examined at the top and at the bottom of the page.
 */
SHARADA_API char *sharada_strip_page_furniture(const char *text, int flags, const char *known)
{
    if (!text) return NULL;
    uint32_t *t = NULL, *kn = NULL;
    size_t n = utf8_to_u32(text, strlen(text), &t);
    if (!t) return NULL;
    size_t nk = 0;
    if (known && *known) nk = utf8_to_u32(known, strlen(known), &kn);

    /* line ranges */
    size_t nlines = 1;
    for (size_t i = 0; i < n; i++) if (t[i] == '\n') nlines++;
    size_t *ls = (size_t *)malloc(nlines * sizeof(size_t) * 2);
    char *drop = (char *)calloc(nlines, 1);
    long *cut = (long *)malloc(nlines * sizeof(long));    /* token index to cut, -1 none */
    line_t *L = (line_t *)malloc(sizeof(line_t) * 2);
    if (!ls || !drop || !cut || !L) {
        free(ls); free(drop); free(cut); free(L); free(t); free(kn);
        return NULL;
    }
    size_t li = 0, start = 0;
    for (size_t i = 0; i <= n; i++) {
        if (i == n || t[i] == '\n') {
            ls[2 * li] = start;
            ls[2 * li + 1] = i;
            cut[li] = -1;
            li++;
            start = i + 1;
        }
    }

    /* walk inwards from the top (dir=+1) and the bottom (dir=-1) */
    long top = 0, bottom = (long)nlines - 1;
    for (int side = 0; side < 2; side++) {
        int examined = 0;
        while (examined < 2 && top <= bottom) {
            long idx = side == 0 ? top : bottom;
            scan_line(t, ls[2 * idx], ls[2 * idx + 1], &L[0]);
            if (L[0].ntok == 0 || L[0].meaningful == 0) {        /* blank or pure decoration */
                if (L[0].ntok) drop[idx] = 1;
                if (side == 0) top++; else bottom--;
                continue;
            }
            examined++;
            int gone = 0;
            if ((flags & SHARADA_FURN_NUMBERS) && line_is_page_number(&L[0])) gone = 1;
            else if ((flags & SHARADA_FURN_HEADERS) && is_header_line(t, &L[0], kn, nk)) gone = 1;
            if (gone) {
                drop[idx] = 1;
                if (side == 0) top++; else bottom--;
                continue;
            }
            if (flags & SHARADA_FURN_NUMBERS) {
                int e = line_number_edge(&L[0]);
                if (e >= 0 && L[0].words >= 1) cut[idx] = e;
            }
            break;
        }
    }

    sb_t o;
    sb_init(&o);
    int first = 1;
    for (size_t i = 0; i < nlines; i++) {
        if (drop[i]) continue;
        if (!first) sb_putc(&o, '\n');
        first = 0;
        size_t s = ls[2 * i], e = ls[2 * i + 1];
        if (cut[i] >= 0) {
            scan_line(t, s, e, &L[1]);
            size_t cs = L[1].tok[cut[i]].s, ce = L[1].tok[cut[i]].e;
            while (ce < e && is_line_space(t[ce])) ce++;           /* the gap after it */
            for (size_t j = s; j < e; j++) if (j < cs || j >= ce) sb_put_cp(&o, t[j]);
            continue;
        }
        for (size_t j = s; j < e; j++) sb_put_cp(&o, t[j]);
    }
    free(ls); free(drop); free(cut); free(L); free(t); free(kn);
    return sb_detach(&o);
}
