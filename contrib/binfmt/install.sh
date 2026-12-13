#!/bin/sh
#
# install.sh - register Amiga HUNK executables with binfmt_misc so that
# running an Amiga program executes it through vamos.
#
# See docs/vamos/user/binfmt.rst for the background.
#
set -eu

PROG=$(basename "$0")

NAME=Amiga
VAMOS=
FLAGS=
WRAPPER=
PERSIST=yes
REGISTER=yes
WRAPPER_DIR=/usr/local/bin

MAGIC='\x00\x00\x03\xf3'
CONF_DIR=/etc/binfmt.d
BINFMT_DIR=/proc/sys/fs/binfmt_misc
MAX_INTERP=127

usage() {
	cat <<EOF
Usage: sudo $PROG [options]

Register the Amiga executable format (HUNK_HEADER \$000003F3) with
binfmt_misc so that Amiga programs run through vamos directly.

Options:
  -n, --name NAME     binfmt entry name (default: $NAME)
  -v, --vamos PATH    interpreter, absolute path to vamos
                      (default: the vamos found in PATH)
  -f, --flags FLAGS   binfmt flags (default: none; do not use P)
  -w, --wrapper PATH  register this wrapper as the interpreter instead of
                      vamos; created automatically if the vamos path is
                      longer than $MAX_INTERP characters
      --no-persist    do not write $CONF_DIR/NAME.conf
      --no-register   only write the config, do not register now
  -h, --help          show this help

The persistent config is read by systemd-binfmt.service (systemd) or the
binfmt service (OpenRC); both read $CONF_DIR.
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
	-v | --vamos)
		VAMOS=$2
		shift 2
		;;
	-f | --flags)
		FLAGS=$2
		shift 2
		;;
	-w | --wrapper)
		WRAPPER=$2
		shift 2
		;;
	--no-persist)
		PERSIST=no
		shift
		;;
	--no-register)
		REGISTER=no
		shift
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

# --- locate vamos --------------------------------------------------------
if [ -z "$VAMOS" ]; then
	VAMOS=$(command -v vamos || true)
fi
[ -n "$VAMOS" ] || die "can't find 'vamos' in PATH; pass it with -v /path/to/vamos"

# resolve symlinks to a stable absolute path (fall back if readlink is limited)
resolved=$(readlink -f "$VAMOS" 2>/dev/null || true)
if [ -n "$resolved" ]; then
	VAMOS=$resolved
fi
case "$VAMOS" in
/*) ;;
*) die "'$VAMOS' is not an absolute path" ;;
esac
[ -x "$VAMOS" ] || die "'$VAMOS' is not executable"

# --- optional wrapper for long interpreter paths -------------------------
if [ -z "$WRAPPER" ] && [ ${#VAMOS} -gt "$MAX_INTERP" ]; then
	WRAPPER=$WRAPPER_DIR/vamos-binfmt
fi
if [ -n "$WRAPPER" ]; then
	mkdir -p "$(dirname "$WRAPPER")"
	{
		echo '#!/bin/sh'
		printf 'exec %s "$@"\n' "$VAMOS"
	} >"$WRAPPER"
	chmod 0755 "$WRAPPER"
	echo "$PROG: wrote wrapper $WRAPPER -> $VAMOS"
fi

INTERP=${WRAPPER:-$VAMOS}
[ ${#INTERP} -le "$MAX_INTERP" ] ||
	die "interpreter path is longer than $MAX_INTERP characters: $INTERP"

REG_STR=":$NAME:M::$MAGIC::$INTERP:$FLAGS"

# --- persistent configuration -------------------------------------------
if [ "$PERSIST" = yes ]; then
	mkdir -p "$CONF_DIR"
	printf '%s\n' "$REG_STR" >"$CONF_DIR/$NAME.conf"
	echo "$PROG: wrote $CONF_DIR/$NAME.conf"
fi

# --- register now --------------------------------------------------------
if [ "$REGISTER" = yes ]; then
	# drop a previous entry so a changed interpreter path takes effect
	if [ -e "$BINFMT_DIR/$NAME" ]; then
		printf '%s' -1 >"$BINFMT_DIR/$NAME" 2>/dev/null || true
	fi

	if [ "$PERSIST" = yes ] && command -v systemctl >/dev/null 2>&1; then
		systemctl restart systemd-binfmt.service || true
	elif [ "$PERSIST" = yes ] && command -v rc-service >/dev/null 2>&1 &&
		[ -e /etc/init.d/binfmt ]; then
		rc-service binfmt restart || true
	fi

	if [ ! -e "$BINFMT_DIR/$NAME" ]; then
		if [ ! -e "$BINFMT_DIR/register" ]; then
			command -v modprobe >/dev/null 2>&1 && modprobe binfmt_misc 2>/dev/null || true
			mount -t binfmt_misc binfmt_misc "$BINFMT_DIR" 2>/dev/null || true
		fi
		if [ -e "$BINFMT_DIR/register" ]; then
			printf '%s\n' "$REG_STR" >"$BINFMT_DIR/register" ||
				die "registration failed; is '$NAME' already registered?"
		else
			echo "$PROG: binfmt_misc not available; installed the config only" >&2
		fi
	fi

	if [ -e "$BINFMT_DIR/$NAME" ]; then
		echo "$PROG: registered '$NAME' -> $INTERP"
	fi
fi

echo "$PROG: done. Try: ./your_amiga_program"
