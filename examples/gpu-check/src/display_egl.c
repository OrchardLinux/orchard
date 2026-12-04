// SPDX-License-Identifier: MIT
/* EGL setup shared by the backends, and the headless backend. */
#include <stdio.h>
#include <string.h>

#include "display.h"

volatile sig_atomic_t display_quit;

static const char *egl_err(void)
{
	static char buf[16];
	snprintf(buf, sizeof(buf), "0x%04x", eglGetError());
	return buf;
}

int egl_init(struct display *d, EGLenum platform, void *native, EGLint surface_type, EGLint visual)
{
	EGLint major, minor, n = 0;
	d->dpy = eglGetPlatformDisplay(platform, native, NULL);
	if (d->dpy == EGL_NO_DISPLAY) {
		fprintf(stderr, "gpu-frame: eglGetPlatformDisplay(0x%x) failed: %s\n", platform, egl_err());
		return -1;
	}
	if (!eglInitialize(d->dpy, &major, &minor)) {
		fprintf(stderr, "gpu-frame: eglInitialize failed: %s\n", egl_err());
		d->dpy = EGL_NO_DISPLAY;
		return -1;
	}
	if (!eglBindAPI(EGL_OPENGL_ES_API))
		goto fail;

	const EGLint attrs[] = {
		EGL_SURFACE_TYPE, surface_type,
		EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT,
		EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8,
		EGL_NONE,
	};
	EGLConfig cfgs[128];
	if (!eglChooseConfig(d->dpy, attrs, cfgs, 128, &n) || n == 0) {
		fprintf(stderr, "gpu-frame: no EGL config with 8-bit RGB and GLES2: %s\n", egl_err());
		goto fail;
	}
	d->cfg = cfgs[0];
	if (visual) {
		int found = 0;
		for (int i = 0; i < n && !found; i++) {
			EGLint id = 0;
			if (eglGetConfigAttrib(d->dpy, cfgs[i], EGL_NATIVE_VISUAL_ID, &id) && id == visual)
				d->cfg = cfgs[i], found = 1;
		}
		if (!found) {
			fprintf(stderr, "gpu-frame: no EGL config for visual 0x%x\n", visual);
			goto fail;
		}
	} else {
		/* exactly 8-bit RGB: never a 10-bit config the reference does not expect */
		for (int i = 0; i < n; i++) {
			EGLint r = 0;
			eglGetConfigAttrib(d->dpy, cfgs[i], EGL_RED_SIZE, &r);
			if (r == 8) {
				d->cfg = cfgs[i];
				break;
			}
		}
	}
	const EGLint ctx_attrs[] = { EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE };
	d->ctx = eglCreateContext(d->dpy, d->cfg, EGL_NO_CONTEXT, ctx_attrs);
	if (d->ctx == EGL_NO_CONTEXT) {
		fprintf(stderr, "gpu-frame: eglCreateContext (GLES2) failed: %s\n", egl_err());
		goto fail;
	}
	d->surf = EGL_NO_SURFACE;
	return 0;
fail:
	eglTerminate(d->dpy);
	d->dpy = EGL_NO_DISPLAY;
	return -1;
}

/* Bind the context without a surface and draw into an RGBA8 texture. */
int egl_fbo(struct display *d, int width, int height)
{
	if (!eglMakeCurrent(d->dpy, EGL_NO_SURFACE, EGL_NO_SURFACE, d->ctx)) {
		fprintf(stderr, "gpu-frame: eglMakeCurrent without a surface failed: %s "
			"(EGL_KHR_surfaceless_context?)\n", egl_err());
		return -1;
	}
	glGenTextures(1, &d->fbo_tex);
	glBindTexture(GL_TEXTURE_2D, d->fbo_tex);
	glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, width, height, 0, GL_RGBA, GL_UNSIGNED_BYTE, NULL);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
	glGenFramebuffers(1, &d->fbo);
	glBindFramebuffer(GL_FRAMEBUFFER, d->fbo);
	glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, d->fbo_tex, 0);
	GLenum st = glCheckFramebufferStatus(GL_FRAMEBUFFER);
	if (st != GL_FRAMEBUFFER_COMPLETE) {
		fprintf(stderr, "gpu-frame: %dx%d RGBA8 framebuffer incomplete: 0x%x\n", width, height, st);
		return -1;
	}
	d->width = width, d->height = height;
	return 0;
}

void egl_fini(struct display *d)
{
	if (d->dpy == EGL_NO_DISPLAY)
		return;
	eglMakeCurrent(d->dpy, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
	if (d->surf != EGL_NO_SURFACE)
		eglDestroySurface(d->dpy, d->surf);
	if (d->ctx != EGL_NO_CONTEXT)
		eglDestroyContext(d->dpy, d->ctx);
	eglTerminate(d->dpy);
	d->dpy = EGL_NO_DISPLAY;
	d->surf = EGL_NO_SURFACE;
	d->ctx = EGL_NO_CONTEXT;
}

static int headless_swap(struct display *d)
{
	(void)d;
	glFinish();
	return 0;
}

static void headless_poll(struct display *d)
{
	(void)d;
}

static void headless_fini(struct display *d)
{
	egl_fini(d);
}

int display_open_headless(struct display *d, int width, int height)
{
	d->backend = "headless";
	d->present = "none";
	if (egl_init(d, EGL_PLATFORM_SURFACELESS_MESA, EGL_DEFAULT_DISPLAY, EGL_PBUFFER_BIT, 0) &&
	    egl_init(d, EGL_PLATFORM_SURFACELESS_MESA, EGL_DEFAULT_DISPLAY, 0, 0))
		return -1;
	if (egl_fbo(d, width, height)) {
		egl_fini(d);
		return -1;
	}
	d->swap = headless_swap;
	d->poll = headless_poll;
	d->fini = headless_fini;
	return 0;
}
