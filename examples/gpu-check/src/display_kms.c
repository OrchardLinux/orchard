// SPDX-License-Identifier: MIT
/*
 * KMS backend: no compositor, gpu-frame is the DRM master of the display.
 *
 * On Apple SoCs the display controller (a card with connectors) and the GPU
 * (a render node, powervr) are different DRM devices. This backend does what
 * a wlroots compositor does there: it allocates two linear GBM buffers on the
 * GPU's render node, imports each into EGL (dma-buf EGLImage) as a GL
 * renderbuffer, and imports each into the display card (PRIME) as a
 * framebuffer. A frame is drawn into an off-screen texture (so read-backs see
 * it the right way up), copied by the GPU, flipped vertically, into the back
 * buffer, and that buffer is scanned out: "prime". No pixel passes the CPU.
 *
 * If any step of that fails (no linear buffer, no dma-buf import into EGL, the
 * display refuses the buffer), the CPU copies the read-back frame into a dumb
 * buffer on the display card instead: "copy". The note says why.
 */
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#include <drm_fourcc.h>
#include <gbm.h>
#include <xf86drm.h>
#include <xf86drmMode.h>

#include "display.h"
#include <GLES2/gl2ext.h>

struct scanout {
	struct gbm_bo *bo;
	EGLImage image;
	GLuint rb, fbo;
	uint32_t fb, handle;
};

struct kms {
	int card_fd, render_fd;
	struct gbm_device *gbm;
	uint32_t conn_id, crtc_id;
	drmModeModeInfo mode;
	drmModeCrtc *saved;
	int crtc_set, flip_ok;
	/* prime */
	struct scanout buf[2];
	int back;
	GLuint blit_prog, blit_tex_loc;
	/* copy */
	uint32_t dumb_handle, dumb_fb, dumb_pitch;
	uint64_t dumb_size;
	uint8_t *dumb_map, *pixels;
};

static void flip_done(int fd, unsigned int seq, unsigned int sec, unsigned int usec, void *data)
{
	(void)fd, (void)seq, (void)sec, (void)usec;
	*(int *)data = 1;
}

static int show_fb(struct kms *k, uint32_t fb)
{
	if (!k->crtc_set || !k->flip_ok) {
		if (drmModeSetCrtc(k->card_fd, k->crtc_id, fb, 0, 0, &k->conn_id, 1, &k->mode)) {
			fprintf(stderr, "gpu-frame: drmModeSetCrtc failed: %s\n", strerror(errno));
			return -1;
		}
		k->crtc_set = 1;
		return 0;
	}
	int done = 0;
	if (drmModePageFlip(k->card_fd, k->crtc_id, fb, DRM_MODE_PAGE_FLIP_EVENT, &done)) {
		/* some display drivers have no page flip: set the CRTC every frame */
		k->flip_ok = 0;
		return show_fb(k, fb);
	}
	drmEventContext ev = { .version = 2, .page_flip_handler = flip_done };
	struct pollfd p = { .fd = k->card_fd, .events = POLLIN };
	while (!done) {
		if (poll(&p, 1, 1000) <= 0) {
			fprintf(stderr, "gpu-frame: no page-flip event within 1 s\n");
			return -1;
		}
		drmHandleEvent(k->card_fd, &ev);
	}
	return 0;
}

/* ---------------------------------------------------------------- prime */

static const char *blit_vs =
	"attribute vec2 pos;\n"
	"varying vec2 uv;\n"
	"void main() {\n"
	"  uv = vec2(pos.x, 1.0 - pos.y);\n"	/* scan-out rows run top down */
	"  gl_Position = vec4(pos * 2.0 - 1.0, 0.0, 1.0);\n"
	"}\n";
static const char *blit_fs =
	"precision mediump float;\n"
	"uniform sampler2D tex;\n"
	"varying vec2 uv;\n"
	"void main() { gl_FragColor = texture2D(tex, uv); }\n";

static GLuint blit_program(void)
{
	GLuint p = glCreateProgram();
	const char *src[2] = { blit_vs, blit_fs };
	const GLenum type[2] = { GL_VERTEX_SHADER, GL_FRAGMENT_SHADER };
	for (int i = 0; i < 2; i++) {
		GLuint s = glCreateShader(type[i]);
		glShaderSource(s, 1, &src[i], NULL);
		glCompileShader(s);
		glAttachShader(p, s);
	}
	glBindAttribLocation(p, 0, "pos");
	glLinkProgram(p);
	GLint ok = 0;
	glGetProgramiv(p, GL_LINK_STATUS, &ok);
	return ok ? p : 0;
}

static int prime_swap(struct display *d)
{
	struct kms *k = d->priv;
	struct scanout *s = &k->buf[k->back];
	static const GLfloat quad[8] = { 0, 0, 1, 0, 0, 1, 1, 1 };
	GLint prog = 0, tex = 0, active = 0;
	GLboolean blend = glIsEnabled(GL_BLEND), scissor = glIsEnabled(GL_SCISSOR_TEST);

	/* the GPU copies the frame into the scan-out buffer, upside down */
	glGetIntegerv(GL_CURRENT_PROGRAM, &prog);
	glGetIntegerv(GL_ACTIVE_TEXTURE, &active);
	glActiveTexture(GL_TEXTURE0);
	glGetIntegerv(GL_TEXTURE_BINDING_2D, &tex);
	glBindFramebuffer(GL_FRAMEBUFFER, s->fbo);
	glViewport(0, 0, d->width, d->height);
	glDisable(GL_BLEND);
	glDisable(GL_SCISSOR_TEST);
	glUseProgram(k->blit_prog);
	/* only attribute 0: the caller's other arrays may point at memory long gone */
	GLint enabled[8] = { 0 };
	for (int i = 1; i < 8; i++) {
		glGetVertexAttribiv(i, GL_VERTEX_ATTRIB_ARRAY_ENABLED, &enabled[i]);
		glDisableVertexAttribArray(i);
	}
	glEnableVertexAttribArray(0);
	glBindTexture(GL_TEXTURE_2D, d->fbo_tex);
	glUniform1i(k->blit_tex_loc, 0);
	glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 0, quad);
	glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
	glFinish();	/* the display reads the buffer once it is scanned out */
	/* back to the caller's state */
	for (int i = 1; i < 8; i++)
		if (enabled[i])
			glEnableVertexAttribArray(i);
	glBindTexture(GL_TEXTURE_2D, tex);
	glActiveTexture(active);
	glUseProgram(prog);
	if (blend)
		glEnable(GL_BLEND);
	if (scissor)
		glEnable(GL_SCISSOR_TEST);
	glBindFramebuffer(GL_FRAMEBUFFER, d->fbo);
	if (show_fb(k, s->fb))
		return -1;
	k->back ^= 1;
	return 0;
}

static int scanout_create(struct display *d, struct kms *k, struct scanout *s)
{
	int w = d->width, h = d->height;
	const uint64_t linear = DRM_FORMAT_MOD_LINEAR;
	PFNEGLCREATEIMAGEKHRPROC create_image = (void *)eglGetProcAddress("eglCreateImageKHR");
	PFNGLEGLIMAGETARGETRENDERBUFFERSTORAGEOESPROC rb_storage =
		(void *)eglGetProcAddress("glEGLImageTargetRenderbufferStorageOES");

	/* linear: the display controller cannot read the GPU's tiled layouts */
	s->bo = gbm_bo_create_with_modifiers2(k->gbm, w, h, GBM_FORMAT_XRGB8888, &linear, 1,
					      GBM_BO_USE_RENDERING | GBM_BO_USE_SCANOUT);
	if (!s->bo)
		s->bo = gbm_bo_create_with_modifiers2(k->gbm, w, h, GBM_FORMAT_XRGB8888, &linear, 1,
						      GBM_BO_USE_RENDERING);
	if (!s->bo)
		s->bo = gbm_bo_create(k->gbm, w, h, GBM_FORMAT_XRGB8888,
				      GBM_BO_USE_RENDERING | GBM_BO_USE_LINEAR);
	if (!s->bo) {
		snprintf(d->note, sizeof(d->note), "no linear %dx%d GBM buffer on %s", w, h, d->render);
		return -1;
	}
	uint64_t mod = gbm_bo_get_modifier(s->bo);
	if (gbm_bo_get_plane_count(s->bo) != 1) {
		snprintf(d->note, sizeof(d->note), "the GPU buffer has %d planes", gbm_bo_get_plane_count(s->bo));
		return -1;
	}
	int fd = gbm_bo_get_fd(s->bo);
	if (fd < 0) {
		snprintf(d->note, sizeof(d->note), "gbm_bo_get_fd failed");
		return -1;
	}
	/* into EGL and GL: a renderbuffer on the buffer's memory */
	if (!create_image || !rb_storage) {
		snprintf(d->note, sizeof(d->note), "no eglCreateImageKHR or GL_OES_EGL_image");
		close(fd);
		return -1;
	}
	EGLint attrs[] = {
		EGL_WIDTH, w, EGL_HEIGHT, h,
		EGL_LINUX_DRM_FOURCC_EXT, GBM_FORMAT_XRGB8888,
		EGL_DMA_BUF_PLANE0_FD_EXT, fd,
		EGL_DMA_BUF_PLANE0_OFFSET_EXT, (EGLint)gbm_bo_get_offset(s->bo, 0),
		EGL_DMA_BUF_PLANE0_PITCH_EXT, (EGLint)gbm_bo_get_stride(s->bo),
		EGL_DMA_BUF_PLANE0_MODIFIER_LO_EXT, (EGLint)(mod & 0xffffffff),
		EGL_DMA_BUF_PLANE0_MODIFIER_HI_EXT, (EGLint)(mod >> 32),
		EGL_NONE,
	};
	if (mod == DRM_FORMAT_MOD_INVALID)
		attrs[12] = EGL_NONE;	/* no modifier attributes */
	s->image = create_image(d->dpy, EGL_NO_CONTEXT, EGL_LINUX_DMA_BUF_EXT, NULL, attrs);
	if (s->image == EGL_NO_IMAGE_KHR) {
		snprintf(d->note, sizeof(d->note), "EGL refused the GPU buffer as a dma-buf image: 0x%x",
			 eglGetError());
		close(fd);
		return -1;
	}
	glGenRenderbuffers(1, &s->rb);
	glBindRenderbuffer(GL_RENDERBUFFER, s->rb);
	rb_storage(GL_RENDERBUFFER, s->image);
	glGenFramebuffers(1, &s->fbo);
	glBindFramebuffer(GL_FRAMEBUFFER, s->fbo);
	glFramebufferRenderbuffer(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_RENDERBUFFER, s->rb);
	GLenum st = glCheckFramebufferStatus(GL_FRAMEBUFFER);
	glBindFramebuffer(GL_FRAMEBUFFER, 0);
	if (st != GL_FRAMEBUFFER_COMPLETE) {
		snprintf(d->note, sizeof(d->note), "the GPU buffer is not renderable (framebuffer 0x%x)", st);
		close(fd);
		return -1;
	}
	/* into the display card */
	int r = drmPrimeFDToHandle(k->card_fd, fd, &s->handle);
	close(fd);
	if (r) {
		snprintf(d->note, sizeof(d->note), "the display card refused the GPU's dma-buf (PRIME import: %s)",
			 strerror(errno));
		return -1;
	}
	uint32_t handles[4] = { s->handle }, pitches[4] = { gbm_bo_get_stride(s->bo) },
		 offsets[4] = { gbm_bo_get_offset(s->bo, 0) };
	uint64_t mods[4] = { mod };
	if (mod != DRM_FORMAT_MOD_INVALID)
		r = drmModeAddFB2WithModifiers(k->card_fd, w, h, GBM_FORMAT_XRGB8888, handles, pitches,
					       offsets, mods, &s->fb, DRM_MODE_FB_MODIFIERS);
	else
		r = drmModeAddFB2(k->card_fd, w, h, GBM_FORMAT_XRGB8888, handles, pitches, offsets, &s->fb, 0);
	if (r) {
		snprintf(d->note, sizeof(d->note), "the display card refused a framebuffer of the GPU's buffer "
			 "(modifier 0x%llx, stride %u: %s)", (unsigned long long)mod,
			 gbm_bo_get_stride(s->bo), strerror(errno));
		return -1;
	}
	return 0;
}

static void scanout_destroy(struct display *d, struct kms *k, struct scanout *s)
{
	PFNEGLDESTROYIMAGEKHRPROC destroy_image = (void *)eglGetProcAddress("eglDestroyImageKHR");
	if (s->fb)
		drmModeRmFB(k->card_fd, s->fb);
	if (s->handle)
		drmCloseBufferHandle(k->card_fd, s->handle);
	if (d->dpy != EGL_NO_DISPLAY && eglGetCurrentContext() != EGL_NO_CONTEXT) {
		if (s->fbo)
			glDeleteFramebuffers(1, &s->fbo);
		if (s->rb)
			glDeleteRenderbuffers(1, &s->rb);
	}
	if (s->image != EGL_NO_IMAGE_KHR && s->image && destroy_image)
		destroy_image(d->dpy, s->image);
	if (s->bo)
		gbm_bo_destroy(s->bo);
	memset(s, 0, sizeof(*s));
}

static int try_prime(struct display *d, struct kms *k)
{
	int w = k->mode.hdisplay, h = k->mode.vdisplay;
	const char *ext;

	k->gbm = gbm_create_device(k->render_fd);
	if (!k->gbm) {
		snprintf(d->note, sizeof(d->note), "gbm_create_device(%s) failed", d->render);
		return -1;
	}
	if (egl_init(d, EGL_PLATFORM_GBM_KHR, k->gbm, 0, 0)) {
		snprintf(d->note, sizeof(d->note), "no EGL on GBM of %s", d->render);
		return -1;
	}
	ext = eglQueryString(d->dpy, EGL_EXTENSIONS);
	if (!ext || !strstr(ext, "EGL_EXT_image_dma_buf_import")) {
		snprintf(d->note, sizeof(d->note), "EGL has no EGL_EXT_image_dma_buf_import");
		return -1;
	}
	if (egl_fbo(d, w, h))	/* the frame, drawn the right way up */
		return -1;
	k->blit_prog = blit_program();
	if (!k->blit_prog) {
		snprintf(d->note, sizeof(d->note), "the scan-out copy shader did not build");
		return -1;
	}
	k->blit_tex_loc = glGetUniformLocation(k->blit_prog, "tex");
	for (int i = 0; i < 2; i++)
		if (scanout_create(d, k, &k->buf[i]))
			return -1;
	/* one black frame through the whole path before anything is drawn */
	glBindFramebuffer(GL_FRAMEBUFFER, d->fbo);
	glClearColor(0, 0, 0, 1);
	glClear(GL_COLOR_BUFFER_BIT);
	if (prime_swap(d)) {
		snprintf(d->note, sizeof(d->note), "the display refused the GPU's framebuffer (SetCrtc)");
		return -1;
	}
	glUseProgram(0);
	return 0;
}

static void undo_prime(struct display *d, struct kms *k)
{
	for (int i = 0; i < 2; i++)
		scanout_destroy(d, k, &k->buf[i]);
	egl_fini(d);
	d->fbo = d->fbo_tex = 0;
	k->blit_prog = 0;
	if (k->gbm)
		gbm_device_destroy(k->gbm);
	k->gbm = NULL;
}

/* ---------------------------------------------------------------- copy */

/* XRGB8888 in memory is B, G, R, X; the read-back is R, G, B, A, bottom row first. */
static int copy_swap(struct display *d)
{
	struct kms *k = d->priv;
	int w = d->width, h = d->height;
	glPixelStorei(GL_PACK_ALIGNMENT, 1);
	glReadPixels(0, 0, w, h, GL_RGBA, GL_UNSIGNED_BYTE, k->pixels);
	for (int y = 0; y < h; y++) {
		const uint8_t *s = k->pixels + (size_t)(h - 1 - y) * w * 4;
		uint8_t *t = k->dumb_map + (size_t)y * k->dumb_pitch;
		for (int x = 0; x < w; x++, s += 4, t += 4)
			t[0] = s[2], t[1] = s[1], t[2] = s[0], t[3] = 0xff;
	}
	if (!k->crtc_set)
		return show_fb(k, k->dumb_fb);
	return 0;
}

static int setup_copy(struct display *d, struct kms *k)
{
	int w = k->mode.hdisplay, h = k->mode.vdisplay;
	struct drm_mode_create_dumb cd = { .width = w, .height = h, .bpp = 32 };
	if (drmIoctl(k->card_fd, DRM_IOCTL_MODE_CREATE_DUMB, &cd)) {
		fprintf(stderr, "gpu-frame: no dumb buffer on %s: %s\n", d->card, strerror(errno));
		return -1;
	}
	k->dumb_handle = cd.handle, k->dumb_pitch = cd.pitch, k->dumb_size = cd.size;
	if (drmModeAddFB(k->card_fd, w, h, 24, 32, cd.pitch, cd.handle, &k->dumb_fb)) {
		fprintf(stderr, "gpu-frame: AddFB of the dumb buffer failed: %s\n", strerror(errno));
		return -1;
	}
	struct drm_mode_map_dumb md = { .handle = cd.handle };
	if (drmIoctl(k->card_fd, DRM_IOCTL_MODE_MAP_DUMB, &md))
		return -1;
	k->dumb_map = mmap(NULL, cd.size, PROT_READ | PROT_WRITE, MAP_SHARED, k->card_fd, md.offset);
	if (k->dumb_map == MAP_FAILED) {
		k->dumb_map = NULL;
		return -1;
	}
	memset(k->dumb_map, 0, cd.size);
	k->pixels = malloc((size_t)w * h * 4);
	/* the GPU through GBM on its render node, else surfaceless EGL */
	k->gbm = gbm_create_device(k->render_fd);
	if (!k->gbm || egl_init(d, EGL_PLATFORM_GBM_KHR, k->gbm, 0, 0)) {
		if (k->gbm)
			gbm_device_destroy(k->gbm);
		k->gbm = NULL;
		if (egl_init(d, EGL_PLATFORM_SURFACELESS_MESA, EGL_DEFAULT_DISPLAY, 0, 0))
			return -1;
	}
	return egl_fbo(d, w, h);
}

/* ---------------------------------------------------------------- open, close */

static void kms_poll(struct display *d)
{
	(void)d;
}

static void kms_fini(struct display *d)
{
	struct kms *k = d->priv;
	if (!k)
		return;
	if (k->saved && k->crtc_set) {
		/* give the screen back to the console, or switch it off as it was */
		if (k->saved->buffer_id)
			drmModeSetCrtc(k->card_fd, k->saved->crtc_id, k->saved->buffer_id, k->saved->x,
				       k->saved->y, &k->conn_id, 1, &k->saved->mode);
		else
			drmModeSetCrtc(k->card_fd, k->saved->crtc_id, 0, 0, 0, NULL, 0, NULL);
	}
	if (k->saved)
		drmModeFreeCrtc(k->saved);
	undo_prime(d, k);
	if (k->dumb_map)
		munmap(k->dumb_map, k->dumb_size);
	if (k->dumb_fb)
		drmModeRmFB(k->card_fd, k->dumb_fb);
	if (k->dumb_handle) {
		struct drm_mode_destroy_dumb dd = { .handle = k->dumb_handle };
		drmIoctl(k->card_fd, DRM_IOCTL_MODE_DESTROY_DUMB, &dd);
	}
	free(k->pixels);
	if (k->render_fd >= 0)
		close(k->render_fd);
	if (k->card_fd >= 0)
		close(k->card_fd);
	free(k);
	d->priv = NULL;
}

/* A connected connector, its mode (preferred first) and a CRTC for it. */
static int pick_output(struct kms *k)
{
	drmModeRes *res = drmModeGetResources(k->card_fd);
	if (!res)
		return -1;
	int ok = -1;
	for (int i = 0; i < res->count_connectors && ok; i++) {
		drmModeConnector *c = drmModeGetConnector(k->card_fd, res->connectors[i]);
		if (!c)
			continue;
		if (c->connection == DRM_MODE_CONNECTED && c->count_modes > 0) {
			k->mode = c->modes[0];
			for (int m = 0; m < c->count_modes; m++)
				if (c->modes[m].type & DRM_MODE_TYPE_PREFERRED) {
					k->mode = c->modes[m];
					break;
				}
			k->conn_id = c->connector_id;
			uint32_t crtc = 0;
			drmModeEncoder *e = c->encoder_id ? drmModeGetEncoder(k->card_fd, c->encoder_id) : NULL;
			if (e && e->crtc_id)
				crtc = e->crtc_id;
			for (int j = 0; !crtc && j < c->count_encoders; j++) {
				drmModeEncoder *e2 = drmModeGetEncoder(k->card_fd, c->encoders[j]);
				for (int r = 0; e2 && !crtc && r < res->count_crtcs; r++)
					if (e2->possible_crtcs & (1u << r))
						crtc = res->crtcs[r];
				drmModeFreeEncoder(e2);
			}
			drmModeFreeEncoder(e);
			if (crtc) {
				k->crtc_id = crtc;
				ok = 0;
			}
		}
		drmModeFreeConnector(c);
	}
	drmModeFreeResources(res);
	return ok;
}

static int open_card(struct kms *k, const char *want, char *path, size_t len)
{
	for (int i = 0; i < 16; i++) {
		if (want)
			snprintf(path, len, "%s", want);
		else
			snprintf(path, len, "/dev/dri/card%d", i);
		k->card_fd = open(path, O_RDWR | O_CLOEXEC);
		if (k->card_fd >= 0) {
			if (pick_output(k) == 0)
				return 0;
			close(k->card_fd);
			k->card_fd = -1;
		}
		if (want)
			break;
	}
	fprintf(stderr, "gpu-frame: %s\n", want ? "that card has no connected output"
						: "no /dev/dri/card* has a connected output");
	return -1;
}

static int open_render(struct kms *k, const char *want, char *path, size_t len)
{
	for (int i = 128; i < 192; i++) {
		if (want)
			snprintf(path, len, "%s", want);
		else
			snprintf(path, len, "/dev/dri/renderD%d", i);
		k->render_fd = open(path, O_RDWR | O_CLOEXEC);
		if (k->render_fd >= 0 || want)
			break;
	}
	if (k->render_fd < 0) {
		fprintf(stderr, "gpu-frame: %s: %s\n", want ? want : "no /dev/dri/renderD*", strerror(errno));
		return -1;
	}
	return 0;
}

int display_open_kms(struct display *d, const char *card, const char *render)
{
	struct kms *k = calloc(1, sizeof(*k));
	k->card_fd = k->render_fd = -1;
	k->flip_ok = 1;
	d->priv = k;
	d->backend = "kms";
	d->fini = kms_fini;
	d->poll = kms_poll;
	if (open_card(k, card, d->card, sizeof(d->card)) ||
	    open_render(k, render, d->render, sizeof(d->render)))
		goto fail;
	if (!drmIsMaster(k->card_fd) && drmSetMaster(k->card_fd)) {
		fprintf(stderr, "gpu-frame: %s has another DRM master (a compositor is running): "
			"use --backend wayland\n", d->card);
		goto fail;
	}
	k->saved = drmModeGetCrtc(k->card_fd, k->crtc_id);
	d->width = k->mode.hdisplay, d->height = k->mode.vdisplay;
	if (try_prime(d, k) == 0) {
		d->present = "prime";
		d->swap = prime_swap;
		return 0;
	}
	fprintf(stderr, "gpu-frame: GPU buffers cannot be scanned out (%s); copying instead\n", d->note);
	undo_prime(d, k);
	if (setup_copy(d, k))
		goto fail;
	d->present = "copy";
	d->swap = copy_swap;
	return 0;
fail:
	kms_fini(d);
	return -1;
}
