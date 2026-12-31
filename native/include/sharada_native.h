/*
 * sharada_native.h - public C API of the Sharada Reader native core (sharada_native.dll)
 *
 * All strings are UTF-8. Every function that returns `char *` returns a heap
 * buffer that the caller MUST release with sharada_free(). NULL means failure.
 *
 * Block stream format (used between Python and C):
 *   blocks are separated by RS (0x1E), fields by US (0x1F):
 *       TYPE US LEVEL US ALIGN US FLAGS US TEXT
 *   TYPE  : 'H' heading, 'P' paragraph, 'L' list item, 'T' table, 'B' page break
 *   LEVEL : heading level 1..6 (0 for other blocks)
 *   ALIGN : 'l' left, 'c' center, 'r' right, 'j' justify
 *   FLAGS : bit mask, 1 bold, 2 italic, 4 underline
 *   TEXT  : block text. A table stores rows separated by GS (0x1D) and cells
 *           separated by FS (0x1C). '\n' inside a block is a soft line break.
 */
#ifndef SHARADA_NATIVE_H
#define SHARADA_NATIVE_H

#include <stddef.h>

#ifdef _WIN32
#  define SHARADA_API __declspec(dllexport)
#else
#  define SHARADA_API __attribute__((visibility("default")))
#endif

#define SHARADA_RS 0x1E
#define SHARADA_US 0x1F
#define SHARADA_GS 0x1D
#define SHARADA_FS 0x1C

#define SHARADA_FLAG_BOLD      1
#define SHARADA_FLAG_ITALIC    2
#define SHARADA_FLAG_UNDERLINE 4
#define SHARADA_FLAG_NUMBERED  8      /* list items: a numbered list, not bullets */

/* sharada_analyze_text flags */
#define SHARADA_AT_JOIN_LINES      1
#define SHARADA_AT_HEADINGS        2
#define SHARADA_AT_LISTS           4
#define SHARADA_AT_TABLES          8
#define SHARADA_AT_DEHYPHENATE    16
#define SHARADA_AT_DEFAULT        31
#define SHARADA_AT_KEEP_LINES     32   /* keep the line breaks of paragraphs (no joining) */

/* sharada_clean_ocr_text flags */
#define SHARADA_CLEAN_LIGATURES     1
#define SHARADA_CLEAN_SPACES        2
#define SHARADA_CLEAN_QUOTES        4
#define SHARADA_CLEAN_GARBAGE_LINES 8
#define SHARADA_CLEAN_DEFAULT      11

/* sharada_find_all flags */
#define SHARADA_FIND_MATCH_CASE   1
#define SHARADA_FIND_WHOLE_WORD   2
#define SHARADA_FIND_WILDCARD     4
#define SHARADA_FIND_NO_DIACRITIC 8

/* sharada_preprocess_image flags */
#define SHARADA_IMG_CONTRAST   2
#define SHARADA_IMG_BINARIZE   4
#define SHARADA_IMG_DENOISE    8
#define SHARADA_IMG_AUTOINVERT 16
#define SHARADA_IMG_SHARPEN    32

/* sharada_detect_encoding results */
#define SHARADA_ENC_UTF8     0
#define SHARADA_ENC_UTF8_BOM 1
#define SHARADA_ENC_UTF16LE  2
#define SHARADA_ENC_UTF16BE  3
#define SHARADA_ENC_CP1252   4

#ifdef __cplusplus
extern "C" {
#endif

SHARADA_API const char *sharada_version(void);
SHARADA_API void sharada_free(void *p);

/* exporters (sharada_export.c) */
SHARADA_API char *sharada_export_rtf(const char *blocks, const char *title,
                             const char *font, int font_points);
SHARADA_API char *sharada_export_html(const char *blocks, const char *title,
                              const char *lang, const char *font, int font_points);
SHARADA_API char *sharada_export_text(const char *blocks, int line_width);
SHARADA_API char *sharada_export_markdown(const char *blocks);

/* importers / structure analysis (sharada_rtf.c, sharada_analyze.c) */
SHARADA_API char *sharada_import_rtf(const char *data, size_t len);
SHARADA_API char *sharada_analyze_text(const char *text, int flags);
SHARADA_API char *sharada_clean_ocr_text(const char *text, int flags);
SHARADA_API char *sharada_structure_lines(const char *lines);
SHARADA_API char *sharada_structure_lines_ex(const char *lines, int flags);
SHARADA_API int   sharada_detect_encoding(const unsigned char *data, size_t len);

/* Indian scripts (sharada_indic.c) */
SHARADA_API char *sharada_clean_indic(const char *text);
SHARADA_API char *sharada_detect_script(const char *text);
SHARADA_API int   sharada_text_garbage_score(const char *text);
#define SHARADA_FURN_NUMBERS 1   /* page numbers */
#define SHARADA_FURN_HEADERS 2   /* running headers and footers */
SHARADA_API char *sharada_strip_page_furniture(const char *text, int flags, const char *known);

/* braille (sharada_braille.c): liblouis is loaded at run time.
 * options are "key=value" lines: table, table.<Script> (Latin, Devanagari, Kannada,
 * Telugu, Tamil, Malayalam, Bengali, Gujarati, Gurmukhi, Oriya), width, height (0 = no
 * pages), page_numbers (none|top|bottom), print_pages (none|line|top|both), print_first,
 * first_page, headings (bana|centred|source), para_indent, runover, blank_paragraphs,
 * line_breaks, tables (columns|linear), emphasis, output (brf|unicode), case
 * (upper|lower), formfeed. Table "unicode-braille" = the text already is braille. */
SHARADA_API int         sharada_braille_load(const char *dll_path, const char *table_dir);
SHARADA_API const char *sharada_braille_version(void);
SHARADA_API const char *sharada_braille_error(void);
SHARADA_API char       *sharada_braille_translate(const char *text, const char *options);
SHARADA_API char       *sharada_export_brf(const char *blocks, const char *options);

/* search and text statistics (sharada_search.c) */
SHARADA_API char *sharada_find_all(const char *haystack, const char *needle,
                           int flags, int max_results);
SHARADA_API char *sharada_text_stats(const char *text);
SHARADA_API char *sharada_split_sentences(const char *text);

/* OCR image preparation (sharada_image.c) */
SHARADA_API int    sharada_preprocess_image(const unsigned char *src, int width, int height,
                                    int channels, unsigned char *dst, int flags);
SHARADA_API double sharada_estimate_skew(const unsigned char *gray, int width, int height);

/* secrets (sharada_secure.c) */
SHARADA_API char *sharada_base64_encode(const unsigned char *data, size_t len);
SHARADA_API char *sharada_protect_string(const char *plain);
SHARADA_API char *sharada_unprotect_string(const char *protected_text);

#ifdef __cplusplus
}
#endif

#endif /* SHARADA_NATIVE_H */
