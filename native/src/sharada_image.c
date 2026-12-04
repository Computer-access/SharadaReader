/* sharada_image.c - image preparation that improves OCR accuracy
 *
 *  sharada_preprocess_image : RGB/RGBA/gray -> 8-bit gray with optional
 *                         auto-invert, contrast stretch, unsharp mask,
 *                         3x3 median denoise and Otsu binarization.
 *  sharada_estimate_skew    : projection-profile skew estimation (degrees).
 */
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include "sharada_internal.h"

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

static int otsu_threshold(const unsigned char *g, size_t n)
{
    double hist[256] = {0};
    for (size_t i = 0; i < n; i++) hist[g[i]]++;
    double sum = 0;
    for (int t = 0; t < 256; t++) sum += t * hist[t];
    double sumB = 0, wB = 0, best = -1;
    int thr = 128;
    for (int t = 0; t < 256; t++) {
        wB += hist[t];
        if (wB == 0) continue;
        double wF = (double)n - wB;
        if (wF == 0) break;
        sumB += t * hist[t];
        double mB = sumB / wB, mF = (sum - sumB) / wF;
        double between = wB * wF * (mB - mF) * (mB - mF);
        if (between > best) { best = between; thr = t; }
    }
    return thr;
}

static void sort9(unsigned char *v)
{
    for (int i = 1; i < 9; i++) {
        unsigned char x = v[i];
        int j = i - 1;
        while (j >= 0 && v[j] > x) { v[j + 1] = v[j]; j--; }
        v[j + 1] = x;
    }
}

static void median3(unsigned char *g, int w, int h)
{
    unsigned char *src = (unsigned char *)malloc((size_t)w * (size_t)h);
    if (!src) return;
    memcpy(src, g, (size_t)w * (size_t)h);
    for (int y = 1; y < h - 1; y++) {
        for (int x = 1; x < w - 1; x++) {
            unsigned char v[9];
            int k = 0;
            for (int dy = -1; dy <= 1; dy++)
                for (int dx = -1; dx <= 1; dx++)
                    v[k++] = src[(size_t)(y + dy) * (size_t)w + (size_t)(x + dx)];
            sort9(v);
            g[(size_t)y * (size_t)w + (size_t)x] = v[4];
        }
    }
    free(src);
}

static void sharpen(unsigned char *g, int w, int h)
{
    unsigned char *src = (unsigned char *)malloc((size_t)w * (size_t)h);
    if (!src) return;
    memcpy(src, g, (size_t)w * (size_t)h);
    for (int y = 1; y < h - 1; y++) {
        for (int x = 1; x < w - 1; x++) {
            size_t i = (size_t)y * (size_t)w + (size_t)x;
            int blur = (src[i - 1] + src[i + 1] + src[i - (size_t)w] + src[i + (size_t)w] + 4 * src[i]) / 8;
            int v = src[i] + (src[i] - blur);      /* unsharp mask, amount 1 */
            g[i] = (unsigned char)(v < 0 ? 0 : (v > 255 ? 255 : v));
        }
    }
    free(src);
}

SHARADA_API int sharada_preprocess_image(const unsigned char *src, int w, int h, int channels,
                                 unsigned char *dst, int flags)
{
    if (!src || !dst || w <= 0 || h <= 0 || (channels != 1 && channels != 3 && channels != 4))
        return -1;
    size_t n = (size_t)w * (size_t)h;

    /* grayscale (ITU-R BT.601 luma) */
    if (channels == 1) memcpy(dst, src, n);
    else {
        for (size_t i = 0; i < n; i++) {
            const unsigned char *p = src + i * (size_t)channels;
            int v = (p[0] * 299 + p[1] * 587 + p[2] * 114) / 1000;
            if (channels == 4 && p[3] < 255)            /* composite on white */
                v = (v * p[3] + 255 * (255 - p[3])) / 255;
            dst[i] = (unsigned char)v;
        }
    }

    /* light text on a dark background -> invert */
    if (flags & SHARADA_IMG_AUTOINVERT) {
        unsigned long long sum = 0;
        for (size_t i = 0; i < n; i++) sum += dst[i];
        if (sum / n < 110)
            for (size_t i = 0; i < n; i++) dst[i] = (unsigned char)(255 - dst[i]);
    }

    /* contrast stretch between the 1st and 99th percentile */
    if (flags & SHARADA_IMG_CONTRAST) {
        size_t hist[256] = {0};
        for (size_t i = 0; i < n; i++) hist[dst[i]]++;
        size_t cut = n / 100, acc = 0;
        int lo = 0, hi = 255;
        for (int t = 0; t < 256; t++) { acc += hist[t]; if (acc > cut) { lo = t; break; } }
        acc = 0;
        for (int t = 255; t >= 0; t--) { acc += hist[t]; if (acc > cut) { hi = t; break; } }
        if (hi - lo > 10) {
            unsigned char lut[256];
            for (int t = 0; t < 256; t++) {
                int v = (t - lo) * 255 / (hi - lo);
                lut[t] = (unsigned char)(v < 0 ? 0 : (v > 255 ? 255 : v));
            }
            for (size_t i = 0; i < n; i++) dst[i] = lut[dst[i]];
        }
    }

    if ((flags & SHARADA_IMG_SHARPEN) && w > 2 && h > 2) sharpen(dst, w, h);
    if ((flags & SHARADA_IMG_DENOISE) && w > 2 && h > 2) median3(dst, w, h);

    int thr = 0;
    if (flags & SHARADA_IMG_BINARIZE) {
        thr = otsu_threshold(dst, n);
        for (size_t i = 0; i < n; i++) dst[i] = dst[i] > thr ? 255 : 0;
    }
    return thr;
}

SHARADA_API double sharada_estimate_skew(const unsigned char *gray, int w, int h)
{
    if (!gray || w < 16 || h < 16) return 0.0;
    /* sample dark pixels on a grid so big pages stay fast */
    int step = 1;
    while ((long)(w / step) * (long)(h / step) > 1500000L) step++;
    size_t cap = 4096, cnt = 0;
    int *xs = (int *)malloc(cap * sizeof(int)), *ys = (int *)malloc(cap * sizeof(int));
    if (!xs || !ys) { free(xs); free(ys); return 0.0; }
    for (int y = 0; y < h; y += step)
        for (int x = 0; x < w; x += step)
            if (gray[(size_t)y * (size_t)w + (size_t)x] < 128) {
                if (cnt == cap) {
                    if (cap >= 400000) goto collected;
                    cap *= 2;
                    int *nx = (int *)realloc(xs, cap * sizeof(int));
                    int *ny = (int *)realloc(ys, cap * sizeof(int));
                    if (!nx || !ny) { free(nx ? nx : xs); free(ny ? ny : ys); return 0.0; }
                    xs = nx; ys = ny;
                }
                xs[cnt] = x; ys[cnt] = y; cnt++;
            }
collected:
    if (cnt < 100) { free(xs); free(ys); return 0.0; }
    int bins = h + w / 4 + 8;
    double *hist = (double *)malloc((size_t)bins * sizeof(double));
    if (!hist) { free(xs); free(ys); return 0.0; }
    double best_angle = 0.0, best_score = -1.0;
    for (int a = -20; a <= 20; a++) {             /* -5 .. +5 degrees, 0.25 steps */
        double ang = a * 0.25 * M_PI / 180.0;
        double t = tan(ang);
        memset(hist, 0, (size_t)bins * sizeof(double));
        int off = w / 8 + 4;
        for (size_t i = 0; i < cnt; i++) {
            int yy = (int)(ys[i] - xs[i] * t) + off;
            if (yy >= 0 && yy < bins) hist[yy] += 1.0;
        }
        double score = 0;
        for (int b = 1; b < bins; b++) {
            double d = hist[b] - hist[b - 1];
            score += d * d;
        }
        if (score > best_score) { best_score = score; best_angle = a * 0.25; }
    }
    free(hist); free(xs); free(ys);
    return best_angle;
}
