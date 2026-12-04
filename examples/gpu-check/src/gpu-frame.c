// SPDX-License-Identifier: MIT
/*
 * gpu-frame: render known scenes with EGL + GLES2, read them back, compare
 * them with the CPU's reference, and show the frame. Every word on its screens
 * is drawn by the GPU (an 8x8 bitmap font in a texture), so a readable screen
 * is itself a rendered frame.
 *
 *   gpu-frame [OPTIONS] test            the four scenes, checked off screen and on screen
 *   gpu-frame [OPTIONS] card            a full-screen result card (--title, --status, --line, --cell)
 *   gpu-frame [OPTIONS] soak SECONDS    an animated scene with fps, checked every 30 frames
 *   gpu-frame selftest                  the CPU reference and comparison alone (no GPU needed)
 *
 * Options:
 *   --backend auto|kms|wayland|headless   auto: wayland when WAYLAND_DISPLAY is set, else kms
 *   --card /dev/dri/cardN                 kms: the display (default: the first with a connected output)
 *   --render /dev/dri/renderDN            kms: the GPU (default: the first render node)
 *   --size WxH                            headless frame size (default 1024x768)
 *   --hold SECONDS                        keep the frame on screen (default 5; card 3)
 *   --ppm FILE                            also write the frame as read back from the GPU
 *   --power FILE                          a sysfs file (runtime_status) to show live on screen
 *   --allow-software                      do not fail on a CPU rasterizer (host testing)
 *   card: --title TEXT --status PASS|FAIL|SKIP|INFO --line TEXT... --cell NAME=STATUS...
 *
 * Output: RESULT lines on stdout. Exit 0 all checks passed, 1 a check failed,
 * 2 no EGL/GLES2, 3 nothing could be shown (backend), 4 a CPU rasterizer drew.
 */

#include <errno.h>
#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "display.h"
#include "font8x8.h"
#include "reference.h"

#define MAX_LINES 32
#define MAX_CELLS 64
#define FBO_N 256	/* the off-screen check size */

static struct {
	const char *backend, *card, *render, *ppm, *power;
	const char *title, *status;
	const char *lines[MAX_LINES];
	int nlines;
	const char *cells[MAX_CELLS];
	int ncells;
	int width, height;
	double hold;
	int hold_set, allow_software;
} opt = { .width = 1024, .height = 768, .hold = 5 };

static struct display disp;
static const char *renderer = "";
static int software;

/* ------------------------------------------------------------------ GL */

struct vtx { float x, y, u, v, r, g, b, a; };

static GLuint prog, tex_white, tex_font, tex_scene;
static GLint loc_pos, loc_uv, loc_col, loc_xform, loc_texmix;

static const char *vs_src =
	"attribute vec2 pos;\n"
	"attribute vec2 uv;\n"
	"attribute vec4 col;\n"
	"uniform vec4 xform;\n"	/* ndc = pos * xform.xy + xform.zw */
	"varying vec2 v_uv;\n"
	"varying vec4 v_col;\n"
	"void main() {\n"
	"  v_uv = uv;\n"
	"  v_col = col;\n"
	"  gl_Position = vec4(pos * xform.xy + xform.zw, 0.0, 1.0);\n"
	"}\n";

static const char *fs_src =
	"#ifdef GL_FRAGMENT_PRECISION_HIGH\n"
	"precision highp float;\n"
	"#else\n"
	"precision mediump float;\n"
	"#endif\n"
	"uniform sampler2D tex;\n"
	"uniform float texmix;\n"
	"varying vec2 v_uv;\n"
	"varying vec4 v_col;\n"
	"void main() {\n"
	"  gl_FragColor = v_col * mix(vec4(1.0), texture2D(tex, v_uv), texmix);\n"
	"}\n";

static GLuint shader(GLenum type, const char *src)
{
	GLuint s = glCreateShader(type);
	GLint ok = 0;
	glShaderSource(s, 1, &src, NULL);
	glCompileShader(s);
	glGetShaderiv(s, GL_COMPILE_STATUS, &ok);
	if (!ok) {
		char log[1024] = "";
		glGetShaderInfoLog(s, sizeof(log), NULL, log);
		fprintf(stderr, "gpu-frame: shader compile failed: %s\n", log);
		return 0;
	}
	return s;
}

static GLuint texture(int w, int h, GLenum fmt, const void *data)
{
	GLuint t;
	glGenTextures(1, &t);
	glBindTexture(GL_TEXTURE_2D, t);
	glPixelStorei(GL_UNPACK_ALIGNMENT, 1);
	glTexImage2D(GL_TEXTURE_2D, 0, fmt, w, h, 0, fmt, GL_UNSIGNED_BYTE, data);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
	return t;
}

static int gl_setup(void)
{
	GLuint vs = shader(GL_VERTEX_SHADER, vs_src), fs = shader(GL_FRAGMENT_SHADER, fs_src);
	GLint ok = 0;
	if (!vs || !fs)
		return -1;
	prog = glCreateProgram();
	glAttachShader(prog, vs);
	glAttachShader(prog, fs);
	glLinkProgram(prog);
	glGetProgramiv(prog, GL_LINK_STATUS, &ok);
	if (!ok) {
		char log[1024] = "";
		glGetProgramInfoLog(prog, sizeof(log), NULL, log);
		fprintf(stderr, "gpu-frame: program link failed: %s\n", log);
		return -1;
	}
	glUseProgram(prog);
	loc_pos = glGetAttribLocation(prog, "pos");
	loc_uv = glGetAttribLocation(prog, "uv");
	loc_col = glGetAttribLocation(prog, "col");
	loc_xform = glGetUniformLocation(prog, "xform");
	loc_texmix = glGetUniformLocation(prog, "texmix");
	glUniform1i(glGetUniformLocation(prog, "tex"), 0);
	glEnableVertexAttribArray(loc_pos);
	glEnableVertexAttribArray(loc_uv);
	glEnableVertexAttribArray(loc_col);

	static const uint8_t white[4] = { 255, 255, 255, 255 };
	tex_white = texture(1, 1, GL_RGBA, white);
	uint8_t texels[TEX_SIZE * TEX_SIZE * 4];
	texture_texels(texels);
	tex_scene = texture(TEX_SIZE, TEX_SIZE, GL_RGBA, texels);
	/* the font atlas: 16 x 6 glyphs of 8 x 8, luminance 255, alpha = the glyph's pixel */
	static uint8_t atlas[48][128][2];
	for (int c = 0; c < 96; c++)
		for (int row = 0; row < 8; row++)
			for (int col = 0; col < 8; col++) {
				uint8_t *p = atlas[(c / 16) * 8 + row][(c % 16) * 8 + col];
				p[0] = 255;
				p[1] = (font8x8[c][row] >> col) & 1 ? 255 : 0;
			}
	tex_font = texture(128, 48, GL_LUMINANCE_ALPHA, atlas);
	glDisable(GL_DITHER);
	glDisable(GL_DEPTH_TEST);
	glDisable(GL_CULL_FACE);
	return glGetError() == GL_NO_ERROR ? 0 : -1;
}

static void draw(GLenum mode, const struct vtx *v, int n, GLuint tex, float texmix)
{
	glBindTexture(GL_TEXTURE_2D, tex);
	glUniform1f(loc_texmix, texmix);
	glVertexAttribPointer(loc_pos, 2, GL_FLOAT, GL_FALSE, sizeof(*v), &v->x);
	glVertexAttribPointer(loc_uv, 2, GL_FLOAT, GL_FALSE, sizeof(*v), &v->u);
	glVertexAttribPointer(loc_col, 4, GL_FLOAT, GL_FALSE, sizeof(*v), &v->r);
	glDrawArrays(mode, 0, n);
}

/* two triangles; corners in the order (x0,y0) (x1,y0) (x0,y1) (x1,y1) take c[0..3] */
static int quad(struct vtx *v, float x0, float y0, float x1, float y1, float u0, float v0, float u1,
		float v1, const float c[4][4])
{
	const struct vtx k[4] = {
		{ x0, y0, u0, v0, c[0][0], c[0][1], c[0][2], c[0][3] },
		{ x1, y0, u1, v0, c[1][0], c[1][1], c[1][2], c[1][3] },
		{ x0, y1, u0, v1, c[2][0], c[2][1], c[2][2], c[2][3] },
		{ x1, y1, u1, v1, c[3][0], c[3][1], c[3][2], c[3][3] },
	};
	v[0] = k[0], v[1] = k[1], v[2] = k[2], v[3] = k[2], v[4] = k[1], v[5] = k[3];
	return 6;
}

static void solid4(float c[4][4], float r, float g, float b, float a)
{
	for (int i = 0; i < 4; i++)
		c[i][0] = r, c[i][1] = g, c[i][2] = b, c[i][3] = a;
}

/* ------------------------------------------------------------------ scenes */

/* Draw a scene into the square (x, y, n) of the current framebuffer, GL coordinates. */
static void scene_draw(enum scene s, int x, int y, int n)
{
	struct vtx v[64];
	float c[4][4];
	int k = 0;
	glViewport(x, y, n, n);
	glScissor(x, y, n, n);
	glEnable(GL_SCISSOR_TEST);
	glUniform4f(loc_xform, 2, 2, -1, -1);	/* scene units 0..1 */
	glDisable(GL_BLEND);
	glClearColor(0, 0, 0, 1);
	glClear(GL_COLOR_BUFFER_BIT);
	switch (s) {
	case SCENE_BARS:
		for (int b = 0; b < 8; b++) {
			solid4(c, bar_rgb[b][0] / 255.f, bar_rgb[b][1] / 255.f, bar_rgb[b][2] / 255.f, 1);
			k += quad(v + k, b / 8.f, 0, (b + 1) / 8.f, 1, 0, 0, 0, 0, c);
		}
		draw(GL_TRIANGLES, v, k, tex_white, 0);
		break;
	case SCENE_GRADIENT: {
		const float g[4][4] = { { 0, 0, 1, 1 }, { 1, 0, 0, 1 }, { 0, 1, 1, 1 }, { 1, 1, 0, 1 } };
		k = quad(v, 0, 0, 1, 1, 0, 0, 0, 0, g);
		draw(GL_TRIANGLES, v, k, tex_white, 0);
		break;
	}
	case SCENE_TEXTURE:
		solid4(c, 1, 1, 1, 1);
		k = quad(v, 0, 0, 1, 1, 0, 0, 1, 1, c);
		draw(GL_TRIANGLES, v, k, tex_scene, 1);
		break;
	case SCENE_BLEND:
		glClearColor(blend_clear[0], blend_clear[1], blend_clear[2], 1);
		glClear(GL_COLOR_BUFFER_BIT);
		glEnable(GL_BLEND);
		glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
		for (int t = 0; t < 2; t++) {
			for (int i = 0; i < 3; i++)
				v[i] = (struct vtx){ blend_tri[t][i][0], blend_tri[t][i][1], 0, 0,
						     blend_rgba[t][0], blend_rgba[t][1], blend_rgba[t][2],
						     blend_rgba[t][3] };
			draw(GL_TRIANGLES, v, 3, tex_white, 0);
		}
		glDisable(GL_BLEND);
		break;
	default:
		break;
	}
	glDisable(GL_SCISSOR_TEST);
}

struct check { int pass; struct compare c; };

static int check_region(enum scene s, int x, int y, int n, struct check *out)
{
	size_t px = (size_t)n * n;
	uint8_t *got = malloc(px * 4), *want = malloc(px * 4), *mask = malloc(px);
	glPixelStorei(GL_PACK_ALIGNMENT, 1);
	glReadPixels(x, y, n, n, GL_RGBA, GL_UNSIGNED_BYTE, got);
	reference_render(s, n, want, mask);
	out->pass = compare_rgb(got, want, mask, n, scene_tolerance(s), &out->c);
	free(got), free(want), free(mask);
	return out->pass;
}

static void print_check(const char *where, enum scene s, int n, const struct check *k)
{
	printf("RESULT %s-%s %s %dx%d maxdiff %d, %ld of %ld pixels over tolerance %d",
	       where, scene_name[s], k->pass ? "PASS" : "FAIL", n, n, k->c.maxdiff, k->c.bad,
	       k->c.compared, scene_tolerance(s));
	if (k->c.bad)
		printf(" (first at %d,%d: got %d,%d,%d want %d,%d,%d)", k->c.first_x, k->c.first_y,
		       k->c.got[0], k->c.got[1], k->c.got[2], k->c.want[0], k->c.want[1], k->c.want[2]);
	printf("\n");
}

/* Render a scene off screen at n x n and check it. Leaves the frame's framebuffer bound. */
static int check_offscreen(enum scene s, int n, struct check *out)
{
	static GLuint fbo, tex;
	static int size;
	if (size != n) {
		if (fbo)
			glDeleteFramebuffers(1, &fbo), glDeleteTextures(1, &tex);
		glGenTextures(1, &tex);
		glBindTexture(GL_TEXTURE_2D, tex);
		glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, n, n, 0, GL_RGBA, GL_UNSIGNED_BYTE, NULL);
		glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
		glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
		glGenFramebuffers(1, &fbo);
		glBindFramebuffer(GL_FRAMEBUFFER, fbo);
		glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, tex, 0);
		size = n;
	}
	glBindFramebuffer(GL_FRAMEBUFFER, fbo);
	int ok = glCheckFramebufferStatus(GL_FRAMEBUFFER) == GL_FRAMEBUFFER_COMPLETE;
	if (ok) {
		scene_draw(s, 0, 0, n);
		ok = check_region(s, 0, 0, n, out);
	} else {
		memset(out, 0, sizeof(*out));
	}
	glBindFramebuffer(GL_FRAMEBUFFER, disp.fbo);
	return ok;
}

/* ------------------------------------------------------------------ UI, pixels from the top left */

static const float col_pass[4] = { 0.10f, 0.62f, 0.22f, 1 }, col_fail[4] = { 0.80f, 0.12f, 0.10f, 1 },
		   col_skip[4] = { 0.80f, 0.55f, 0.08f, 1 }, col_info[4] = { 0.15f, 0.35f, 0.75f, 1 },
		   col_text[4] = { 0.95f, 0.95f, 0.95f, 1 }, col_dim[4] = { 0.65f, 0.68f, 0.72f, 1 },
		   col_bg[4] = { 0.07f, 0.08f, 0.10f, 1 }, col_panel[4] = { 0, 0, 0, 0.55f };

static const float *status_colour(const char *s)
{
	if (!s)
		return col_info;
	if (!strncmp(s, "PASS", 4))
		return col_pass;
	if (!strncmp(s, "FAIL", 4))
		return col_fail;
	if (!strncmp(s, "SKIP", 4))
		return col_skip;
	return col_info;
}

static void ui_begin(void)
{
	glViewport(0, 0, disp.width, disp.height);
	glUniform4f(loc_xform, 2.f / disp.width, -2.f / disp.height, -1, 1);
	glEnable(GL_BLEND);
	glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
}

static void rect(float x, float y, float w, float h, const float c[4])
{
	struct vtx v[6];
	float cc[4][4];
	solid4(cc, c[0], c[1], c[2], c[3]);
	quad(v, x, y, x + w, y + h, 0, 0, 0, 0, cc);
	draw(GL_TRIANGLES, v, 6, tex_white, 0);
}

static float text(float x, float y, float scale, const float c[4], const char *s)
{
	static struct vtx v[6 * 512];
	float cc[4][4];
	int k = 0;
	solid4(cc, c[0], c[1], c[2], c[3]);
	for (; *s && k < 6 * 512; s++) {
		int ch = (unsigned char)*s;
		if (ch < 32 || ch > 127)
			ch = '?';
		ch -= 32;
		float u0 = (ch % 16) * 8 / 128.f, v0 = (ch / 16) * 8 / 48.f;
		k += quad(v + k, x, y, x + 8 * scale, y + 8 * scale, u0, v0, u0 + 8 / 128.f, v0 + 8 / 48.f, cc);
		x += 8 * scale;
	}
	draw(GL_TRIANGLES, v, k, tex_font, 1);
	return x;
}

/* Text wrapped to width; returns the y below it. */
static float text_wrapped(float x, float y, float scale, float width, const float c[4], const char *s)
{
	int per = (int)(width / (8 * scale));
	char buf[512];
	if (per < 1)
		per = 1;
	while (*s) {
		int n = (int)strlen(s);
		if (n > per) {
			n = per;
			for (int i = per; i > per / 2; i--)
				if (s[i] == ' ') {
					n = i;
					break;
				}
		}
		if (n > (int)sizeof(buf) - 1)
			n = sizeof(buf) - 1;
		memcpy(buf, s, n);
		buf[n] = 0;
		if (c)
			text(x, y, scale, c, buf);
		y += 10 * scale;
		s += n;
		while (*s == ' ')
			s++;
	}
	return y;
}

static float fit_scale(const char *s, float width, float maxh)
{
	float sc = width / (8.f * (strlen(s) ? strlen(s) : 1));
	if (sc > maxh / 8)
		sc = maxh / 8;
	return sc < 1 ? 1 : floorf(sc);
}

/* The size for body text: about 48 characters across the shorter side. */
static float body_scale(void)
{
	int m = disp.width < disp.height ? disp.width : disp.height;
	float s = floorf(m / (8.f * 48));
	return s < 1 ? 1 : s;
}

static void read_power(char *buf, size_t len)
{
	FILE *f = opt.power ? fopen(opt.power, "r") : NULL;
	buf[0] = 0;
	if (!f)
		return;
	if (fgets(buf, (int)len, f))
		buf[strcspn(buf, "\n")] = 0;
	fclose(f);
}

static void footer_text(char *line, size_t len, const char *extra)
{
	snprintf(line, len, "drawn by %s  [%s/%s]%s%s", renderer, disp.backend, disp.present,
		 extra ? "  " : "", extra ? extra : "");
}

/* The height of the footer strip at the bottom of every screen. */
static float footer_height(float bs, const char *extra)
{
	char line[512];
	float m = disp.width / 40.f;
	footer_text(line, sizeof(line), extra);
	return text_wrapped(0, 0, bs, disp.width - 2 * m, NULL, line) + m;
}

static void footer(float bs, const char *extra)
{
	char line[512];
	float m = disp.width / 40.f, h = footer_height(bs, extra);
	footer_text(line, sizeof(line), extra);
	rect(0, disp.height - h, disp.width, h, col_panel);
	text_wrapped(m, disp.height - h + m / 2, bs, disp.width - 2 * m, software ? col_fail : col_dim, line);
}

static void write_ppm(const char *path)
{
	int w = disp.width, h = disp.height;
	uint8_t *p = malloc((size_t)w * h * 4);
	FILE *f = fopen(path, "wb");
	if (!p || !f) {
		fprintf(stderr, "gpu-frame: cannot write %s: %s\n", path, strerror(errno));
		free(p);
		if (f)
			fclose(f);
		return;
	}
	glPixelStorei(GL_PACK_ALIGNMENT, 1);
	glReadPixels(0, 0, w, h, GL_RGBA, GL_UNSIGNED_BYTE, p);
	fprintf(f, "P6\n%d %d\n255\n", w, h);
	for (int y = h - 1; y >= 0; y--)
		for (int x = 0; x < w; x++)
			fwrite(p + ((size_t)y * w + x) * 4, 1, 3, f);
	fclose(f);
	free(p);
}

static double now(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec + t.tv_nsec / 1e9;
}

static void hold(double seconds)
{
	double end = now() + seconds;
	while (!display_quit && now() < end) {
		disp.poll(&disp);
		usleep(50000);
	}
}

static int present(void)
{
	if (opt.ppm)
		write_ppm(opt.ppm);
	if (disp.swap(&disp)) {
		printf("RESULT present FAIL %s/%s: the frame could not be shown\n", disp.backend, disp.present);
		return -1;
	}
	return 0;
}

/* ------------------------------------------------------------------ modes */

static int mode_test(void)
{
	struct check off[SCENE_COUNT], on[SCENE_COUNT];
	int fails = 0;
	float m = disp.width / 40.f, bs = body_scale(), ts = bs * 2;

	/* 1: each scene off screen at 256 x 256 */
	for (int s = 0; s < SCENE_COUNT; s++) {
		check_offscreen((enum scene)s, FBO_N, &off[s]);
		print_check("fbo", (enum scene)s, FBO_N, &off[s]);
		fails += !off[s].pass;
	}

	/* 2: the frame itself: the scenes as tiles, read back from the frame before it is shown */
	int sw_fail = software && !opt.allow_software;
	const char *foot = sw_fail ? "SOFTWARE RENDERER: NOT A GPU FRAME" : NULL;
	float fh = footer_height(bs, foot);
	float head = m + 8 * ts + m + 2 * 10 * bs + m;
	float banner = 8 * ts * 2 + 2 * m;
	float label = 2 * 10 * bs + m;
	int nw = (int)((disp.width - 3 * m) / 2), nh = (int)((disp.height - head - banner - fh - 2 * label - m) / 2);
	int n = (nw < nh ? nw : nh) & ~15;
	if (n < 16)
		n = 16;
	float gx = (disp.width - 2 * n - m) / 2;
	glBindFramebuffer(GL_FRAMEBUFFER, disp.fbo);
	glViewport(0, 0, disp.width, disp.height);
	glClearColor(col_bg[0], col_bg[1], col_bg[2], 1);
	glClear(GL_COLOR_BUFFER_BIT);
	int tx[SCENE_COUNT], ty[SCENE_COUNT];
	for (int s = 0; s < SCENE_COUNT; s++) {
		float left = gx + (s % 2) * (n + m), top = head + (s / 2) * (n + label);
		tx[s] = (int)left, ty[s] = (int)(disp.height - top - n);	/* GL: from the bottom */
		scene_draw((enum scene)s, tx[s], ty[s], n);
	}
	for (int s = 0; s < SCENE_COUNT; s++) {
		check_region((enum scene)s, tx[s], ty[s], n, &on[s]);
		print_check("frame", (enum scene)s, n, &on[s]);
		fails += !on[s].pass;
	}

	printf("RESULT renderer %s \"%s\"%s\n", sw_fail ? "FAIL" : "PASS", renderer,
	       software ? " is a CPU rasterizer, not the GPU" : "");
	const char *verdict = fails || sw_fail ? "FAIL" : "PASS";

	/* the rest of the frame: title, labels, verdict */
	ui_begin();
	text(m, m, ts, col_text, "GPU FRAME");
	char line[512];
	snprintf(line, sizeof(line), "%s", renderer);
	text_wrapped(m, m + 8 * ts + m, bs, disp.width - 2 * m, software ? col_fail : col_dim, line);
	for (int s = 0; s < SCENE_COUNT; s++) {
		float left = tx[s], top = disp.height - ty[s] - n;
		snprintf(line, sizeof(line), "%s", scene_title[s]);
		text(left, top + n + m / 3, bs, col_text, line);
		float x = text(left, top + n + m / 3 + 10 * bs, bs, col_dim, "fbo ");
		x = text(x, top + n + m / 3 + 10 * bs, bs, off[s].pass ? col_pass : col_fail,
			 off[s].pass ? "ok" : "BAD");
		x = text(x, top + n + m / 3 + 10 * bs, bs, col_dim, "  frame ");
		text(x, top + n + m / 3 + 10 * bs, bs, on[s].pass ? col_pass : col_fail, on[s].pass ? "ok" : "BAD");
	}
	float by = disp.height - banner - fh;
	rect(0, by, disp.width, banner, status_colour(verdict));
	snprintf(line, sizeof(line), "%s", verdict);
	float vs = fit_scale(line, disp.width - 2 * m, banner - m);
	text((disp.width - strlen(line) * 8 * vs) / 2, by + (banner - 8 * vs) / 2, vs, col_text, line);
	footer(bs, foot);
	if (glGetError() != GL_NO_ERROR) {
		printf("RESULT gl FAIL a GL error while drawing the frame\n");
		fails++;
	}
	if (present())
		return 3;
	printf("RESULT frame %s %d of %d checks passed, %dx%d, shown by %s/%s%s%s\n", verdict,
	       2 * SCENE_COUNT - fails, 2 * SCENE_COUNT, disp.width, disp.height, disp.backend, disp.present,
	       disp.note[0] ? " because " : "", disp.note);
	fflush(stdout);
	hold(opt.hold);
	if (sw_fail)
		return 4;
	return fails ? 1 : 0;
}

/* A small off-screen bars check on every card, so each card is GPU evidence too. */
static int mini_check(void)
{
	struct check k;
	check_offscreen(SCENE_BARS, 64, &k);
	return k.pass;
}

static int mode_card(void)
{
	float m = disp.width / 40.f, bs = body_scale(), ts = bs * 2;
	const char *status = opt.status ? opt.status : "INFO";
	int ok = mini_check();
	char line[512];

	glBindFramebuffer(GL_FRAMEBUFFER, disp.fbo);
	glViewport(0, 0, disp.width, disp.height);
	glClearColor(col_bg[0], col_bg[1], col_bg[2], 1);
	glClear(GL_COLOR_BUFFER_BIT);
	ui_begin();
	float y = m;
	y = text_wrapped(m, y, ts, disp.width - 2 * m, col_text, opt.title ? opt.title : "gpu-check") + m / 2;
	float bh = disp.height * 0.22f;
	rect(0, y, disp.width, bh, status_colour(status));
	float vs = fit_scale(status, disp.width - 2 * m, bh - m);
	text((disp.width - strlen(status) * 8 * vs) / 2, y + (bh - 8 * vs) / 2, vs, col_text, status);
	y += bh + m;
	for (int i = 0; i < opt.nlines && y < disp.height - 20 * bs; i++)
		y = text_wrapped(m, y, bs, disp.width - 2 * m, col_text, opt.lines[i]);
	if (opt.ncells) {
		/* the grid: one cell per NAME=STATUS, coloured by its status */
		y += m / 2;
		int cols = opt.ncells < 4 ? opt.ncells : 4;
		float cw = (disp.width - (cols + 1) * m / 2) / cols, ch = 10 * bs * 2 + m / 2;
		float cs = bs;
		/* shrink the cell text (to 60% at most) so the longest name fits on one line */
		size_t longest = 1;
		for (int i = 0; i < opt.ncells; i++) {
			const char *eq = strchr(opt.cells[i], '=');
			size_t n = eq ? (size_t)(eq - opt.cells[i]) : strlen(opt.cells[i]);
			if (n > longest)
				longest = n;
		}
		if ((cw - m / 2) / (8 * longest) < cs)
			cs = (cw - m / 2) / (8 * longest);
		if (cs < bs * 0.6f)
			cs = bs * 0.6f;
		for (int i = 0; i < opt.ncells; i++) {
			char name[128];
			const char *eq = strchr(opt.cells[i], '=');
			snprintf(name, sizeof(name), "%.*s", eq ? (int)(eq - opt.cells[i]) : (int)strlen(opt.cells[i]),
				 opt.cells[i]);
			const char *st = eq ? eq + 1 : "";
			float cx = m / 2 + (i % cols) * (cw + m / 2), cy = y + (i / cols) * (ch + m / 2);
			if (cy + ch > disp.height - footer_height(bs, "GPU check ok  power suspended"))
				break;
			rect(cx, cy, cw, ch, status_colour(st));
			int maxc = (int)((cw - m / 2) / (8 * cs));
			snprintf(line, sizeof(line), "%.*s", maxc > 0 ? maxc : 1, name);
			text(cx + m / 4, cy + m / 4, cs, col_text, line);
			snprintf(line, sizeof(line), "%.*s", maxc > 0 ? maxc : 1, st);
			text(cx + m / 4, cy + m / 4 + 10 * cs, cs, col_text, line);
		}
	}
	char power[64], extra[128];
	read_power(power, sizeof(power));
	snprintf(extra, sizeof(extra), "GPU check %s%s%s", ok ? "ok" : "BAD", power[0] ? "  power " : "", power);
	footer(bs, extra);
	if (present())
		return 3;
	printf("RESULT card %s \"%s\" drawn by \"%s\" (%s/%s), GPU check %s\n", status,
	       opt.title ? opt.title : "", renderer, disp.backend, disp.present, ok ? "PASS" : "FAIL");
	fflush(stdout);
	hold(opt.hold);
	if (software && !opt.allow_software)
		return 4;
	return ok ? 0 : 1;
}

static void hsv(float h, float out[3])
{
	h = fmodf(h, 1.f) * 6;
	float f = h - floorf(h), q = 1 - f;
	switch ((int)h % 6) {
	case 0: out[0] = 1, out[1] = f, out[2] = 0; break;
	case 1: out[0] = q, out[1] = 1, out[2] = 0; break;
	case 2: out[0] = 0, out[1] = 1, out[2] = f; break;
	case 3: out[0] = 0, out[1] = q, out[2] = 1; break;
	case 4: out[0] = f, out[1] = 0, out[2] = 1; break;
	default: out[0] = 1, out[1] = 0, out[2] = q; break;
	}
}

static int mode_soak(double seconds)
{
	double t0 = now(), last = t0, report = t0, power_t = 0;
	long frames = 0, last_frames = 0, checks = 0, bad = 0, glerr = 0;
	float fps = 0, m = disp.width / 40.f, bs = body_scale();
	char power[64] = "", line[256];
	int swap_fail = 0;

	while (!display_quit) {
		double t = now() - t0;
		if (t >= seconds)
			break;
		if (frames % 30 == 0) {
			struct check k;
			enum scene s = (enum scene)((frames / 30) % SCENE_COUNT);
			checks++;
			if (!check_offscreen(s, 64, &k)) {
				bad++;
				print_check("soak", s, 64, &k);
			}
		}
		glBindFramebuffer(GL_FRAMEBUFFER, disp.fbo);
		glViewport(0, 0, disp.width, disp.height);
		float W = disp.width, H = disp.height;
		struct vtx v[6 * 64];
		float c[4][4];
		ui_begin();
		glDisable(GL_BLEND);
		/* background: a slowly turning gradient */
		for (int i = 0; i < 4; i++) {
			float h[3];
			hsv((float)t * 0.05f + i * 0.25f, h);
			c[i][0] = h[0] * 0.35f, c[i][1] = h[1] * 0.35f, c[i][2] = h[2] * 0.35f, c[i][3] = 1;
		}
		quad(v, 0, 0, W, H, 0, 0, 0, 0, c);
		draw(GL_TRIANGLES, v, 6, tex_white, 0);
		glEnable(GL_BLEND);
		/* a ring of blended triangles */
		float cx = W / 2, cy = H / 2, r = (W < H ? W : H) * 0.38f;
		int k = 0;
		for (int i = 0; i < 24; i++) {
			float a0 = (float)t * 0.8f + i * 6.2831853f / 24, a1 = a0 + 0.4f, col[3];
			hsv(i / 24.f + (float)t * 0.1f, col);
			v[k++] = (struct vtx){ cx, cy, 0, 0, col[0], col[1], col[2], 0.15f };
			v[k++] = (struct vtx){ cx + r * cosf(a0), cy + r * sinf(a0), 0, 0, col[0], col[1], col[2], 0.7f };
			v[k++] = (struct vtx){ cx + r * cosf(a1), cy + r * sinf(a1), 0, 0, col[0], col[1], col[2], 0.7f };
		}
		draw(GL_TRIANGLES, v, k, tex_white, 0);
		/* the scene texture, spinning */
		float q = r * 0.45f, a = (float)t * -1.3f, cs = cosf(a) * q, sn = sinf(a) * q;
		const float corner[4][2] = { { -1, -1 }, { 1, -1 }, { -1, 1 }, { 1, 1 } };
		struct vtx tq[4];
		for (int i = 0; i < 4; i++)
			tq[i] = (struct vtx){ cx + corner[i][0] * cs - corner[i][1] * sn,
					      cy + corner[i][0] * sn + corner[i][1] * cs,
					      (corner[i][0] + 1) / 2, (corner[i][1] + 1) / 2, 1, 1, 1, 1 };
		struct vtx tv[6] = { tq[0], tq[1], tq[2], tq[2], tq[1], tq[3] };
		draw(GL_TRIANGLES, tv, 6, tex_scene, 1);
		/* scrolling colour bars */
		float bw = W / 8, off = fmodf((float)t * W * 0.1f, bw), by = H - footer_height(bs, NULL) - m - H * 0.06f;
		k = 0;
		for (int b = -1; b < 9; b++) {
			const uint8_t *rgb = bar_rgb[((b - (int)((float)t * W * 0.1f / bw)) % 8 + 8) % 8];
			solid4(c, rgb[0] / 255.f, rgb[1] / 255.f, rgb[2] / 255.f, 1);
			k += quad(v + k, b * bw + off, by, (b + 1) * bw + off, by + H * 0.06f, 0, 0, 0, 0, c);
		}
		draw(GL_TRIANGLES, v, k, tex_white, 0);
		/* the overlay */
		if (now() - power_t > 1) {
			read_power(power, sizeof(power));
			power_t = now();
		}
		rect(0, 0, W, 8 * bs * 2 + 3 * 10 * bs + 2 * m, col_panel);
		snprintf(line, sizeof(line), "SOAK %ld", frames);
		text(m, m, bs * 2, col_text, line);
		snprintf(line, sizeof(line), "%.1f fps   %d:%02d / %d:%02d", fps, (int)t / 60, (int)t % 60,
			 (int)seconds / 60, (int)seconds % 60);
		text(m, m + 20 * bs, bs, col_text, line);
		snprintf(line, sizeof(line), "checks %ld, bad %ld   GL errors %ld", checks, bad, glerr);
		text(m, m + 30 * bs, bs, bad || glerr ? col_fail : col_pass, line);
		snprintf(line, sizeof(line), "GPU power: %s", power[0] ? power : "-");
		text(m, m + 40 * bs, bs, col_dim, line);
		rect(m, m + 50 * bs, (W - 2 * m) * (float)(t / seconds), bs, col_pass);
		footer(bs, NULL);
		if (glGetError() != GL_NO_ERROR)
			glerr++;
		if (opt.ppm && frames == 60)
			write_ppm(opt.ppm);
		if (disp.swap(&disp)) {
			swap_fail = 1;
			break;
		}
		disp.poll(&disp);
		frames++;
		double tn = now();
		if (tn - last >= 1) {
			fps = (float)((frames - last_frames) / (tn - last));
			last = tn, last_frames = frames;
		}
		if (tn - report >= 10) {
			printf("SOAK t=%.0f frames=%ld fps=%.1f checks=%ld bad=%ld power=%s\n", tn - t0, frames,
			       fps, checks, bad, power[0] ? power : "-");
			fflush(stdout);
			report = tn;
		}
	}
	double el = now() - t0;
	int pass = !swap_fail && !bad && !glerr && frames > 0 && !(software && !opt.allow_software);
	printf("RESULT soak %s %ld frames in %.0f s (%.1f fps average), %ld checks, %ld bad, %ld GL errors%s%s\n",
	       pass ? "PASS" : "FAIL", frames, el, el > 0 ? frames / el : 0, checks, bad, glerr,
	       swap_fail ? ", a frame could not be shown" : "", display_quit ? ", stopped early" : "");
	if (software && !opt.allow_software)
		return 4;
	return pass ? 0 : 1;
}

static int mode_selftest(void)
{
	int f = reference_selftest();
	/* the font: every printable glyph but space has pixels; show a sample to look at */
	for (int c = 1; c < 95; c++) {
		int any = 0;
		for (int r = 0; r < 8; r++)
			any |= font8x8[c][r];
		if (!any) {
			printf("selftest FAIL: glyph '%c' is empty\n", c + 32);
			f++;
		}
	}
	const char *sample = "PASS FAIL SKIP 0123456789 gpu-check";
	for (int r = 0; r < 8; r++) {
		for (const char *s = sample; *s; s++)
			for (int col = 0; col < 8; col++)
				putchar((font8x8[*s - 32][r] >> col) & 1 ? '#' : ' ');
		putchar('\n');
	}
	printf("RESULT selftest %s %d failures (reference scenes at 16, 256, 400, 768; comparison; "
	       "renderer names; font)\n", f ? "FAIL" : "PASS", f);
	return f ? 1 : 0;
}

/* ------------------------------------------------------------------ main */

static void on_signal(int sig)
{
	(void)sig;
	display_quit = 1;
}

static void usage(void)
{
	fprintf(stderr,
		"usage: gpu-frame [OPTIONS] test | card | soak SECONDS | selftest\n"
		"  --backend auto|kms|wayland|headless  --card DEV  --render DEV  --size WxH\n"
		"  --hold SECONDS  --ppm FILE  --power FILE  --allow-software\n"
		"  card: --title TEXT --status PASS|FAIL|SKIP|INFO --line TEXT... --cell NAME=STATUS...\n");
	exit(2);
}

int main(int argc, char **argv)
{
	const char *mode = NULL;
	double soak_s = 300;
	setvbuf(stdout, NULL, _IOLBF, 0);
	for (int i = 1; i < argc; i++) {
		const char *a = argv[i];
#define ARG() (i + 1 < argc ? argv[++i] : (usage(), ""))
		if (!strcmp(a, "--backend"))
			opt.backend = ARG();
		else if (!strcmp(a, "--card"))
			opt.card = ARG();
		else if (!strcmp(a, "--render"))
			opt.render = ARG();
		else if (!strcmp(a, "--size")) {
			if (sscanf(ARG(), "%dx%d", &opt.width, &opt.height) != 2)
				usage();
		} else if (!strcmp(a, "--hold"))
			opt.hold = atof(ARG()), opt.hold_set = 1;
		else if (!strcmp(a, "--ppm"))
			opt.ppm = ARG();
		else if (!strcmp(a, "--power"))
			opt.power = ARG();
		else if (!strcmp(a, "--allow-software"))
			opt.allow_software = 1;
		else if (!strcmp(a, "--title"))
			opt.title = ARG();
		else if (!strcmp(a, "--status"))
			opt.status = ARG();
		else if (!strcmp(a, "--line")) {
			const char *l = ARG();
			if (opt.nlines < MAX_LINES)
				opt.lines[opt.nlines++] = l;
		} else if (!strcmp(a, "--cell")) {
			const char *c = ARG();
			if (opt.ncells < MAX_CELLS)
				opt.cells[opt.ncells++] = c;
		} else if (!strcmp(a, "--selftest-reference") || !strcmp(a, "selftest"))
			mode = "selftest";
		else if (a[0] == '-')
			usage();
		else if (!mode) {
			mode = a;
			if (!strcmp(mode, "soak") && i + 1 < argc && argv[i + 1][0] != '-')
				soak_s = atof(argv[++i]);
		} else
			usage();
	}
	if (!mode)
		mode = "test";
	if (!strcmp(mode, "selftest"))
		return mode_selftest();
	if (strcmp(mode, "test") && strcmp(mode, "card") && strcmp(mode, "soak"))
		usage();
	if (!strcmp(mode, "card") && !opt.hold_set)
		opt.hold = 3;
	if (opt.width < 16 || opt.height < 16)
		usage();

	signal(SIGINT, on_signal);
	signal(SIGTERM, on_signal);
	signal(SIGPIPE, SIG_IGN);

	const char *be = opt.backend ? opt.backend : getenv("GPU_FRAME_BACKEND");
	if (!be || !strcmp(be, "auto"))
		be = getenv("WAYLAND_DISPLAY") ? "wayland" : "kms";
	int r;
	if (!strcmp(be, "kms"))
		r = display_open_kms(&disp, opt.card, opt.render);
	else if (!strcmp(be, "wayland"))
		r = display_open_wayland(&disp);
	else if (!strcmp(be, "headless"))
		r = display_open_headless(&disp, opt.width, opt.height);
	else
		usage(), r = -1;
	if (r) {
		printf("RESULT display FAIL no %s display (see the messages above)\n", be);
		return 3;
	}
	if (!strcmp(disp.backend, "headless"))
		opt.hold = 0;	/* nothing to look at */
	if (gl_setup()) {
		printf("RESULT gl FAIL GLES2 setup (shaders, textures) failed\n");
		disp.fini(&disp);
		return 2;
	}
	renderer = (const char *)glGetString(GL_RENDERER);
	if (!renderer)
		renderer = "";
	software = renderer_is_software(renderer);
	printf("GPU_FRAME renderer \"%s\" vendor \"%s\" version \"%s\" egl \"%s\" backend %s present %s "
	       "size %dx%d card %s render %s%s%s\n", renderer, (const char *)glGetString(GL_VENDOR),
	       (const char *)glGetString(GL_VERSION), eglQueryString(disp.dpy, EGL_VENDOR), disp.backend,
	       disp.present, disp.width, disp.height, disp.card[0] ? disp.card : "-",
	       disp.render[0] ? disp.render : "-", disp.note[0] ? " note: " : "", disp.note);

	if (!strcmp(mode, "test"))
		r = mode_test();
	else if (!strcmp(mode, "card"))
		r = mode_card();
	else
		r = mode_soak(soak_s);
	disp.fini(&disp);
	return r;
}
