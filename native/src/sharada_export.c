/* sharada_export.c - write block streams as RTF, HTML, plain text and Markdown */
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include "sharada_internal.h"

/* heading size factors (percent of body size) for levels 1..6 */
static const int heading_pct[7] = {100, 170, 140, 120, 110, 105, 100};

static char align_or_default(char a)
{
    return (a == 'c' || a == 'r' || a == 'j') ? a : 'l';
}

/* ================================================================== */
/* RTF                                                                 */
/* ================================================================== */
static void rtf_escape(sb_t *o, const char *s)
{
    const char *end = s + strlen(s);
    while (s < end) {
        uint32_t cp = utf8_decode(&s, end);
        switch (cp) {
        case '\\': sb_puts(o, "\\\\"); break;
        case '{':  sb_puts(o, "\\{"); break;
        case '}':  sb_puts(o, "\\}"); break;
        case '\n': sb_puts(o, "\\line "); break;
        case '\t': sb_puts(o, "\\tab "); break;
        case '\r': break;
        default:
            if (cp < 0x80) sb_putc(o, (char)cp);
            else if (cp <= 0xFFFF) sb_printf(o, "\\u%d?", (int)(int16_t)(uint16_t)cp);
            else {
                uint32_t v = cp - 0x10000;
                uint16_t hi = (uint16_t)(0xD800 + (v >> 10));
                uint16_t lo = (uint16_t)(0xDC00 + (v & 0x3FF));
                sb_printf(o, "\\u%d?\\u%d?", (int)(int16_t)hi, (int)(int16_t)lo);
            }
        }
    }
}

static void rtf_align(sb_t *o, char a)
{
    switch (align_or_default(a)) {
    case 'c': sb_puts(o, "\\qc"); break;
    case 'r': sb_puts(o, "\\qr"); break;
    case 'j': sb_puts(o, "\\qj"); break;
    default:  sb_puts(o, "\\ql"); break;
    }
}

static void rtf_table(sb_t *o, char *text, int fs)
{
    char **rows;
    int nrows = split_inplace(text, SHARADA_GS, &rows);
    for (int r = 0; r < nrows; r++) {
        char **cells;
        int ncells = split_inplace(rows[r], SHARADA_FS, &cells);
        if (ncells < 1) { free(cells); continue; }
        int width = 9360 / ncells;
        sb_puts(o, "\\trowd\\trgaph108\\trleft0");
        if (r == 0) sb_puts(o, "\\trhdr");
        for (int c = 0; c < ncells; c++)
            sb_printf(o, "\\clbrdrt\\brdrs\\brdrw10\\clbrdrl\\brdrs\\brdrw10"
                         "\\clbrdrb\\brdrs\\brdrw10\\clbrdrr\\brdrs\\brdrw10\\cellx%d",
                      width * (c + 1));
        sb_puts(o, "\n");
        for (int c = 0; c < ncells; c++) {
            sb_printf(o, "\\pard\\plain\\af1\\intbl\\fs%d%s ", fs, r == 0 ? "\\b" : "");
            rtf_escape(o, cells[c]);
            sb_puts(o, "\\cell\n");
        }
        sb_puts(o, "\\row\n");
        free(cells);
    }
    sb_puts(o, "\\pard\n");
    free(rows);
}

SHARADA_API char *sharada_export_rtf(const char *blocks, const char *title,
                             const char *font, int font_points)
{
    sharada_blocklist bl;
    sb_t o;
    if (!blocks_parse(blocks, &bl)) return NULL;
    if (font_points < 6 || font_points > 96) font_points = 12;
    int fs = font_points * 2;
    if (!font || !*font) font = "Calibri";

    sb_init(&o);
    sb_puts(&o, "{\\rtf1\\ansi\\ansicpg1252\\deff0\\adeff1\\uc1\n{\\fonttbl{\\f1\\fnil\\fcharset0 Nirmala UI;}{\\f0\\fswiss\\fcharset0 ");
    rtf_escape(&o, font);
    sb_puts(&o, ";}}\n{\\colortbl;\\red0\\green0\\blue0;}\n{\\stylesheet{\\s0 Normal;}");
    for (int lv = 1; lv <= 6; lv++)
        sb_printf(&o, "{\\s%d\\sbasedon0\\snext0\\outlinelevel%d\\keepn\\b\\fs%d heading %d;}",
                  lv, lv - 1, fs * heading_pct[lv] / 100, lv);
    sb_puts(&o, "}\n{\\*\\generator Sharada Reader;}{\\info{\\title ");
    rtf_escape(&o, title ? title : "");
    sb_puts(&o, "}}\n\\viewkind4\\paperw11906\\paperh16838\\margl1440\\margr1440\n");

    int in_list = 0;                       /* the last number; a level is the number to write */
    for (size_t i = 0; i < bl.count; i++) {
        sharada_block *b = &bl.items[i];
        if (b->type != 'L' || !(b->flags & SHARADA_FLAG_NUMBERED)) in_list = 0;
        switch (b->type) {
        case 'H': {
            int lv = b->level < 1 ? 1 : (b->level > 6 ? 6 : b->level);
            sb_printf(&o, "\\pard\\plain\\af1\\s%d\\outlinelevel%d\\keepn\\sb240\\sa120", lv, lv - 1);
            rtf_align(&o, b->align);
            sb_printf(&o, "\\b\\fs%d ", fs * heading_pct[lv] / 100);
            rtf_escape(&o, b->text);
            sb_puts(&o, "\\par\n");
            break;
        }
        case 'L':
            if (b->flags & SHARADA_FLAG_NUMBERED) {  /* as WordPad writes a numbered list */
                in_list = b->level > 0 ? b->level : in_list + 1;
                sb_printf(&o, "\\pard\\plain\\af1{\\pntext\\f0 %d.\\tab}{\\*\\pn\\pnlvlbody\\pnf0"
                              "\\pnindent360\\pnstart%d\\pndec{\\pntxta.}}\\fi-360\\li720\\sa60\\fs%d",
                          in_list, in_list, fs);
                rtf_align(&o, b->align);
                sb_putc(&o, ' ');
                rtf_escape(&o, b->text);
                sb_puts(&o, "\\par\n");
                break;
            }
            sb_printf(&o, "\\pard\\plain\\af1\\fi-360\\li720\\sa60\\fs%d", fs);
            rtf_align(&o, b->align);
            sb_puts(&o, " \\bullet\\tab ");
            rtf_escape(&o, b->text);
            sb_puts(&o, "\\par\n");
            break;
        case 'T':
            rtf_table(&o, b->text, fs);
            break;
        case 'B':
            sb_puts(&o, "\\pard\\plain\\af1\\page\n");
            break;
        default:
            sb_printf(&o, "\\pard\\plain\\af1\\sa160\\fs%d", fs);
            rtf_align(&o, b->align);
            if (b->flags & SHARADA_FLAG_BOLD) sb_puts(&o, "\\b");
            if (b->flags & SHARADA_FLAG_ITALIC) sb_puts(&o, "\\i");
            if (b->flags & SHARADA_FLAG_UNDERLINE) sb_puts(&o, "\\ul");
            sb_putc(&o, ' ');
            rtf_escape(&o, b->text);
            sb_puts(&o, "\\par\n");
        }
    }
    sb_puts(&o, "}\n");
    blocks_free(&bl);
    return sb_detach(&o);
}

/* ================================================================== */
/* HTML                                                                */
/* ================================================================== */
static void html_escape(sb_t *o, const char *s, int br)
{
    for (; *s; s++) {
        switch (*s) {
        case '&': sb_puts(o, "&amp;"); break;
        case '<': sb_puts(o, "&lt;"); break;
        case '>': sb_puts(o, "&gt;"); break;
        case '"': sb_puts(o, "&quot;"); break;
        case '\r': break;
        case '\n': sb_puts(o, br ? "<br>\n" : " "); break;
        case '\t': sb_puts(o, br ? "&emsp;" : " "); break;
        default: sb_putc(o, *s);
        }
    }
}

static void html_align(sb_t *o, char a)
{
    switch (align_or_default(a)) {
    case 'c': sb_puts(o, " style=\"text-align:center\""); break;
    case 'r': sb_puts(o, " style=\"text-align:right\""); break;
    case 'j': sb_puts(o, " style=\"text-align:justify\""); break;
    default: break;
    }
}

static void html_table(sb_t *o, char *text, int number)
{
    char **rows;
    int nrows = split_inplace(text, SHARADA_GS, &rows);
    sb_printf(o, "<table>\n<caption>Table %d</caption>\n", number);
    for (int r = 0; r < nrows; r++) {
        char **cells;
        int ncells = split_inplace(rows[r], SHARADA_FS, &cells);
        if (r == 0) sb_puts(o, "<thead>\n");
        if (r == 1) sb_puts(o, "<tbody>\n");
        sb_puts(o, "<tr>");
        for (int c = 0; c < ncells; c++) {
            sb_puts(o, r == 0 ? "<th scope=\"col\">" : "<td>");
            html_escape(o, cells[c], 1);
            sb_puts(o, r == 0 ? "</th>" : "</td>");
        }
        sb_puts(o, "</tr>\n");
        if (r == 0) sb_puts(o, "</thead>\n");
        free(cells);
    }
    if (nrows > 1) sb_puts(o, "</tbody>\n");
    sb_puts(o, "</table>\n");
    free(rows);
}

SHARADA_API char *sharada_export_html(const char *blocks, const char *title,
                              const char *lang, const char *font, int font_points)
{
    sharada_blocklist bl;
    sb_t o;
    if (!blocks_parse(blocks, &bl)) return NULL;
    if (!lang || !*lang) lang = "en";
    if (!font || !*font) font = "Segoe UI";
    if (font_points < 6 || font_points > 96) font_points = 12;

    sb_init(&o);
    sb_puts(&o, "<!DOCTYPE html>\n<html lang=\"");
    html_escape(&o, lang, 0);
    sb_puts(&o, "\">\n<head>\n<meta charset=\"utf-8\">\n"
                "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
                "<meta name=\"generator\" content=\"Sharada Reader\">\n<title>");
    html_escape(&o, title && *title ? title : "Document", 0);
    sb_puts(&o, "</title>\n<style>\nbody{font-family:\"");
    html_escape(&o, font, 0);
    sb_printf(&o, "\",\"Nirmala UI\",sans-serif;font-size:%dpt;line-height:1.6;"
                  "max-width:48em;margin:1em auto;padding:0 1em;color:#111;background:#fff}\n",
              font_points);
    sb_puts(&o, "table{border-collapse:collapse;margin:1em 0}"
                "th,td{border:1px solid #444;padding:.3em .6em;vertical-align:top}"
                "caption{font-weight:bold;text-align:left}\n"
                "hr.page-break{border:0;border-top:2px dashed #888;margin:2em 0;page-break-after:always}\n"
                "@media (prefers-color-scheme:dark){body{color:#eee;background:#121212}th,td{border-color:#aaa}}\n"
                "</style>\n</head>\n<body>\n<main>\n");

    int in_list = 0, tables = 0, page = 1;
    for (size_t i = 0; i < bl.count; i++) {
        sharada_block *b = &bl.items[i];
        if (b->type != 'L' && in_list) { sb_puts(&o, "</ul>\n"); in_list = 0; }
        switch (b->type) {
        case 'H': {
            int lv = b->level < 1 ? 1 : (b->level > 6 ? 6 : b->level);
            sb_printf(&o, "<h%d", lv);
            html_align(&o, b->align);
            sb_putc(&o, '>');
            html_escape(&o, b->text, 1);
            sb_printf(&o, "</h%d>\n", lv);
            break;
        }
        case 'L':
            if (!in_list) { sb_puts(&o, "<ul>\n"); in_list = 1; }
            sb_puts(&o, "<li");
            html_align(&o, b->align);
            sb_putc(&o, '>');
            html_escape(&o, b->text, 1);
            sb_puts(&o, "</li>\n");
            break;
        case 'T':
            html_table(&o, b->text, ++tables);
            break;
        case 'B':
            page++;
            sb_printf(&o, "<hr class=\"page-break\" id=\"page-%d\" aria-label=\"Page %d\">\n",
                      page, page);
            break;
        default:
            sb_puts(&o, "<p");
            html_align(&o, b->align);
            sb_putc(&o, '>');
            if (b->flags & SHARADA_FLAG_BOLD) sb_puts(&o, "<strong>");
            if (b->flags & SHARADA_FLAG_ITALIC) sb_puts(&o, "<em>");
            if (b->flags & SHARADA_FLAG_UNDERLINE) sb_puts(&o, "<u>");
            html_escape(&o, b->text, 1);
            if (b->flags & SHARADA_FLAG_UNDERLINE) sb_puts(&o, "</u>");
            if (b->flags & SHARADA_FLAG_ITALIC) sb_puts(&o, "</em>");
            if (b->flags & SHARADA_FLAG_BOLD) sb_puts(&o, "</strong>");
            sb_puts(&o, "</p>\n");
        }
    }
    if (in_list) sb_puts(&o, "</ul>\n");
    sb_puts(&o, "</main>\n</body>\n</html>\n");
    blocks_free(&bl);
    return sb_detach(&o);
}

/* ================================================================== */
/* Plain text                                                          */
/* ================================================================== */
/* word-wrap a paragraph at `width` code points (0 = no wrapping) */
/* "12. words" or "3) words": the text brings its own number */
static int has_number(const char *t)
{
    int n = 0;
    while (t[n] >= '0' && t[n] <= '9') n++;
    return n > 0 && (t[n] == '.' || t[n] == ')') && t[n + 1] == ' ';
}

static void put_wrapped(sb_t *o, const char *text, int width, const char *first,
                        const char *indent)
{
    sb_puts(o, first);
    if (width <= 0) {
        for (const char *p = text; *p; p++) {
            sb_putc(o, *p);
            if (*p == '\n') sb_puts(o, indent);
        }
        sb_putc(o, '\n');
        return;
    }
    size_t col = utf8_cp_len(first, strlen(first));
    size_t base = utf8_cp_len(indent, strlen(indent));
    int fresh = 1;                       /* no word on the current line yet */
    const char *p = text;
    while (*p) {
        if (*p == '\n') {
            sb_putc(o, '\n'); sb_puts(o, indent);
            col = base; fresh = 1; p++;
            continue;
        }
        if (*p == ' ') { p++; continue; }
        const char *w = p;
        while (*p && *p != ' ' && *p != '\n') p++;
        size_t wl = utf8_cp_len(w, (size_t)(p - w));
        if (!fresh && col + 1 + wl > (size_t)width) {
            sb_putc(o, '\n'); sb_puts(o, indent);
            col = base; fresh = 1;
        }
        if (!fresh) { sb_putc(o, ' '); col++; }
        sb_putn(o, w, (size_t)(p - w));
        col += wl;
        fresh = 0;
    }
    sb_putc(o, '\n');
}

SHARADA_API char *sharada_export_text(const char *blocks, int line_width)
{
    sharada_blocklist bl;
    sb_t o;
    if (!blocks_parse(blocks, &bl)) return NULL;
    sb_init(&o);
    int page = 1;
    for (size_t i = 0; i < bl.count; i++) {
        sharada_block *b = &bl.items[i];
        switch (b->type) {
        case 'H':
            put_wrapped(&o, b->text, line_width, "", "");
            if (b->level <= 2) {
                size_t n = utf8_cp_len(b->text, strlen(b->text));
                if (n > 78) n = 78;
                for (size_t k = 0; k < n; k++) sb_putc(&o, b->level == 1 ? '=' : '-');
                sb_putc(&o, '\n');
            }
            sb_putc(&o, '\n');
            break;
        case 'L':
            {
                char first[48], rest[48];      /* an item in an item stands further in */
                int in = b->level < 0 ? 0 : b->level > 8 ? 8 : b->level;
                snprintf(first, sizeof first, "%*s%s", 2 + 4 * in, "", has_number(b->text) ? "" : "- ");
                snprintf(rest, sizeof rest, "%*s", 4 + 4 * in, "");
                put_wrapped(&o, b->text, line_width, first, rest);
            }
            if (i + 1 >= bl.count || bl.items[i + 1].type != 'L') sb_putc(&o, '\n');
            break;
        case 'T': {
            char **rows;
            int nrows = split_inplace(b->text, SHARADA_GS, &rows);
            for (int r = 0; r < nrows; r++) {
                for (char *c = rows[r]; *c; c++) sb_putc(&o, *c == SHARADA_FS ? '\t' : *c);
                sb_putc(&o, '\n');
            }
            free(rows);
            sb_putc(&o, '\n');
            break;
        }
        case 'B':
            page++;
            sb_printf(&o, "\f--- Page %d ---\n\n", page);
            break;
        default:
            put_wrapped(&o, b->text, line_width, "", "");
            sb_putc(&o, '\n');
        }
    }
    blocks_free(&bl);
    return sb_detach(&o);
}

/* ================================================================== */
/* Markdown                                                            */
/* ================================================================== */
static void md_escape(sb_t *o, const char *s, int in_table)
{
    int line_start = 1;
    for (; *s; s++) {
        char c = *s;
        if (in_table && c == '|') { sb_puts(o, "\\|"); line_start = 0; continue; }
        if (c == '\n') { sb_puts(o, in_table ? "<br>" : "  \n"); line_start = 1; continue; }
        if (line_start && (c == '#' || c == '>' || c == '-' || c == '+' || c == '*'))
            sb_putc(o, '\\');
        if (c == '*' || c == '_' || c == '`' || c == '[' || c == ']') {
            if (!line_start) sb_putc(o, '\\');
        }
        sb_putc(o, c);
        line_start = 0;
    }
}

SHARADA_API char *sharada_export_markdown(const char *blocks)
{
    sharada_blocklist bl;
    sb_t o;
    if (!blocks_parse(blocks, &bl)) return NULL;
    sb_init(&o);
    for (size_t i = 0; i < bl.count; i++) {
        sharada_block *b = &bl.items[i];
        switch (b->type) {
        case 'H': {
            int lv = b->level < 1 ? 1 : (b->level > 6 ? 6 : b->level);
            for (int k = 0; k < lv; k++) sb_putc(&o, '#');
            sb_putc(&o, ' ');
            md_escape(&o, b->text, 1);
            sb_puts(&o, "\n\n");
            break;
        }
        case 'L':
            sb_puts(&o, "- ");
            md_escape(&o, b->text, 0);
            sb_putc(&o, '\n');
            if (i + 1 >= bl.count || bl.items[i + 1].type != 'L') sb_putc(&o, '\n');
            break;
        case 'T': {
            char **rows;
            int nrows = split_inplace(b->text, SHARADA_GS, &rows);
            int ncols = 0;
            for (int r = 0; r < nrows; r++) {
                int n = 1;
                for (char *c = rows[r]; *c; c++) if (*c == SHARADA_FS) n++;
                if (n > ncols) ncols = n;
            }
            for (int r = 0; r < nrows; r++) {
                char **cells;
                int n = split_inplace(rows[r], SHARADA_FS, &cells);
                sb_putc(&o, '|');
                for (int c = 0; c < ncols; c++) {
                    sb_putc(&o, ' ');
                    if (c < n) md_escape(&o, cells[c], 1);
                    sb_puts(&o, " |");
                }
                sb_putc(&o, '\n');
                if (r == 0) {
                    sb_putc(&o, '|');
                    for (int c = 0; c < ncols; c++) sb_puts(&o, " --- |");
                    sb_putc(&o, '\n');
                }
                free(cells);
            }
            free(rows);
            sb_putc(&o, '\n');
            break;
        }
        case 'B':
            sb_puts(&o, "\n---\n\n");
            break;
        default: {
            const char *mark = "";
            if ((b->flags & SHARADA_FLAG_BOLD) && (b->flags & SHARADA_FLAG_ITALIC)) mark = "***";
            else if (b->flags & SHARADA_FLAG_BOLD) mark = "**";
            else if (b->flags & SHARADA_FLAG_ITALIC) mark = "*";
            sb_puts(&o, mark);
            md_escape(&o, b->text, 0);
            sb_puts(&o, mark);
            sb_puts(&o, "\n\n");
        }
        }
    }
    blocks_free(&bl);
    return sb_detach(&o);
}
