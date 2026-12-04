/* sharada_internal.h - helpers shared by the native modules (not exported) */
#ifndef SHARADA_INTERNAL_H
#define SHARADA_INTERNAL_H

#include <stddef.h>
#include <stdint.h>
#include "sharada_native.h"

/* ---- growable string buffer ---- */
typedef struct {
    char  *data;
    size_t len;
    size_t cap;
    int    failed;
} sb_t;

void  sb_init(sb_t *b);
void  sb_free(sb_t *b);
int   sb_reserve(sb_t *b, size_t extra);
void  sb_putc(sb_t *b, char c);
void  sb_putn(sb_t *b, const char *s, size_t n);
void  sb_puts(sb_t *b, const char *s);
void  sb_printf(sb_t *b, const char *fmt, ...);
void  sb_put_cp(sb_t *b, uint32_t cp);
char *sb_detach(sb_t *b);

/* ---- UTF-8 / Unicode helpers ---- */
uint32_t utf8_decode(const char **p, const char *end);
size_t   utf8_to_u32(const char *s, size_t n, uint32_t **out);
size_t   utf8_cp_len(const char *s, size_t n);
int      is_word_cp(uint32_t cp);
int      is_space_cp(uint32_t cp);
int      is_upper_cp(uint32_t cp);
int      is_lower_cp(uint32_t cp);
uint32_t fold_case_cp(uint32_t cp);
uint32_t fold_diacritic_cp(uint32_t cp);
uint32_t cp1252_to_unicode(unsigned char c);
char    *sharada_strndup(const char *s, size_t n);
double   sharada_atof(const char *s);

/* ---- block stream ---- */
typedef struct {
    char  type;
    int   level;
    char  align;
    int   flags;
    char *text;
} sharada_block;

typedef struct {
    sharada_block *items;
    size_t     count;
    size_t     cap;
    char      *storage;
} sharada_blocklist;

int  blocks_parse(const char *src, sharada_blocklist *out);
void blocks_free(sharada_blocklist *bl);
void blocks_emit(sb_t *out, char type, int level, char align, int flags,
                 const char *text, size_t len);
int  split_inplace(char *s, char sep, char ***parts);

#endif
