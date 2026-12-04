/* SPDX-License-Identifier: MIT */
/* Where gpu-frame draws: KMS (scan-out), a Wayland window, or nowhere (headless). */
#ifndef GPU_FRAME_DISPLAY_H
#define GPU_FRAME_DISPLAY_H

#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES2/gl2.h>
#include <signal.h>

struct display {
	const char *backend;	/* "kms", "wayland", "headless" */
	/*
	 * How a frame reaches the screen:
	 *   prime    the GPU's buffer itself is scanned out (dma-buf from the
	 *            render node imported into the display controller)
	 *   copy     the GPU renders off screen, the CPU copies the read-back
	 *            pixels to a dumb buffer that is scanned out
	 *   wayland  a buffer handed to the compositor
	 *   none     headless: nothing is shown
	 */
	const char *present;
	char note[256];		/* why a fallback was taken */
	char card[64], render[64];
	EGLDisplay dpy;
	EGLConfig cfg;
	EGLContext ctx;
	EGLSurface surf;	/* EGL_NO_SURFACE when drawing into fbo */
	GLuint fbo, fbo_tex;	/* the off-screen frame for copy and none */
	int width, height;
	int (*swap)(struct display *d);	/* show the frame drawn; 0 on success */
	void (*poll)(struct display *d);	/* handle window-system events */
	void (*fini)(struct display *d);
	void *priv;
};

extern volatile sig_atomic_t display_quit;

/* Each returns 0, or -1 with a message on stderr; then nothing is left open. */
int display_open_kms(struct display *d, const char *card, const char *render);
int display_open_wayland(struct display *d);
int display_open_headless(struct display *d, int width, int height);

/* Shared EGL steps. visual: a GBM format the config must match, or 0. */
int egl_init(struct display *d, EGLenum platform, void *native, EGLint surface_type, EGLint visual);
int egl_fbo(struct display *d, int width, int height);
void egl_fini(struct display *d);

#endif
