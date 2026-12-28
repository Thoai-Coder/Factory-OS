#!/bin/sh
# Invoked only inside the bounded, offline build unit by build_private_bwrap.py.
set -eu
export PATH=/run/afos/deps/usr/bin:/usr/bin:/bin
export PYTHONPATH=/run/afos/deps/usr/lib/python3/dist-packages
export LD_LIBRARY_PATH=/run/afos/deps/usr/lib/x86_64-linux-gnu
export PKG_CONFIG=/run/afos/deps/usr/bin/pkgconf
export PKG_CONFIG_LIBDIR=/run/afos/deps/usr/lib/x86_64-linux-gnu/pkgconfig
export PKG_CONFIG_SYSROOT_DIR=/run/afos/deps
export CFLAGS="-I/run/afos/deps/usr/include"
export LDFLAGS="-L/run/afos/deps/usr/lib/x86_64-linux-gnu"
meson setup /run/afos/output/build /run/afos/source -Dselinux=disabled -Dman=disabled -Dbash_completion=disabled -Dzsh_completion=disabled
meson compile -C /run/afos/output/build
