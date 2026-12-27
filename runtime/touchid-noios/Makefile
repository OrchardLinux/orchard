CC ?= gcc
CFLAGS ?= -O2 -Wall -Wextra -Werror
ALL_CFLAGS = -std=gnu11 $(CFLAGS)
LDFLAGS ?=
PREFIX ?= /usr
LIBDIR ?= $(PREFIX)/lib/orchard-touchid
UNITDIR ?= $(PREFIX)/lib/systemd/system
UDEVDIR ?= $(PREFIX)/lib/udev/rules.d

BINS := noios-guard art-keeper orchard-touchid-boot orchard-touchid-save orchard-xart-save

all: $(BINS)

noios-guard: noios-guard.c
	$(CC) $(ALL_CFLAGS) $(LDFLAGS) -o $@ $<

art-keeper: art-keeper.c touchid-common.h
	$(CC) $(ALL_CFLAGS) $(LDFLAGS) -o $@ art-keeper.c

orchard-touchid-boot: orchard-touchid-boot.c sksmsg.c touchid-common.c sksmsg.h touchid-common.h
	$(CC) $(ALL_CFLAGS) $(LDFLAGS) -o $@ orchard-touchid-boot.c sksmsg.c touchid-common.c

orchard-touchid-save: orchard-touchid-save.c touchid-common.c touchid-common.h
	$(CC) $(ALL_CFLAGS) $(LDFLAGS) -o $@ orchard-touchid-save.c touchid-common.c

orchard-xart-save: orchard-xart-save.c touchid-common.c touchid-common.h
	$(CC) $(ALL_CFLAGS) $(LDFLAGS) -o $@ orchard-xart-save.c touchid-common.c

install: all
	install -d -m 0755 $(DESTDIR)$(LIBDIR) $(DESTDIR)$(UNITDIR) $(DESTDIR)$(UDEVDIR)
	install -m 0755 $(BINS) $(DESTDIR)$(LIBDIR)/
	install -m 0644 orchard-art-keeper.service orchard-touchid-boot.service orchard-touchid-save@.service orchard-xart-save@.service $(DESTDIR)$(UNITDIR)/
	install -m 0644 90-orchard-touchid-save.rules $(DESTDIR)$(UDEVDIR)/

uninstall:
	rm -f $(DESTDIR)$(LIBDIR)/noios-guard \
	      $(DESTDIR)$(LIBDIR)/art-keeper \
	      $(DESTDIR)$(LIBDIR)/orchard-touchid-boot \
	      $(DESTDIR)$(LIBDIR)/orchard-touchid-save \
	      $(DESTDIR)$(LIBDIR)/orchard-xart-save \
	      $(DESTDIR)$(UNITDIR)/orchard-art-keeper.service \
	      $(DESTDIR)$(UNITDIR)/orchard-touchid-boot.service \
	      $(DESTDIR)$(UNITDIR)/orchard-touchid-save@.service \
	      $(DESTDIR)$(UNITDIR)/orchard-xart-save@.service \
	      $(DESTDIR)$(UDEVDIR)/90-orchard-touchid-save.rules

clean:
	rm -f $(BINS)

.PHONY: all install uninstall clean
