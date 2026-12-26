CC ?= gcc
CFLAGS ?= -O2 -Wall -Wextra -Werror
ALL_CFLAGS = -std=gnu11 $(CFLAGS)
LDFLAGS ?=
PREFIX ?= /usr
LIBDIR ?= $(PREFIX)/lib/orchard-touchid
UNITDIR ?= $(PREFIX)/lib/systemd/system
UDEVDIR ?= $(PREFIX)/lib/udev/rules.d

BINS := noios-guard art-keeper orchard-touchid-boot orchard-touchid-save
UNITS := orchard-art-keeper.service \
         orchard-touchid-boot.service \
         orchard-touchid-dualboot.service \
         orchard-touchid-save@.service \
         var-lib-fprint.mount
RULES := 90-orchard-touchid-save.rules \
         90-orchard-touchid-dualboot-fault.rules

all: $(BINS)

noios-guard: noios-guard.c
	$(CC) $(ALL_CFLAGS) $(LDFLAGS) -o $@ $<

art-keeper: art-keeper.c touchid-common.h
	$(CC) $(ALL_CFLAGS) $(LDFLAGS) -o $@ art-keeper.c

orchard-touchid-boot: orchard-touchid-boot.c sksmsg.c touchid-common.c sksmsg.h touchid-common.h
	$(CC) $(ALL_CFLAGS) $(LDFLAGS) -o $@ orchard-touchid-boot.c sksmsg.c touchid-common.c

orchard-touchid-save: orchard-touchid-save.c touchid-common.c touchid-common.h
	$(CC) $(ALL_CFLAGS) $(LDFLAGS) -o $@ orchard-touchid-save.c touchid-common.c

FPRINTD_DROPIN_DIR ?= $(UNITDIR)/fprintd.service.d

install: all
	install -d -m 0755 $(DESTDIR)$(LIBDIR) $(DESTDIR)$(UNITDIR) $(DESTDIR)$(FPRINTD_DROPIN_DIR) $(DESTDIR)$(UDEVDIR)
	install -m 0755 $(BINS) $(DESTDIR)$(LIBDIR)/
	install -m 0644 $(UNITS) $(DESTDIR)$(UNITDIR)/
	install -m 0644 90-orchard-touchid-dualboot-fprintd.conf $(DESTDIR)$(FPRINTD_DROPIN_DIR)/90-orchard-touchid-dualboot.conf
	install -m 0644 $(RULES) $(DESTDIR)$(UDEVDIR)/

uninstall:
	rm -f $(addprefix $(DESTDIR)$(LIBDIR)/,$(BINS)) \
	      $(addprefix $(DESTDIR)$(UNITDIR)/,$(UNITS)) \
	      $(DESTDIR)$(FPRINTD_DROPIN_DIR)/90-orchard-touchid-dualboot.conf \
	      $(addprefix $(DESTDIR)$(UDEVDIR)/,$(RULES))

clean:
	rm -f $(BINS)

.PHONY: all install uninstall clean
