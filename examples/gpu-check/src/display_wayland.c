// SPDX-License-Identifier: MIT
/*
 * Wayland backend: a fullscreen xdg-shell window, for an installed system
 * whose compositor (labwc) is the DRM master. The compositor decides which
 * GPU its own buffers come from; gpu-frame's EGL picks the driver from the
 * environment (MESA_LOADER_DRIVER_OVERRIDE=zink for powervr, set by gpu-check).
 */
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <wayland-client.h>
#include <wayland-egl.h>

#include "display.h"
#include "xdg-shell-client-protocol.h"

struct wl {
	struct wl_display *display;
	struct wl_registry *registry;
	struct wl_compositor *compositor;
	struct xdg_wm_base *wm;
	struct wl_surface *surface;
	struct xdg_surface *xdg_surface;
	struct xdg_toplevel *toplevel;
	struct wl_egl_window *window;
	int configured, width, height, pending_w, pending_h;
};

static void wm_ping(void *data, struct xdg_wm_base *wm, uint32_t serial)
{
	(void)data;
	xdg_wm_base_pong(wm, serial);
}
static const struct xdg_wm_base_listener wm_listener = { .ping = wm_ping };

static void registry_global(void *data, struct wl_registry *r, uint32_t name, const char *iface,
			    uint32_t version)
{
	struct wl *w = data;
	if (!strcmp(iface, wl_compositor_interface.name))
		w->compositor = wl_registry_bind(r, name, &wl_compositor_interface, 1);
	else if (!strcmp(iface, xdg_wm_base_interface.name)) {
		w->wm = wl_registry_bind(r, name, &xdg_wm_base_interface, 1);
		xdg_wm_base_add_listener(w->wm, &wm_listener, w);
	}
	(void)version;
}
static void registry_remove(void *data, struct wl_registry *r, uint32_t name)
{
	(void)data, (void)r, (void)name;
}
static const struct wl_registry_listener registry_listener = { registry_global, registry_remove };

static void xs_configure(void *data, struct xdg_surface *s, uint32_t serial)
{
	struct wl *w = data;
	xdg_surface_ack_configure(s, serial);
	if (w->pending_w > 0 && w->pending_h > 0) {
		w->width = w->pending_w, w->height = w->pending_h;
		if (w->window)
			wl_egl_window_resize(w->window, w->width, w->height, 0, 0);
	}
	w->configured = 1;
}
static const struct xdg_surface_listener xs_listener = { .configure = xs_configure };

static void tl_configure(void *data, struct xdg_toplevel *t, int32_t width, int32_t height,
			 struct wl_array *states)
{
	struct wl *w = data;
	(void)t, (void)states;
	w->pending_w = width, w->pending_h = height;
}
static void tl_close(void *data, struct xdg_toplevel *t)
{
	(void)data, (void)t;
	display_quit = 1;
}
static const struct xdg_toplevel_listener tl_listener = { .configure = tl_configure, .close = tl_close };

static int wl_swap(struct display *d)
{
	struct wl *w = d->priv;
	if (!eglSwapBuffers(d->dpy, d->surf)) {
		fprintf(stderr, "gpu-frame: eglSwapBuffers failed: 0x%x\n", eglGetError());
		return -1;
	}
	if (wl_display_dispatch_pending(w->display) < 0)
		return -1;
	d->width = w->width, d->height = w->height;
	return 0;
}

static void wl_poll(struct display *d)
{
	struct wl *w = d->priv;
	struct pollfd p = { .fd = wl_display_get_fd(w->display), .events = POLLIN };
	wl_display_flush(w->display);
	if (poll(&p, 1, 0) > 0)
		wl_display_dispatch(w->display);
	else
		wl_display_dispatch_pending(w->display);
}

static void wl_fini(struct display *d)
{
	struct wl *w = d->priv;
	if (!w)
		return;
	egl_fini(d);
	if (w->window)
		wl_egl_window_destroy(w->window);
	if (w->toplevel)
		xdg_toplevel_destroy(w->toplevel);
	if (w->xdg_surface)
		xdg_surface_destroy(w->xdg_surface);
	if (w->surface)
		wl_surface_destroy(w->surface);
	if (w->wm)
		xdg_wm_base_destroy(w->wm);
	if (w->compositor)
		wl_compositor_destroy(w->compositor);
	if (w->registry)
		wl_registry_destroy(w->registry);
	if (w->display)
		wl_display_disconnect(w->display);
	free(w);
	d->priv = NULL;
}

int display_open_wayland(struct display *d)
{
	struct wl *w = calloc(1, sizeof(*w));
	d->priv = w;
	d->backend = "wayland";
	d->present = "wayland";
	d->fini = wl_fini;
	d->swap = wl_swap;
	d->poll = wl_poll;
	w->display = wl_display_connect(NULL);
	if (!w->display) {
		fprintf(stderr, "gpu-frame: no Wayland compositor (WAYLAND_DISPLAY=%s)\n",
			getenv("WAYLAND_DISPLAY") ? getenv("WAYLAND_DISPLAY") : "");
		goto fail;
	}
	snprintf(d->card, sizeof(d->card), "%s", getenv("WAYLAND_DISPLAY") ? getenv("WAYLAND_DISPLAY") : "wayland-0");
	w->registry = wl_display_get_registry(w->display);
	wl_registry_add_listener(w->registry, &registry_listener, w);
	wl_display_roundtrip(w->display);
	if (!w->compositor || !w->wm) {
		fprintf(stderr, "gpu-frame: the compositor offers no %s\n",
			w->compositor ? "xdg_wm_base" : "wl_compositor");
		goto fail;
	}
	w->surface = wl_compositor_create_surface(w->compositor);
	w->xdg_surface = xdg_wm_base_get_xdg_surface(w->wm, w->surface);
	xdg_surface_add_listener(w->xdg_surface, &xs_listener, w);
	w->toplevel = xdg_surface_get_toplevel(w->xdg_surface);
	xdg_toplevel_add_listener(w->toplevel, &tl_listener, w);
	xdg_toplevel_set_title(w->toplevel, "gpu-frame");
	xdg_toplevel_set_app_id(w->toplevel, "gpu-frame");
	xdg_toplevel_set_fullscreen(w->toplevel, NULL);
	wl_surface_commit(w->surface);
	for (int i = 0; !w->configured && i < 100; i++)
		if (wl_display_dispatch(w->display) < 0)
			break;
	if (!w->configured) {
		fprintf(stderr, "gpu-frame: the compositor never configured the window\n");
		goto fail;
	}
	if (w->width <= 0 || w->height <= 0)
		w->width = 1024, w->height = 768;	/* the compositor left the size to us */

	if (egl_init(d, EGL_PLATFORM_WAYLAND_KHR, w->display, EGL_WINDOW_BIT, 0))
		goto fail;
	w->window = wl_egl_window_create(w->surface, w->width, w->height);
	d->surf = eglCreatePlatformWindowSurface(d->dpy, d->cfg, w->window, NULL);
	if (d->surf == EGL_NO_SURFACE || !eglMakeCurrent(d->dpy, d->surf, d->surf, d->ctx)) {
		fprintf(stderr, "gpu-frame: no EGL window surface: 0x%x\n", eglGetError());
		goto fail;
	}
	/*
	 * Swap interval 1 (FIFO). With 0, Zink asks the Vulkan driver for mailbox or
	 * immediate presentation, and on the A7 (powervr, Mesa 27.0) the Wayland WSI then
	 * blocks in poll for good after a few frames (measured: soak hangs; FIFO runs at
	 * 14 fps). A hidden window still cannot block forever: gpu-check runs gpu-frame
	 * under timeout -k.
	 */
	eglSwapInterval(d->dpy, 1);
	d->width = w->width, d->height = w->height;
	return 0;
fail:
	wl_fini(d);
	return -1;
}
