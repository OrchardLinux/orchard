# gpu-frame: native build on aarch64 Linux, dynamic against the system's
# libEGL, libGLESv2, libgbm, libdrm and libwayland-client (glvnd + Mesa).
#
#   make            build/gpu-frame
#   make check      the CPU self-test (no GPU needed)
#   make bundle     rootfs/opt/gpu-check: gpu-frame with Mesa
#                   and every library it needs, for a RAM payload (see bundle.sh;
#                   MESA_ROOT=DIR takes Mesa from extracted packages, A7VK=DIR adds
#                   the A7 compute ladder)
#   make dist       build/gpu-check-dist.tar.gz: gpu-frame, gpu-check, install.sh
#                   and README for an installed system
#   make clean
CC ?= cc
PKG_CONFIG ?= pkg-config
PKGS = egl glesv2 gbm libdrm wayland-client wayland-egl
CFLAGS ?= -O2 -g
CFLAGS += -std=c11 -Wall -Wextra -Wno-unused-parameter -D_GNU_SOURCE
CPPFLAGS += $(shell $(PKG_CONFIG) --cflags $(PKGS)) -Ibuild
LDLIBS += $(shell $(PKG_CONFIG) --libs $(PKGS)) -lm
WAYLAND_PROTOCOLS = $(shell $(PKG_CONFIG) --variable=pkgdatadir wayland-protocols)
XDG_SHELL = $(WAYLAND_PROTOCOLS)/stable/xdg-shell/xdg-shell.xml

OBJ = build/gpu-frame.o build/reference.o build/display_egl.o build/display_kms.o \
      build/display_wayland.o build/xdg-shell-protocol.o

all: build/gpu-frame

build:
	mkdir -p build

build/xdg-shell-client-protocol.h: | build
	wayland-scanner client-header $(XDG_SHELL) $@
build/xdg-shell-protocol.c: | build
	wayland-scanner private-code $(XDG_SHELL) $@

build/display_wayland.o: build/xdg-shell-client-protocol.h
build/%.o: src/%.c src/*.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@
build/xdg-shell-protocol.o: build/xdg-shell-protocol.c
	$(CC) $(CPPFLAGS) $(CFLAGS) -c $< -o $@

build/gpu-frame: $(OBJ)
	$(CC) $(LDFLAGS) $(OBJ) $(LDLIBS) -o $@

check: build/gpu-frame
	build/gpu-frame selftest
	sh -n rootfs/usr/bin/gpu-check init install.sh bundle.sh

bundle: build/gpu-frame
	./bundle.sh build/gpu-frame rootfs/opt/gpu-check $(MESA_ROOT)

dist: build/gpu-frame
	rm -rf build/gpu-check-dist
	mkdir -p build/gpu-check-dist
	cp build/gpu-frame rootfs/usr/bin/gpu-check install.sh README.md build/gpu-check-dist/
	tar -C build -czf build/gpu-check-dist.tar.gz gpu-check-dist
	@echo build/gpu-check-dist.tar.gz

clean:
	rm -rf build

.PHONY: all check bundle dist clean
