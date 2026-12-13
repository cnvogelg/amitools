#!/bin/sh
#
# uninstall.sh - remove the Amiga binfmt_misc registration installed by
# install.sh.
#
# See docs/vamos/user/binfmt.rst for the background.
#
set -eu

PROG=$(basename "$0")

NAME=Amiga
WRAPPER=
CONF_DIR=/etc/binfmt.d
BINFMT_DIR=/proc/sys/fs/binfmt_misc

usage() {
	cat <<EOF
Usage: sudo $PROG [options]

Remove the Amiga binfmt_misc entry, its persistent config and the wrapper
created by install.sh.

Options:
  -n, --name NAME     binfmt entry name (default: $NAME)
  -w, --wrapper PATH  remove this wrapper as well
  -h, --help          show this help
EOF
}

die() {
	echo "$PROG: $*" >&2
	exit 1
}

while [ $# -gt 0 ]; do
	case "$1" in
	-n | --name)
		NAME=$2
		shift 2
		;;
	-w | --wrapper)
		WRAPPER=$2
		shift 2
		;;
	-h | --help)
		usage
		exit 0
		;;
	*)
		usage >&2
		die "unknown option: $1"
		;;
	esac
done

[ "$(id -u)" -eq 0 ] || die "must be run as root (use sudo)"

if [ -e "$BINFMT_DIR/$NAME" ]; then
	printf '%s' -1 >"$BINFMT_DIR/$NAME" 2>/dev/null || true
	echo "$PROG: unregistered '$NAME'"
fi

conf=$CONF_DIR/$NAME.conf
if [ -e "$conf" ]; then
	rm -f "$conf"
	echo "$PROG: removed $conf"
fi

if [ -n "$WRAPPER" ] && [ -e "$WRAPPER" ]; then
	rm -f "$WRAPPER"
	echo "$PROG: removed $WRAPPER"
fi

if command -v systemctl >/dev/null 2>&1; then
	systemctl restart systemd-binfmt.service || true
elif command -v rc-service >/dev/null 2>&1 && [ -e /etc/init.d/binfmt ]; then
	rc-service binfmt restart || true
fi

echo "$PROG: done."
