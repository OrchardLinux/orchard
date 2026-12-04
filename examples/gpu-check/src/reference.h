/* SPDX-License-Identifier: MIT */
/*
 * The four test scenes as the CPU computes them, and the comparison of a
 * read-back image with them. No GL here: gpu-frame --selftest-reference runs
 * this part alone.
 *
 * Images are RGBA8, n x n, rows bottom-up as glReadPixels returns them: pixel
 * (x, y) has its centre at (x + 0.5, y + 0.5) in scene units times n.
 */
#ifndef GPU_FRAME_REFERENCE_H
#define GPU_FRAME_REFERENCE_H

#include <stdint.h>

enum scene { SCENE_BARS, SCENE_GRADIENT, SCENE_TEXTURE, SCENE_BLEND, SCENE_COUNT };

extern const char *const scene_name[SCENE_COUNT];
extern const char *const scene_title[SCENE_COUNT];

/* Scene geometry, shared by the GL drawing and the reference. */
extern const uint8_t bar_rgb[8][3];		/* left to right */
#define TEX_SIZE 8				/* the texture scene's texture is 8 x 8 */
void texture_texels(uint8_t out[TEX_SIZE * TEX_SIZE * 4]);
extern const float blend_clear[3];		/* the blend scene's clear colour */
extern const float blend_tri[2][3][2];		/* two triangles, scene units 0..1 */
extern const float blend_rgba[2][4];		/* their colours, non-premultiplied */

/*
 * The largest difference per channel that still matches, and the band around
 * a triangle edge (in pixels) where pixels are not compared, because
 * rasterization rules may put an edge pixel on either side.
 */
#define EDGE_BAND 0.25f
int scene_tolerance(enum scene s);

/* An n must be a multiple of 16 (every scene edge then lies on a pixel edge). */
int reference_size_ok(int n);
/* rgba: n*n*4 bytes; mask: n*n bytes, 1 = compare, 0 = edge band (may be NULL) */
void reference_render(enum scene s, int n, uint8_t *rgba, uint8_t *mask);

struct compare {
	long compared, bad;
	int maxdiff;
	int first_x, first_y;		/* the first pixel over the tolerance */
	uint8_t got[3], want[3];
};
/* Compares RGB only. Returns 1 when every compared pixel is within tol. */
int compare_rgb(const uint8_t *got, const uint8_t *want, const uint8_t *mask, int n,
		int tol, struct compare *c);

/* 1 when GL_RENDERER names a CPU rasterizer (llvmpipe, softpipe, lavapipe, ...) */
int renderer_is_software(const char *renderer);

/* 0 when the reference and comparison code behave as stated, else failures */
int reference_selftest(void);

#endif
