CC ?= gcc
CFLAGS ?= -O2 -Wall -Wextra -Werror -std=gnu11
LDFLAGS ?=
PREFIX ?= /usr
LIBDIR ?= $(PREFIX)/lib/orchard-touchid
UNITDIR ?= $(PREFIX)/lib/systemd/system
UDEVDIR ?= $(PREFIX)/lib/udev/rules.d

all: noios-guard art-keeper

noios-guard: noios-guard.c
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ $<

art-keeper: art-keeper.c
	$(CC) $(CFLAGS) $(LDFLAGS) -o $@ $<

install: all
	install -d -m 0755 $(DESTDIR)$(LIBDIR) $(DESTDIR)$(UNITDIR) $(DESTDIR)$(UDEVDIR)
	install -m 0755 noios-guard art-keeper orchard-touchid-boot orchard-touchid-save $(DESTDIR)$(LIBDIR)/
	install -m 0644 sksmsg.py $(DESTDIR)$(LIBDIR)/
	install -m 0644 orchard-art-keeper.service orchard-touchid-boot.service orchard-touchid-save.service $(DESTDIR)$(UNITDIR)/
	install -m 0644 90-orchard-touchid-save.rules $(DESTDIR)$(UDEVDIR)/

uninstall:
	rm -f $(DESTDIR)$(LIBDIR)/noios-guard \
	      $(DESTDIR)$(LIBDIR)/art-keeper \
	      $(DESTDIR)$(LIBDIR)/orchard-touchid-boot \
	      $(DESTDIR)$(LIBDIR)/orchard-touchid-save \
	      $(DESTDIR)$(LIBDIR)/sksmsg.py \
	      $(DESTDIR)$(UNITDIR)/orchard-art-keeper.service \
	      $(DESTDIR)$(UNITDIR)/orchard-touchid-boot.service \
	      $(DESTDIR)$(UNITDIR)/orchard-touchid-save.service \
	      $(DESTDIR)$(UDEVDIR)/90-orchard-touchid-save.rules

clean:
	rm -f noios-guard art-keeper

.PHONY: all install uninstall clean
