PREFIX ?= /usr/local
BINDIR ?= $(PREFIX)/bin
# make's built-in CC is "cc", which plenty of toolchains don't install.
ifeq ($(origin CC),default)
CC = gcc
endif
CFLAGS ?= -O2 -Wall -Wextra
PYTHON ?= python3

all: mouse-debounce

mouse-debounce: mouse-debounce.c
	$(CC) $(CFLAGS) -o $@ $< $(LDFLAGS)

check: mouse-debounce
	$(PYTHON) tests/replay-traces.py ./mouse-debounce

install: mouse-debounce
	install -d $(DESTDIR)$(BINDIR)
	install -m 755 mouse-debounce $(DESTDIR)$(BINDIR)/mouse-debounce

clean:
	rm -f mouse-debounce

.PHONY: all check install clean
