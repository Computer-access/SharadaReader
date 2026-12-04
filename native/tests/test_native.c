/* test_native.c - unit tests for the Sharada Reader native core.
 * Build: see build.cmd (links the sources directly, no DLL needed). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "sharada_native.h"

static int g_run = 0, g_fail = 0;

#define CHECK(cond) do { g_run++; if (!(cond)) { g_fail++; \
    printf("  FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); } } while (0)

#define RS "\x1e"
#define US "\x1f"
#define GS "\x1d"
#define FS "\x1c"

static int contains(const char *h, const char *n) { return h && n && strstr(h, n) != NULL; }

static int count_of(const char *h, const char *n)
{
    int c = 0;
    size_t l = strlen(n);
    for (const char *p = h; p && (p = strstr(p, n)) != NULL; p += l) c++;
    return c;
}

static const char *SAMPLE =
    "H" US "1" US "c" US "0" US "Title & <Intro>" RS
    "P" US "0" US "j" US "1" US "Body text {braces} \\ back" RS
    "L" US "0" US "l" US "0" US "first item" RS
    "L" US "0" US "l" US "0" US "second item" RS
    "T" US "0" US "l" US "0" US "Name" FS "Age" GS "Ravi" FS "30" RS
    "B" US "0" US "l" US "0" US "" RS
    "P" US "0" US "r" US "0" US "\xE0\xB2\x95\xE0\xB2\xA8\xE0\xB3\x8D\xE0\xB2\xA8\xE0\xB2\xA1"; /* Kannada */

static void test_exports(void)
{
    printf("exports\n");
    char *rtf = sharada_export_rtf(SAMPLE, "Doc", "Calibri", 12);
    CHECK(rtf && !strncmp(rtf, "{\\rtf1", 6));
    CHECK(contains(rtf, "\\outlinelevel0"));
    CHECK(contains(rtf, "\\qc"));
    CHECK(contains(rtf, "\\qj"));
    CHECK(contains(rtf, "\\{braces\\}"));
    CHECK(contains(rtf, "\\cell"));
    CHECK(contains(rtf, "\\page"));
    CHECK(contains(rtf, "\\u3221?"));            /* U+0C95 KA */
    sharada_free(rtf);

    char *html = sharada_export_html(SAMPLE, "Doc", "kn", "Nirmala UI", 12);
    CHECK(contains(html, "<html lang=\"kn\">"));
    CHECK(contains(html, "<h1 style=\"text-align:center\">Title &amp; &lt;Intro&gt;</h1>"));
    CHECK(contains(html, "<strong>"));
    CHECK(count_of(html, "<li>") == 2);
    CHECK(count_of(html, "<ul>") == 1);
    CHECK(contains(html, "<th scope=\"col\">Name</th>"));
    CHECK(contains(html, "<td>30</td>"));
    CHECK(contains(html, "aria-label=\"Page 2\""));
    sharada_free(html);

    char *txt = sharada_export_text(SAMPLE, 0);
    CHECK(contains(txt, "Title & <Intro>\n==="));
    CHECK(contains(txt, "  - first item"));
    CHECK(contains(txt, "Name\tAge\nRavi\t30"));
    CHECK(contains(txt, "--- Page 2 ---"));
    sharada_free(txt);

    char *wrapped = sharada_export_text("P" US "0" US "l" US "0" US "aaa bbb ccc ddd eee", 8);
    CHECK(wrapped && !strcmp(wrapped, "aaa bbb\nccc ddd\neee\n\n"));
    sharada_free(wrapped);

    char *md = sharada_export_markdown(SAMPLE);
    CHECK(contains(md, "# Title & <Intro>"));
    CHECK(contains(md, "- first item"));
    CHECK(contains(md, "| Name | Age |\n| --- | --- |\n| Ravi | 30 |"));
    CHECK(contains(md, "**Body text"));
    sharada_free(md);
}

static void test_rtf_import(void)
{
    printf("rtf import\n");
    const char *rtf =
        "{\\rtf1\\ansi\\deff0{\\fonttbl{\\f0 Arial;}}{\\colortbl;\\red0\\green0\\blue0;}"
        "{\\*\\generator Test;}\\fs24"
        "\\pard\\qc\\b\\fs40 Big Title\\b0\\fs24\\par"
        "\\pard Normal paragraph with caf\\'e9 and \\u3221? letter.\\par"
        "\\pard\\outlinelevel1 Second heading\\par"
        "\\pard{\\pntext\\'b7\\tab}first bullet\\par"
        "\\trowd\\cellx1000\\cellx2000\\pard\\intbl A1\\cell B1\\cell\\row"
        "\\trowd\\cellx1000\\cellx2000\\pard\\intbl A2\\cell B2\\cell\\row"
        "\\pard After table\\page Next page\\par}";
    char *b = sharada_import_rtf(rtf, strlen(rtf));
    CHECK(b != NULL);
    CHECK(contains(b, "H" US "1" US "c" US "0" US "Big Title"));
    CHECK(contains(b, "caf\xC3\xA9"));
    CHECK(contains(b, "\xE0\xB2\x95 letter"));
    CHECK(contains(b, "H" US "2" US "l" US "0" US "Second heading"));
    CHECK(contains(b, "L" US "0" US "l" US "0" US "first bullet"));
    CHECK(contains(b, "A1" FS "B1" GS "A2" FS "B2"));
    CHECK(contains(b, "B" US "0"));
    CHECK(contains(b, "Next page"));
    CHECK(!contains(b, "Arial"));
    CHECK(!contains(b, "Test;"));
    sharada_free(b);
}

static void test_analyze(void)
{
    printf("analyze text\n");
    const char *t =
        "CHAPTER ONE\n\n"
        "This is a long paragraph line that has been wrapped by the\n"
        "scanner at a fixed width so it should be joined back into one\n"
        "para-\ngraph by the analyzer.\n\n"
        "2.1 Background Notes\n"
        "- apples\n- oranges\n\n"
        "Name\tAge\tCity\nRavi\t30\tMysuru\nAsha\t25\tHubballi\n"
        "\fPage two text.\n";
    char *b = sharada_analyze_text(t, SHARADA_AT_DEFAULT);
    CHECK(b != NULL);
    CHECK(contains(b, "H" US "1" US "l" US "0" US "CHAPTER ONE"));
    CHECK(contains(b, "wrapped by the scanner at a fixed width"));
    CHECK(contains(b, "into one paragraph by"));
    CHECK(contains(b, "H" US "2" US "l" US "0" US "2.1 Background Notes"));
    CHECK(contains(b, "L" US "0" US "l" US "0" US "apples"));
    CHECK(contains(b, "Name" FS "Age" FS "City" GS "Ravi" FS "30" FS "Mysuru"));
    CHECK(contains(b, "B" US "0" US "l" US "0" US RS "P"));
    CHECK(contains(b, "Page two text."));
    sharada_free(b);

    b = sharada_analyze_text(t, SHARADA_AT_DEFAULT | SHARADA_AT_KEEP_LINES);
    CHECK(b != NULL);
    CHECK(contains(b, "wrapped by the\nscanner at a fixed width so it should be joined back into one\npara-\ngraph"));
    CHECK(contains(b, "H" US "1" US "l" US "0" US "CHAPTER ONE"));
    CHECK(contains(b, "L" US "0" US "l" US "0" US "apples"));
    sharada_free(b);

    char *c = sharada_clean_ocr_text("e\xEF\xAC\x83" "cient  work ,done\r\n|\n~\nreal line   here  \n", SHARADA_CLEAN_DEFAULT);
    CHECK(c && !strcmp(c, "efficient work,done\nreal line   here\n"));
    sharada_free(c);
}

static void test_structure_lines(void)
{
    printf("structure pdf lines\n");
    /* block_id size flags x0 y0 x1 y1 text */
    const char *lines =
        "0" US "24" US "1" US "200" US "50" US "400" US "75" US "Report Title" RS
        "1" US "11" US "0" US "72" US "100" US "523" US "112" US "This is the first line of a justified" RS
        "1" US "11" US "0" US "72" US "113" US "523" US "125" US "paragraph which continues on the sec-" RS
        "1" US "11" US "0" US "72" US "126" US "300" US "138" US "ond line and ends here." RS
        "2" US "16" US "1" US "72" US "150" US "250" US "168" US "Methods" RS
        "3" US "11" US "0" US "72" US "180" US "400" US "192" US "\xE2\x80\xA2 a bullet point" RS
        "4" US "11" US "64" US "72" US "200" US "523" US "260" US "a" FS "b" GS "c" FS "d" RS
        "5" US "11" US "0" US "400" US "300" US "523" US "312" US "Right side";
    char *b = sharada_structure_lines(lines);
    CHECK(b != NULL);
    CHECK(contains(b, "H" US "1" US "c" US "0" US "Report Title"));
    CHECK(contains(b, "P" US "0" US "j" US "0" US "This is the first line"));
    CHECK(contains(b, "the second line"));
    CHECK(contains(b, "H" US "2" US "l" US "0" US "Methods"));
    CHECK(contains(b, "L" US "0" US "l" US "0" US "a bullet point"));
    CHECK(contains(b, "T" US "0" US "l" US "0" US "a" FS "b" GS "c" FS "d"));
    CHECK(contains(b, "P" US "0" US "r" US "0" US "Right side"));
    sharada_free(b);

    /* keep the lines as in the document */
    b = sharada_structure_lines_ex(lines, SHARADA_AT_KEEP_LINES);
    CHECK(b != NULL);
    CHECK(contains(b, "This is the first line of a justified\nparagraph which continues on the sec-\nond line"));
    CHECK(contains(b, "H" US "1" US "c" US "0" US "Report Title"));
    sharada_free(b);
}

static void test_search(void)
{
    printf("search\n");
    char *r = sharada_find_all("The cat sat on the Cathedral mat.", "cat", 0, 0);
    CHECK(r && !strcmp(r, "4,3;19,3;"));
    sharada_free(r);
    r = sharada_find_all("The cat sat on the Cathedral mat.", "cat", SHARADA_FIND_WHOLE_WORD, 0);
    CHECK(r && !strcmp(r, "4,3;"));
    sharada_free(r);
    r = sharada_find_all("The cat sat", "Cat", SHARADA_FIND_MATCH_CASE, 0);
    CHECK(r && !strcmp(r, ""));
    sharada_free(r);
    r = sharada_find_all("color colour", "col*r", SHARADA_FIND_WILDCARD, 0);
    CHECK(r && !strcmp(r, "0,5;6,6;"));
    sharada_free(r);
    r = sharada_find_all("Caf\xC3\xA9 cafe", "cafe", SHARADA_FIND_NO_DIACRITIC, 0);
    CHECK(r && !strcmp(r, "0,4;5,4;"));
    sharada_free(r);
    /* Kannada: offsets are in code points */
    r = sharada_find_all("\xE0\xB2\x95\xE0\xB2\xA8\xE0\xB3\x8D\xE0\xB2\xA8\xE0\xB2\xA1 x \xE0\xB2\xA8",
                     "\xE0\xB2\xA8", 0, 0);
    CHECK(r && !strcmp(r, "1,1;3,1;8,1;"));
    sharada_free(r);

    char *s = sharada_split_sentences("Dr. Rao came. He left! Did he? Yes\nNew line");
    CHECK(s && !strcmp(s, "0,13;14,8;23,7;31,3;35,8;"));
    sharada_free(s);

    char *st = sharada_text_stats("One two three. Four five!\n\nSix\n");
    CHECK(contains(st, "words=6"));
    CHECK(contains(st, "sentences=3"));
    CHECK(contains(st, "paragraphs=2"));
    sharada_free(st);
}

static void test_image(void)
{
    printf("image\n");
    int w = 64, h = 32;
    unsigned char *rgb = (unsigned char *)malloc((size_t)w * h * 3);
    unsigned char *g = (unsigned char *)malloc((size_t)w * h);
    for (int i = 0; i < w * h; i++) {
        int dark = (i % w) > 20 && (i % w) < 40;
        rgb[i * 3] = rgb[i * 3 + 1] = rgb[i * 3 + 2] = (unsigned char)(dark ? 60 : 200);
    }
    int thr = sharada_preprocess_image(rgb, w, h, 3, g, SHARADA_IMG_BINARIZE);
    CHECK(thr >= 60 && thr < 200);
    CHECK(g[30] == 0 && g[5] == 255);

    /* dark background gets inverted */
    for (int i = 0; i < w * h * 3; i++) rgb[i] = 20;
    sharada_preprocess_image(rgb, w, h, 3, g, SHARADA_IMG_AUTOINVERT);
    CHECK(g[0] == 235);
    free(rgb);
    free(g);

    /* skew: draw lines with slope 2 degrees */
    int W = 400, H = 300;
    unsigned char *img = (unsigned char *)malloc((size_t)W * H);
    memset(img, 255, (size_t)W * H);
    for (int line = 0; line < 8; line++)
        for (int x = 20; x < 380; x++) {
            int y = 30 + line * 30 + (int)(x * 0.0349);
            for (int t = 0; t < 3; t++) if (y + t < H) img[(y + t) * W + x] = 0;
        }
    double sk = sharada_estimate_skew(img, W, H);
    CHECK(sk > 1.5 && sk < 2.5);
    free(img);
}

static void expect_clean(const char *in, const char *want, int line)
{
    char *got = sharada_clean_indic(in);
    g_run++;
    if (!got || strcmp(got, want) != 0) {
        g_fail++;
        printf("  FAIL %s:%d: clean_indic gave [%s] want [%s]\n", __FILE__, line, got ? got : "NULL", want);
    }
    sharada_free(got);
}
#define CLEAN(in, want) expect_clean(in, want, __LINE__)

static void test_indic(void)
{
    printf("indic\n");
    /* Malayalam chillu: LLA + VIRAMA + ZWJ -> CHILLU LL */
    CLEAN("\xE0\xB4\x99\xE0\xB5\xBE \xE0\xB4\xB3\xE0\xB5\x8D\xE2\x80\x8D x",
          "\xE0\xB4\x99\xE0\xB5\xBE \xE0\xB5\xBE x");
    /* Tamil: ZWNJ after word-final virama removed */
    CLEAN("\xE0\xAE\xA4\xE0\xAE\xAE\xE0\xAE\xBF\xE0\xAE\xB4\xE0\xAF\x8D\xE2\x80\x8C \xE0\xAE\x89",
          "\xE0\xAE\xA4\xE0\xAE\xAE\xE0\xAE\xBF\xE0\xAE\xB4\xE0\xAF\x8D \xE0\xAE\x89");
    /* Kannada: digit zero / ASCII 0 after a letter -> anusvara; real digits kept */
    CLEAN("\xE0\xB2\x92\xE0\xB3\xA6\xE0\xB2\xA6\xE0\xB3\x81", "\xE0\xB2\x92\xE0\xB2\x82\xE0\xB2\xA6\xE0\xB3\x81");
    CLEAN("\xE0\xB2\x92" "0" "\xE0\xB2\xA6\xE0\xB3\x81", "\xE0\xB2\x92\xE0\xB2\x82\xE0\xB2\xA6\xE0\xB3\x81");
    CLEAN("\xE0\xB3\xA7\xE0\xB3\xA6 \xE0\xB3\xA6", "\xE0\xB3\xA7\xE0\xB3\xA6 \xE0\xB3\xA6");
    /* space before a virama removed */
    CLEAN("\xE0\xB2\x95 \xE0\xB3\x8D\xE0\xB2\xA8", "\xE0\xB2\x95\xE0\xB3\x8D\xE0\xB2\xA8");
    /* dandas */
    CLEAN("\xE0\xA4\x9C\xE0\xA4\xAF\xE0\xA4\xA4\xE0\xA5\x87 |", "\xE0\xA4\x9C\xE0\xA4\xAF\xE0\xA4\xA4\xE0\xA5\x87 \xE0\xA5\xA4");
    CLEAN("\xE0\xA4\x9C\xE0\xA4\xAF||", "\xE0\xA4\x9C\xE0\xA4\xAF\xE0\xA5\xA5");
    CLEAN("\xE0\xA4\x9C\xE0\xA4\xAF\xE0\xA5\xA4\xE0\xA5\xA4", "\xE0\xA4\x9C\xE0\xA4\xAF\xE0\xA5\xA5");
    /* stray symbols between Indic words, but not in English text */
    CLEAN("\xE0\xB2\x95\xE0\xB2\xA8 * \xE0\xB2\xAD\xE0\xB2\xBE", "\xE0\xB2\x95\xE0\xB2\xA8 \xE0\xB2\xAD\xE0\xB2\xBE");
    CLEAN("\xE0\xB2\x95\xE0\xB2\xA8 _\n\xE0\xB2\xAD", "\xE0\xB2\x95\xE0\xB2\xA8\n\xE0\xB2\xAD");
    CLEAN("a * b (c)", "a * b (c)");
    /* junk glued to Indic words is stripped, brackets around Latin/digits are kept */
    CLEAN("[\xE0\xB0\xAA\xE0\xB0\xA4\xE0\xB0\xBF \xE0\xB0\xAA_", "\xE0\xB0\xAA\xE0\xB0\xA4\xE0\xB0\xBF \xE0\xB0\xAA");
    CLEAN("[1] [a]", "[1] [a]");
    /* decoration line from an ornamental border is dropped, real lines kept */
    CLEAN("\xE0\xA4\x95\xE0\xA4\xBE\n^^ ~^ ^ 5 ^-^ ^^ ^+ ^ ^^\n\xE0\xA4\x9C\xE0\xA4\xAF",
          "\xE0\xA4\x95\xE0\xA4\xBE\n\xE0\xA4\x9C\xE0\xA4\xAF");
    CLEAN("a + b = c; (x)", "a + b = c; (x)");
    /* doubled vowel sign, dotted circle */
    CLEAN("\xE0\xA4\x95\xE0\xA4\xBF\xE0\xA4\xBF\xE2\x97\x8C", "\xE0\xA4\x95\xE0\xA4\xBF");

    /* garbled legacy-font text vs real text */
    int nudi = sharada_text_garbage_score("PÀ£ÀßqÀ ¨sÁµÉ ¸ÀAWÀ ªÀÄvÀÄÛ PÀ£ÁðlPÀ gÁdå");
    int kruti = sharada_text_garbage_score("Hkkjr ,d fo'kky ns'k gSA ;gk¡ vusd Hkk\"kk,¡ cksyh tkrh gSaA");
    int english = sharada_text_garbage_score("The PDF file was printed from Microsoft Word by Ravi in 2024.");
    int kannada = sharada_text_garbage_score("\xE0\xB2\x95\xE0\xB2\xA8 \xE0\xB2\x95\xE0\xB2\xA8 "
                                         "\xE0\xB2\x95\xE0\xB2\xA8 \xE0\xB2\x95\xE0\xB2\xA8 \xE0\xB2\x95\xE0\xB2\xA8");
    CHECK(nudi >= 60);
    CHECK(kruti >= 40);
    CHECK(english >= 0 && english < 15);
    CHECK(kannada == 0);
    CHECK(sharada_text_garbage_score("too short") == -1);

    char *s = sharada_detect_script("\xE0\xB2\x95\xE0\xB2\xA8\xE0\xB3\x8D\xE0\xB2\xA8\xE0\xB2\xA1 ab");
    CHECK(s && !strcmp(s, "Kannada:4;Latin:2;"));
    sharada_free(s);
}

static void expect_furn(const char *in, int flags, const char *known, const char *want, int line)
{
    char *got = sharada_strip_page_furniture(in, flags, known);
    g_run++;
    if (!got || strcmp(got, want) != 0) {
        g_fail++;
        printf("  FAIL %s:%d: strip_page_furniture gave [%s] want [%s]\n", __FILE__, line,
               got ? got : "NULL", want);
    }
    sharada_free(got);
}
#define FURN(in, flags, known, want) expect_furn(in, flags, known, want, __LINE__)
#define BODY1 "one two three four five six seven eight nine ten eleven"
#define BODY2 "the second line of the body text is also quite long here"

static void test_furniture(void)
{
    printf("page furniture\n");
    const int N = SHARADA_FURN_NUMBERS, H = SHARADA_FURN_HEADERS, B = N | H;
    /* header with page number at the top, number alone at the bottom */
    FURN("Chapter Title 45\n" BODY1 "\n" BODY2 "\n- 45 -", B, NULL, BODY1 "\n" BODY2);
    /* numbers only: the number is cut from the header, the header stays */
    FURN("Chapter Title 45\n" BODY1 "\n45", N, NULL, "Chapter Title \n" BODY1);
    FURN("12  The Book\n" BODY1, N, NULL, "The Book\n" BODY1);
    /* nothing removed when both are off */
    FURN("Chapter Title 45\n" BODY1 "\n45", 0, NULL, "Chapter Title 45\n" BODY1 "\n45");
    /* headers only: a lone page number stays */
    FURN(BODY1 "\n[ 7 ]", H, NULL, BODY1 "\n[ 7 ]");
    /* Devanagari digits and "Page 3" */
    FURN(BODY1 "\n\xE0\xA5\xA7\xE0\xA5\xA8", N, NULL, BODY1);
    FURN("Page 3\n" BODY1, N, NULL, BODY1);
    /* header without a number is removed only when it repeats on other pages (OCR variant) */
    FURN("Vyutpattivadah\n" BODY1, B, NULL, "Vyutpattivadah\n" BODY1);
    FURN("Vyutpattivada:\n" BODY1, B, "x\nVyutpattivadah\n", BODY1);
    /* a footnote "1. ..." at the bottom is not a footer; a chapter title is not a header */
    FURN(BODY1 "\n1. see the commentary", B, NULL, BODY1 "\n1. see the commentary");
    FURN("Second Chapter\n" BODY1, B, "Vyutpattivadah", "Second Chapter\n" BODY1);
    /* decoration line and garbage-number header before the body */
    FURN("| 16 . ca\n~\n" BODY1, B, NULL, BODY1);
    FURN("16. c\n" BODY1, N, NULL, BODY1);
    /* a verse number "॥ १२ ॥" at the page edge is text, not a page number */
    FURN(BODY1 "\n\xE0\xA5\xA5 \xE0\xA5\xA7\xE0\xA5\xA8 \xE0\xA5\xA5", B, NULL,
         BODY1 "\n\xE0\xA5\xA5 \xE0\xA5\xA7\xE0\xA5\xA8 \xE0\xA5\xA5");
    /* long body lines are never removed */
    FURN(BODY1 " 12", B, NULL, BODY1 " 12");
}

static void test_secure(void)
{
    printf("secure\n");
    char *b = sharada_base64_encode((const unsigned char *)"hello", 5);
    CHECK(b && !strcmp(b, "aGVsbG8="));
    sharada_free(b);
    char *p = sharada_protect_string("my-secret-key");
    CHECK(p && (strncmp(p, "dpapi:", 6) == 0 || strncmp(p, "b64:", 4) == 0));
    char *u = sharada_unprotect_string(p);
    CHECK(u && !strcmp(u, "my-secret-key"));
    sharada_free(p);
    sharada_free(u);
}

static void test_encoding(void)
{
    printf("encoding\n");
    const unsigned char bom[] = {0xEF, 0xBB, 0xBF, 'a'};
    const unsigned char le[] = {'a', 0, 'b', 0, 'c', 0, 'd', 0};
    const unsigned char utf[] = {'k', 0xE0, 0xB2, 0x95};
    const unsigned char ansi[] = {'c', 'a', 'f', 0xE9};
    CHECK(sharada_detect_encoding(bom, sizeof bom) == SHARADA_ENC_UTF8_BOM);
    CHECK(sharada_detect_encoding(le, sizeof le) == SHARADA_ENC_UTF16LE);
    CHECK(sharada_detect_encoding(utf, sizeof utf) == SHARADA_ENC_UTF8);
    CHECK(sharada_detect_encoding(ansi, sizeof ansi) == SHARADA_ENC_CP1252);
}

/* braille layout with the "unicode-braille" pseudo table: ASCII letters are read as
 * braille ASCII, so "abc" is the cells A B C and the expected BRF is easy to write */
static void brf_case(int line, const char *blocks, const char *opts, const char *want)
{
    char full[512];
    snprintf(full, sizeof full, "table=unicode-braille\n%s", opts);
    char *got = sharada_export_brf(blocks, full);
    g_run++;
    if (!got || strcmp(got, want)) {
        g_fail++;
        printf("  FAIL %s:%d: export_brf gave [%s] want [%s]\n", __FILE__, line,
               got ? got : "NULL", want);
    }
    sharada_free(got);
}
#define BRF_CASE(b, o, w) brf_case(__LINE__, b, o, w)
#define PB(t) "P" US "0" US "l" US "0" US t
#define CONT "width=12\nheight=0\n"

static void test_braille(void)
{
    printf("braille\n");
    /* paragraph in cell 3, runover cell 1, braille page number at the bottom right */
    BRF_CASE(PB("abc def ghi jkl mno"), "width=12\nheight=5\nprint_pages=none\n",
             "  ABC DEF\r\nGHI JKL MNO\r\n\r\n\r\n          #A\r\n\f");
    /* BANA level 1 heading: centred, blank line after */
    BRF_CASE("H" US "1" US "l" US "0" US "abc" RS PB("def"), CONT,
             "    ABC\r\n\r\n  DEF\r\n");
    /* cell 5 heading */
    BRF_CASE("H" US "2" US "l" US "0" US "abc", CONT, "    ABC\r\n");
    /* heading kept as printed (right aligned) */
    BRF_CASE("H" US "2" US "r" US "0" US "abc", CONT "headings=source\n", "         ABC\r\n");
    /* right-aligned and centred paragraphs keep their alignment */
    BRF_CASE("P" US "0" US "r" US "0" US "abc", CONT, "         ABC\r\n");
    BRF_CASE("P" US "0" US "c" US "0" US "ab", CONT, "     AB\r\n");
    /* print page change line: dots 36 then the print page number */
    BRF_CASE(PB("abc") RS "B" US "0" US "l" US "0" US "2" RS PB("def"), CONT,
             "  ABC\r\n----------#B\r\n  DEF\r\n");
    /* tables: columns when they fit, else linear */
    BRF_CASE("T" US "0" US "l" US "0" US "ab" FS "c" GS "d" FS "ef", CONT, "AB  C\r\nD   EF\r\n");
    BRF_CASE("T" US "0" US "l" US "0" US "ab" FS "c" GS "d" FS "ef", CONT "tables=linear\n",
             "AB 3 C\r\nD 3 EF\r\n");
    /* list item 1-3, verse lines kept */
    BRF_CASE("L" US "0" US "l" US "0" US "abc def ghi", "width=8\nheight=0\n", "ABC DEF\r\n  GHI\r\n");
    BRF_CASE(PB("abc def\nghi"), "width=20\nheight=0\n", "ABC DEF\r\nGHI\r\n");
    BRF_CASE(PB("abc def\nghi"), "width=20\nheight=0\nline_breaks=0\n", "  ABC DEF GHI\r\n");
    /* number at the top right, lower-case braille ASCII */
    BRF_CASE(PB("abc"), "width=12\nheight=3\npage_numbers=top\nprint_pages=none\ncase=lower\n",
             "  abc     #a\r\n\f");
    /* text beside the page number only when the word fits with 3 blank cells */
    BRF_CASE(PB("aa bb cc dd ee ff gg"), "width=10\nheight=3\nprint_pages=none\n",
             "  AA BB CC\r\nDD EE FF\r\nGG      #A\r\n\f");
    /* two braille pages, numbered #A #B */
    BRF_CASE(PB("aa bb cc dd ee ff gggggg"), "width=10\nheight=3\nprint_pages=none\n",
             "  AA BB CC\r\nDD EE FF\r\n        #A\r\n\fGGGGGG\r\n\r\n        #B\r\n\f");
    /* print page number at the top right of every braille page */
    BRF_CASE(PB("aa bb cc dd ee ff gg") RS "B" US "0" US "l" US "0" US "7" RS PB("hh"),
             "width=20\nheight=2\nprint_pages=top\npage_numbers=none\n",
             "  AA BB CC DD     #A\r\nEE FF GG\r\n\f  HH              #G\r\n\f");
    /* Unicode braille output */
    BRF_CASE(PB("ab"), "width=10\nheight=0\noutput=unicode\n",
             "\xE2\xA0\x80\xE2\xA0\x80\xE2\xA0\x81\xE2\xA0\x83\r\n");
    char *u = sharada_braille_translate("abc\nd", "table=unicode-braille");
    CHECK(u && !strcmp(u, "\xE2\xA0\x81\xE2\xA0\x83\xE2\xA0\x89\n\xE2\xA0\x99"));
    sharada_free(u);

    /* real translation, when liblouis is there (data\liblouis, made by build.cmd) */
    const char *dll = getenv("SHARADA_LIBLOUIS");
    if (!dll) dll = "data\\liblouis\\liblouis.dll";
    char tables[600];
    snprintf(tables, sizeof tables, "%.*s\\tables",
             (int)(strrchr(dll, '\\') ? strrchr(dll, '\\') - dll : 0), dll);
    if (!sharada_braille_load(dll, tables)) {
        printf("  (liblouis not found: %s - translation tests skipped)\n", sharada_braille_error());
        CHECK(sharada_braille_version() == NULL);
        CHECK(sharada_export_brf(PB("abc"), "table=en-ueb-g2.ctb") == NULL);
        return;
    }
    printf("  liblouis %s\n", sharada_braille_version());
    char *g2 = sharada_export_brf(PB("The knowledge"), "table=en-ueb-g2.ctb\nheight=0");
    CHECK(g2 && !strcmp(g2, "  ,! K\r\n"));          /* contracted: "the" "knowledge" */
    sharada_free(g2);
    /* Kannada (Bharati braille) + English grade 2 in one paragraph */
    char *kn = sharada_export_brf(PB("\xE0\xB2\x95\xE0\xB2\xA8\xE0\xB3\x8D\xE0\xB2\xA8\xE0\xB2\xA1 the"),
                              "table=en-ueb-g2.ctb\ntable.Kannada=ka-in-g1.utb\nheight=0");
    CHECK(kn && !strcmp(kn, "  K@NN$ !\r\n"));
    sharada_free(kn);
    /* Sanskrit verse: dandas and Devanagari digits */
    char *sa = sharada_braille_translate("\xE0\xA5\xA5 \xE0\xA5\xA7\xE0\xA5\xA8 \xE0\xA5\xA5",
                                     "table.Devanagari=sa-in-g1.utb\ntable=en-ueb-g1.ctb");
    CHECK(sa && !strcmp(sa, "\xE2\xA0\xB2\xE2\xA0\xB2\xE2\xA0\x80\xE2\xA0\xBC\xE2\xA0\x81\xE2\xA0\x83"
                            "\xE2\xA0\x80\xE2\xA0\xB2\xE2\xA0\xB2"));
    sharada_free(sa);
    CHECK(sharada_export_brf(PB("abc"), "table=no-such-table.ctb") == NULL);
    CHECK(sharada_braille_error()[0] != 0);
}

int main(void)
{
    printf("Sharada Reader native core %s tests\n", sharada_version());
    test_exports();
    test_rtf_import();
    test_analyze();
    test_structure_lines();
    test_search();
    test_image();
    test_indic();
    test_furniture();
    test_secure();
    test_encoding();
    test_braille();
    printf("\n%d checks, %d failed\n", g_run, g_fail);
    return g_fail ? 1 : 0;
}
