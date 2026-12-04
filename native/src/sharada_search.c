/* sharada_search.c - advanced find, text statistics and sentence splitting.
 *
 * All offsets returned to the caller are Unicode code point offsets, which
 * match Python str indices. Results are "start,len;start,len;..." strings.
 */
#include <stdlib.h>
#include <string.h>
#include "sharada_internal.h"

/* fold a code point array; map[i] holds the original index of folded[i] */
static size_t fold_array(const uint32_t *src, size_t n, int flags,
                         uint32_t **out, size_t **map)
{
    uint32_t *f = (uint32_t *)malloc((n + 1) * sizeof(uint32_t));
    size_t *m = map ? (size_t *)malloc((n + 1) * sizeof(size_t)) : NULL;
    size_t k = 0;
    if (!f || (map && !m)) { free(f); free(m); *out = NULL; return 0; }
    for (size_t i = 0; i < n; i++) {
        uint32_t cp = src[i];
        if (flags & SHARADA_FIND_NO_DIACRITIC) {
            cp = fold_diacritic_cp(cp);
            if (cp == 0) continue;               /* dropped combining mark */
        }
        if (!(flags & SHARADA_FIND_MATCH_CASE)) cp = fold_case_cp(cp);
        f[k] = cp;
        if (m) m[k] = i;
        k++;
    }
    f[k] = 0;
    if (m) m[k] = n;
    *out = f;
    if (map) *map = m;
    return k;
}

/* lazy wildcard match of p[j..] at t[i..]; returns end index or -1.
 * '*' = any run of characters on the same line, '?' = one character */
static long wild_match(const uint32_t *t, size_t n, size_t i,
                       const uint32_t *p, size_t m, size_t j)
{
    while (j < m) {
        if (p[j] == '*') {
            while (j < m && p[j] == '*') j++;
            if (j == m) return (long)i;
            for (size_t k = i; k <= n; k++) {
                long r = wild_match(t, n, k, p, m, j);
                if (r >= 0) return r;
                if (k < n && t[k] == '\n') break;
            }
            return -1;
        }
        if (i >= n) return -1;
        if (p[j] == '?') {
            if (t[i] == '\n') return -1;
        } else if (p[j] != t[i]) {
            return -1;
        }
        i++;
        j++;
    }
    return (long)i;
}

SHARADA_API char *sharada_find_all(const char *haystack, const char *needle, int flags, int max_results)
{
    if (!haystack || !needle) return NULL;
    uint32_t *H = NULL, *N = NULL, *FH = NULL, *FN = NULL;
    size_t *map = NULL;
    size_t n = utf8_to_u32(haystack, strlen(haystack), &H);
    size_t m = utf8_to_u32(needle, strlen(needle), &N);
    sb_t o;
    sb_init(&o);
    if (!H || !N) goto done;
    size_t fn = fold_array(H, n, flags, &FH, &map);
    size_t fm = fold_array(N, m, flags, &FN, NULL);
    if (!FH || !FN || fm == 0) goto done;
    if (max_results <= 0) max_results = 100000;

    int count = 0;
    for (size_t i = 0; i < fn && count < max_results; i++) {
        long e;
        if (flags & SHARADA_FIND_WILDCARD) {
            if (FN[0] != '*' && FN[0] != '?' && FN[0] != FH[i]) continue;
            e = wild_match(FH, fn, i, FN, fm, 0);
        } else {
            if (FH[i] != FN[0] || i + fm > fn) continue;
            e = memcmp(FH + i, FN, fm * sizeof(uint32_t)) == 0 ? (long)(i + fm) : -1;
        }
        if (e <= (long)i) continue;
        size_t start = map[i];
        size_t stop = (size_t)e < fn ? map[e] : n;
        if (flags & SHARADA_FIND_WHOLE_WORD) {
            if (start > 0 && is_word_cp(H[start - 1]) && is_word_cp(H[start])) continue;
            if (stop < n && is_word_cp(H[stop]) && stop > 0 && is_word_cp(H[stop - 1])) continue;
        }
        sb_printf(&o, "%zu,%zu;", start, stop - start);
        count++;
        i = (size_t)e - 1;
    }
done:
    free(H); free(N); free(FH); free(FN); free(map);
    return sb_detach(&o);
}

static int is_terminal(uint32_t cp)
{
    return cp == '.' || cp == '!' || cp == '?' || cp == 0x0964 || cp == 0x0965 ||
           cp == 0x3002 || cp == 0x061F;
}

/* true if the word ending at index e (exclusive) is a common abbreviation */
static int is_abbreviation(const uint32_t *t, size_t e)
{
    static const char *abbr[] = {"mr", "mrs", "ms", "dr", "st", "prof", "sr", "jr", "vs",
                                 "etc", "no", "fig", "eg", "ie", "inc", "ltd", "co", NULL};
    size_t s = e;
    while (s > 0 && (is_word_cp(t[s - 1]) || t[s - 1] == '.')) s--;
    size_t len = e - s;
    if (len == 1 && is_upper_cp(t[s])) return 1;        /* initials: "J. Smith" */
    if (len == 0 || len > 5) return 0;
    char w[8];
    size_t k = 0;
    for (size_t i = s; i < e && k < 7; i++) {
        if (t[i] == '.') continue;
        if (t[i] > 127) return 0;
        w[k++] = (char)fold_case_cp(t[i]);
    }
    w[k] = '\0';
    for (int i = 0; abbr[i]; i++) if (!strcmp(w, abbr[i])) return 1;
    return 0;
}

SHARADA_API char *sharada_split_sentences(const char *text)
{
    if (!text) return NULL;
    uint32_t *T = NULL;
    size_t n = utf8_to_u32(text, strlen(text), &T);
    sb_t o;
    sb_init(&o);
    if (!T) return sb_detach(&o);
    size_t i = 0;
    while (i < n) {
        while (i < n && is_space_cp(T[i])) i++;
        if (i >= n) break;
        size_t start = i, end = n;
        for (size_t k = i; k < n; k++) {
            if (T[k] == '\n') { end = k; break; }
            if (is_terminal(T[k])) {
                size_t q = k + 1;
                while (q < n && (is_terminal(T[q]) || T[q] == '"' || T[q] == '\'' ||
                                 T[q] == ')' || T[q] == 0x201D || T[q] == 0x2019)) q++;
                if (q >= n || is_space_cp(T[q])) {
                    if (T[k] == '.' && is_abbreviation(T, k)) continue;
                    end = q;
                    break;
                }
            }
        }
        size_t e2 = end;
        while (e2 > start && is_space_cp(T[e2 - 1])) e2--;
        if (e2 > start) sb_printf(&o, "%zu,%zu;", start, e2 - start);
        i = end;
    }
    free(T);
    return sb_detach(&o);
}

SHARADA_API char *sharada_text_stats(const char *text)
{
    if (!text) return NULL;
    uint32_t *T = NULL;
    size_t n = utf8_to_u32(text, strlen(text), &T);
    size_t chars = 0, nospace = 0, words = 0, sentences = 0, lines = 0, paras = 0;
    int in_word = 0, line_has_text = 0, sentence_open = 0;
    for (size_t i = 0; T && i < n; i++) {
        uint32_t cp = T[i];
        if (cp == '\r') continue;
        if (cp != '\n') chars++;
        if (!is_space_cp(cp)) nospace++;
        int w = is_word_cp(cp);
        if (w && !in_word) { words++; sentence_open = 1; }
        in_word = w;
        if (cp == '\n') {
            lines++;
            if (line_has_text) paras++;
            line_has_text = 0;
            if (sentence_open) { sentences++; sentence_open = 0; }
            continue;
        }
        if (!is_space_cp(cp)) line_has_text = 1;
        if (is_terminal(cp) && sentence_open && (i + 1 >= n || is_space_cp(T[i + 1]))) {
            sentences++;
            sentence_open = 0;
        }
    }
    if (n && T[n - 1] != '\n') lines++;
    if (line_has_text) paras++;
    if (sentence_open) sentences++;
    free(T);
    sb_t o;
    sb_init(&o);
    double minutes = words / 180.0;
    int whole = (int)minutes, tenth = (int)((minutes - whole) * 10 + 0.5);
    if (tenth == 10) { whole++; tenth = 0; }
    sb_printf(&o, "characters=%zu\ncharacters_no_spaces=%zu\nwords=%zu\nsentences=%zu\n"
                  "paragraphs=%zu\nlines=%zu\nreading_minutes=%d.%d\n",
              chars, nospace, words, sentences, paras, lines, whole, tenth);
    return sb_detach(&o);
}
