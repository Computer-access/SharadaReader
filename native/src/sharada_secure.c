/* sharada_secure.c - protect secrets (e.g. the Google Vision API key) at rest.
 *
 * On Windows the text is encrypted with DPAPI (CryptProtectData) so only the
 * same Windows user on the same machine can decrypt it. Result format:
 *     "dpapi:" + base64(ciphertext)
 * Elsewhere (or if DPAPI fails) the fallback is "b64:" + base64(plain), which
 * only obfuscates.
 */
#include <stdlib.h>
#include <string.h>
#include "sharada_internal.h"

#ifdef _WIN32
#include <windows.h>
#include <wincrypt.h>
#endif

static const char B64[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

static void b64_put(sb_t *o, const unsigned char *d, size_t n)
{
    size_t i = 0;
    for (; i + 2 < n; i += 3) {
        uint32_t v = ((uint32_t)d[i] << 16) | ((uint32_t)d[i + 1] << 8) | d[i + 2];
        char q[4] = {B64[v >> 18], B64[(v >> 12) & 63], B64[(v >> 6) & 63], B64[v & 63]};
        sb_putn(o, q, 4);
    }
    if (i < n) {
        uint32_t v = (uint32_t)d[i] << 16;
        if (i + 1 < n) v |= (uint32_t)d[i + 1] << 8;
        char q[4] = {B64[v >> 18], B64[(v >> 12) & 63],
                     i + 1 < n ? B64[(v >> 6) & 63] : '=', '='};
        sb_putn(o, q, 4);
    }
}

static int b64_val(char c)
{
    const char *p = strchr(B64, c);
    return (c && p) ? (int)(p - B64) : -1;
}

/* returns malloc'd bytes, *outlen set; NULL on bad input */
static unsigned char *b64_decode(const char *s, size_t *outlen)
{
    size_t n = strlen(s);
    unsigned char *o = (unsigned char *)malloc(n / 4 * 3 + 4);
    size_t k = 0;
    uint32_t acc = 0;
    int bits = 0;
    if (!o) return NULL;
    for (size_t i = 0; i < n; i++) {
        char c = s[i];
        if (c == '=' || c == '\n' || c == '\r' || c == ' ') continue;
        int v = b64_val(c);
        if (v < 0) { free(o); return NULL; }
        acc = (acc << 6) | (uint32_t)v;
        bits += 6;
        if (bits >= 8) { bits -= 8; o[k++] = (unsigned char)((acc >> bits) & 0xFF); }
    }
    *outlen = k;
    return o;
}

SHARADA_API char *sharada_base64_encode(const unsigned char *data, size_t len)
{
    sb_t o;
    sb_init(&o);
    if (data && len) b64_put(&o, data, len);
    return sb_detach(&o);
}

SHARADA_API char *sharada_protect_string(const char *plain)
{
    if (!plain) return NULL;
    sb_t o;
    sb_init(&o);
    if (!*plain) return sb_detach(&o);
#ifdef _WIN32
    DATA_BLOB in, out;
    in.pbData = (BYTE *)plain;
    in.cbData = (DWORD)strlen(plain);
    if (CryptProtectData(&in, L"SharadaReader secret", NULL, NULL, NULL,
                         CRYPTPROTECT_UI_FORBIDDEN, &out)) {
        sb_puts(&o, "dpapi:");
        b64_put(&o, out.pbData, out.cbData);
        LocalFree(out.pbData);
        return sb_detach(&o);
    }
#endif
    sb_puts(&o, "b64:");
    b64_put(&o, (const unsigned char *)plain, strlen(plain));
    return sb_detach(&o);
}

SHARADA_API char *sharada_unprotect_string(const char *text)
{
    if (!text) return NULL;
    size_t n = 0;
    if (!strncmp(text, "b64:", 4)) {
        unsigned char *d = b64_decode(text + 4, &n);
        if (!d) return NULL;
        char *s = sharada_strndup((const char *)d, n);
        free(d);
        return s;
    }
#ifdef _WIN32
    if (!strncmp(text, "dpapi:", 6)) {
        unsigned char *d = b64_decode(text + 6, &n);
        if (!d) return NULL;
        DATA_BLOB in, out;
        in.pbData = d;
        in.cbData = (DWORD)n;
        char *s = NULL;
        if (CryptUnprotectData(&in, NULL, NULL, NULL, NULL, CRYPTPROTECT_UI_FORBIDDEN, &out)) {
            s = sharada_strndup((const char *)out.pbData, out.cbData);
            SecureZeroMemory(out.pbData, out.cbData);
            LocalFree(out.pbData);
        }
        free(d);
        return s;
    }
#endif
    return sharada_strndup(text, strlen(text));    /* stored as plain text */
}
