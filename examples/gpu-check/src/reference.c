// SPDX-License-Identifier: MIT
/* The CPU side of gpu-frame: reference images, comparison, renderer check. */
#include <ctype.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "reference.h"

const char *const scene_name[SCENE_COUNT] = { "bars", "gradient", "texture", "blend" };
const char *const scene_title[SCENE_COUNT] = {
	"colour bars", "gradient", "textured quad", "alpha blend"
};

const uint8_t bar_rgb[8][3] = {
	{ 255, 255, 255 }, { 255, 255, 0 }, { 0, 255, 255 }, { 0, 255, 0 },
	{ 255, 0, 255 }, { 255, 0, 0 }, { 0, 0, 255 }, { 0, 0, 0 },
};

const float blend_clear[3] = { 0.2f, 0.4f, 0.8f };
/* Every vertex is a multiple of 1/16: on a pixel corner for any n that is a multiple of 16. */
const float blend_tri[2][3][2] = {
	{ { 1 / 16.f, 1 / 16.f }, { 15 / 16.f, 1 / 16.f }, { 8 / 16.f, 15 / 16.f } },
	{ { 1 / 16.f, 15 / 16.f }, { 8 / 16.f, 1 / 16.f }, { 15 / 16.f, 15 / 16.f } },
};
const float blend_rgba[2][4] = { { 1.0f, 0.5f, 0.0f, 0.5f }, { 0.0f, 1.0f, 0.5f, 0.25f } };

int scene_tolerance(enum scene s)
{
	switch (s) {
	case SCENE_BARS:
	case SCENE_TEXTURE:
		return 1;	/* constant colours: exact but for float-to-unorm rounding */
	case SCENE_GRADIENT:
		return 3;	/* interpolation at mediump precision */
	case SCENE_BLEND:
		return 3;	/* two blends, each rounded to 8 bits */
	default:
		return 0;
	}
}

static uint8_t unorm8(float f)
{
	if (f <= 0)
		return 0;
	if (f >= 1)
		return 255;
	return (uint8_t)(f * 255.0f + 0.5f);
}

void texture_texels(uint8_t out[TEX_SIZE * TEX_SIZE * 4])
{
	/* Texel (i, j): red counts columns, green rows, blue a checkerboard. Row 0 is t = 0. */
	for (int j = 0; j < TEX_SIZE; j++)
		for (int i = 0; i < TEX_SIZE; i++) {
			uint8_t *t = out + (j * TEX_SIZE + i) * 4;
			t[0] = (uint8_t)(i * 32 + 16);
			t[1] = (uint8_t)(j * 32 + 16);
			t[2] = ((i + j) & 1) ? 240 : 24;
			t[3] = 255;
		}
}

int reference_size_ok(int n)
{
	return n >= 16 && n % 16 == 0;
}

/* Signed distance in pixels of point p from edge a->b (positive on the left). */
static float edge_dist(const float *a, const float *b, float px, float py, int n)
{
	float ax = a[0] * n, ay = a[1] * n, bx = b[0] * n, by = b[1] * n;
	float ex = bx - ax, ey = by - ay;
	return (ex * (py - ay) - ey * (px - ax)) / sqrtf(ex * ex + ey * ey);
}

/* 1 inside, 0 outside, -1 within EDGE_BAND of an edge */
static int tri_cover(const float t[3][2], float px, float py, int n)
{
	float d[3];
	int pos = 0, neg = 0, near = 0;
	for (int e = 0; e < 3; e++) {
		d[e] = edge_dist(t[e], t[(e + 1) % 3], px, py, n);
		if (fabsf(d[e]) < EDGE_BAND)
			near = 1;
		else if (d[e] > 0)
			pos++;
		else
			neg++;
	}
	if (pos && neg)
		return 0;	/* clearly outside one edge, inside another */
	if (near)
		return -1;
	return 1;
}

void reference_render(enum scene s, int n, uint8_t *rgba, uint8_t *mask)
{
	uint8_t tex[TEX_SIZE * TEX_SIZE * 4];
	if (s == SCENE_TEXTURE)
		texture_texels(tex);
	for (int y = 0; y < n; y++)
		for (int x = 0; x < n; x++) {
			uint8_t *p = rgba + ((size_t)y * n + x) * 4;
			float fx = x + 0.5f, fy = y + 0.5f;
			int m = 1;
			p[3] = 255;
			switch (s) {
			case SCENE_BARS: {
				const uint8_t *c = bar_rgb[x * 8 / n];
				p[0] = c[0], p[1] = c[1], p[2] = c[2];
				break;
			}
			case SCENE_GRADIENT: {
				float u = fx / n, v = fy / n;
				p[0] = unorm8(u), p[1] = unorm8(v), p[2] = unorm8(1.0f - u);
				break;
			}
			case SCENE_TEXTURE: {
				const uint8_t *t = tex + ((y * TEX_SIZE / n) * TEX_SIZE + x * TEX_SIZE / n) * 4;
				p[0] = t[0], p[1] = t[1], p[2] = t[2];
				break;
			}
			case SCENE_BLEND: {
				uint8_t d[3] = { unorm8(blend_clear[0]), unorm8(blend_clear[1]),
						 unorm8(blend_clear[2]) };
				for (int k = 0; k < 2; k++) {
					int cov = tri_cover(blend_tri[k], fx, fy, n);
					if (cov < 0)
						m = 0;
					if (cov != 1)
						continue;
					float a = blend_rgba[k][3];
					for (int ch = 0; ch < 3; ch++)
						d[ch] = unorm8(blend_rgba[k][ch] * a + d[ch] / 255.0f * (1.0f - a));
				}
				p[0] = d[0], p[1] = d[1], p[2] = d[2];
				break;
			}
			default:
				break;
			}
			if (mask)
				mask[(size_t)y * n + x] = (uint8_t)m;
		}
}

int compare_rgb(const uint8_t *got, const uint8_t *want, const uint8_t *mask, int n,
		int tol, struct compare *c)
{
	memset(c, 0, sizeof(*c));
	c->first_x = c->first_y = -1;
	for (int y = 0; y < n; y++)
		for (int x = 0; x < n; x++) {
			size_t i = (size_t)y * n + x;
			if (mask && !mask[i])
				continue;
			c->compared++;
			int worst = 0;
			for (int ch = 0; ch < 3; ch++) {
				int d = abs((int)got[i * 4 + ch] - (int)want[i * 4 + ch]);
				if (d > worst)
					worst = d;
			}
			if (worst > c->maxdiff)
				c->maxdiff = worst;
			if (worst > tol) {
				if (!c->bad) {
					c->first_x = x, c->first_y = y;
					memcpy(c->got, got + i * 4, 3);
					memcpy(c->want, want + i * 4, 3);
				}
				c->bad++;
			}
		}
	return c->bad == 0 && c->compared > 0;
}

static int contains_ci(const char *hay, const char *needle)
{
	size_t n = strlen(needle);
	for (; *hay; hay++) {
		size_t i = 0;
		while (i < n && hay[i] && tolower((unsigned char)hay[i]) == needle[i])
			i++;
		if (i == n)
			return 1;
	}
	return 0;
}

int renderer_is_software(const char *r)
{
	static const char *const sw[] = {
		"llvmpipe", "softpipe", "lavapipe", "swrast", "software rasterizer", "swiftshader",
	};
	if (!r || !*r)
		return 1;	/* unknown: not proven to be a GPU */
	for (size_t i = 0; i < sizeof(sw) / sizeof(sw[0]); i++)
		if (contains_ci(r, sw[i]))
			return 1;
	return 0;
}

/* ------------------------------------------------------------------ */

static int failures;
#define CHECK(cond, ...) do { \
	if (!(cond)) { failures++; printf("selftest FAIL: " __VA_ARGS__); printf("\n"); } \
} while (0)

static void check_pixel(enum scene s, int n, float u, float v, int r, int g, int b)
{
	uint8_t *img = malloc((size_t)n * n * 4);
	reference_render(s, n, img, NULL);
	int x = (int)(u * n), y = (int)(v * n);
	uint8_t *p = img + ((size_t)y * n + x) * 4;
	CHECK(p[0] == r && p[1] == g && p[2] == b, "%s n=%d pixel (%d,%d) = %d,%d,%d, expected %d,%d,%d",
	      scene_name[s], n, x, y, p[0], p[1], p[2], r, g, b);
	free(img);
}

int reference_selftest(void)
{
	static const int sizes[] = { 16, 256, 400, 768 };
	struct compare c;

	failures = 0;
	/* Known pixels, computed by hand. */
	check_pixel(SCENE_BARS, 256, 0.01f, 0.5f, 255, 255, 255);
	check_pixel(SCENE_BARS, 256, 0.99f, 0.5f, 0, 0, 0);
	check_pixel(SCENE_BARS, 256, 5.5f / 8, 0.5f, 255, 0, 0);
	check_pixel(SCENE_GRADIENT, 256, 0, 0, 0, 0, 255);	/* 0.5/256*255 rounds to 0 */
	check_pixel(SCENE_GRADIENT, 256, 0.999f, 0.999f, 255, 255, 0);
	check_pixel(SCENE_GRADIENT, 256, 0.5f, 0.25f, 128, 64, 127);	/* x 128: 128.5/256 */
	check_pixel(SCENE_TEXTURE, 256, 0.01f, 0.01f, 16, 16, 24);
	check_pixel(SCENE_TEXTURE, 256, 0.99f, 0.01f, 240, 16, 240);
	check_pixel(SCENE_TEXTURE, 256, 3.5f / 8, 6.5f / 8, 112, 208, 240);
	check_pixel(SCENE_BLEND, 256, 0.03f, 0.5f, 51, 102, 204);	/* clear colour */
	check_pixel(SCENE_BLEND, 256, 0.2f, 0.1f, 153, 115, 102);	/* first triangle only */
	check_pixel(SCENE_BLEND, 256, 0.5f, 0.5f, 115, 150, 108);	/* both triangles */
	check_pixel(SCENE_BLEND, 256, 0.2f, 0.9f, 38, 140, 185);	/* second triangle only */

	for (size_t k = 0; k < sizeof(sizes) / sizeof(sizes[0]); k++) {
		int n = sizes[k];
		CHECK(reference_size_ok(n), "size %d refused", n);
		for (int s = 0; s < SCENE_COUNT; s++) {
			size_t px = (size_t)n * n;
			uint8_t *want = malloc(px * 4), *got = malloc(px * 4), *mask = malloc(px);
			int tol = scene_tolerance((enum scene)s);
			reference_render((enum scene)s, n, want, mask);

			/* identical: match */
			memcpy(got, want, px * 4);
			CHECK(compare_rgb(got, want, mask, n, tol, &c) && c.maxdiff == 0,
			      "%s n=%d: identical images differ", scene_name[s], n);

			/* every pixel off by exactly the tolerance: still a match */
			for (size_t i = 0; i < px; i++)
				got[i * 4 + 1] = (uint8_t)(want[i * 4 + 1] >= 128 ? want[i * 4 + 1] - tol
										   : want[i * 4 + 1] + tol);
			CHECK(compare_rgb(got, want, mask, n, tol, &c) && c.maxdiff == tol,
			      "%s n=%d: an error of tol (%d) fails (maxdiff %d)", scene_name[s], n, tol,
			      c.maxdiff);

			/* one compared pixel off by tol + 1: a mismatch, found at that pixel */
			memcpy(got, want, px * 4);
			int bx = n / 3, by = n / 5;
			while (!mask[(size_t)by * n + bx])
				bx++;
			uint8_t *p = got + ((size_t)by * n + bx) * 4;
			p[2] = (uint8_t)(p[2] >= 128 ? p[2] - tol - 1 : p[2] + tol + 1);
			CHECK(!compare_rgb(got, want, mask, n, tol, &c) && c.bad == 1 &&
				      c.first_x == bx && c.first_y == by,
			      "%s n=%d: one bad pixel at %d,%d not found (bad %ld at %d,%d)", scene_name[s],
			      n, bx, by, c.bad, c.first_x, c.first_y);

			/* a blank (black) read-back never matches */
			memset(got, 0, px * 4);
			CHECK(!compare_rgb(got, want, mask, n, tol, &c), "%s n=%d: black image matches",
			      scene_name[s], n);

			/* only the blend scene has an edge band, and it is thin */
			long masked = 0;
			for (size_t i = 0; i < px; i++)
				masked += !mask[i];
			if (s == SCENE_BLEND)
				CHECK(masked > 0 && (n < 256 || masked < (long)px / 20),
				      "blend n=%d: %ld of %zu pixels in the edge band", n, masked, px);
			else
				CHECK(masked == 0, "%s n=%d: %ld masked pixels", scene_name[s], n, masked);
			free(want), free(got), free(mask);
		}
	}
	CHECK(!reference_size_ok(250) && !reference_size_ok(8), "sizes 250 and 8 accepted");

	static const struct { const char *r; int sw; } rend[] = {
		{ "zink Vulkan 1.2(PowerVR Apple A7 (MESA_POWERVR))", 0 },
		{ "PowerVR Rogue GX6250", 0 },
		{ "Apple M1 Max (G13C C0)", 0 },
		{ "llvmpipe (LLVM 19.1.7, 128 bits)", 1 },
		{ "zink Vulkan 1.4(llvmpipe (LLVM 23.1.0, 128 bits) (MESA_LLVMPIPE))", 1 },
		{ "softpipe", 1 },
		{ "Software Rasterizer", 1 },
		{ "", 1 },
	};
	for (size_t i = 0; i < sizeof(rend) / sizeof(rend[0]); i++)
		CHECK(renderer_is_software(rend[i].r) == rend[i].sw, "renderer \"%s\" taken as %s",
		      rend[i].r, rend[i].sw ? "a GPU" : "software");
	return failures;
}
