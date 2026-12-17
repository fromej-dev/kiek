#!/usr/bin/env bash
# Shrink the picture when the TV cuts off its edges (overscan). Installed as
# /usr/local/sbin/kiek-overscan. Takes effect after a reboot.
#
#   sudo kiek-overscan            show the current setting
#   sudo kiek-overscan 40         40 pixels of black border on every side
#   sudo kiek-overscan 60 60 30 30  left right top bottom
#   sudo kiek-overscan off        full picture again
#
# Works through the kernel's display margins (video=HDMI-A-n:margin_left=...
# in cmdline.txt), so the home screen, Netflix and the video player all fit.
set -euo pipefail

QUIET=0; [[ "${1:-}" == "--quiet" ]] && QUIET=1 && shift
CMDLINE=/boot/firmware/cmdline.txt; [[ -f $CMDLINE ]] || CMDLINE=/boot/cmdline.txt
[[ -f /etc/default/kiek ]] && . /etc/default/kiek
HDMI_PORT="${HDMI_PORT:-0}"
CONN="HDMI-A-$((HDMI_PORT + 1))"

if [[ $# -eq 0 ]]; then
  echo "Overscan: ${KIEK_OVERSCAN:-off} (TV on $CONN)"
  grep -o "video=HDMI-A-[0-9][^ ]*" "$CMDLINE" 2>/dev/null || true
  exit 0
fi
if [[ $EUID -ne 0 ]]; then echo "Run with sudo: sudo kiek-overscan $*"; exit 1; fi
if [[ ! -f $CMDLINE ]]; then echo "!! No cmdline.txt found; overscan not changed"; exit 1; fi

case "${1,,}" in off|none|no|0) set -- 0 0 0 0 ;; esac
if [[ $# -eq 1 ]]; then set -- "$1" "$1" "$1" "$1"; fi
if [[ $# -ne 4 ]]; then echo "Give one number (every side) or four (left right top bottom)"; exit 1; fi
for v in "$@"; do
  if ! [[ "$v" =~ ^[0-9]+$ ]] || (( v > 400 )); then echo "Not a pixel value between 0 and 400: $v"; exit 1; fi
done
VALUE="$1"; [[ "$1 $2 $3" != "$4 $4 $4" ]] && VALUE="$1,$2,$3,$4"
[[ "$*" == "0 0 0 0" ]] && VALUE=""

python3 - "$CMDLINE" "$CONN" "$@" <<'PY'
import re, sys
path, conn, left, right, top, bottom = sys.argv[1:]
tokens = open(path).read().split()
out, target = [], None
for tok in tokens:
    m = re.fullmatch(r"video=(HDMI-A-\d+):(.*)", tok)
    if not m:
        out.append(tok)
        continue
    # drop margins on both HDMI ports (the TV may have moved), keep anything else (a mode, rotate=...)
    opts = [o for o in m.group(2).split(",") if o and not o.startswith("margin_")]
    if opts:
        out.append(f"video={m.group(1)}:{','.join(opts)}")
        if m.group(1) == conn:
            target = len(out) - 1
margins = dict(margin_left=left, margin_right=right, margin_top=top, margin_bottom=bottom)
if any(v != "0" for v in margins.values()):
    extra = ",".join(f"{k}={v}" for k, v in margins.items())
    if target is None:
        out.append(f"video={conn}:{extra}")
    else:
        out[target] += "," + extra
open(path, "w").write(" ".join(out) + "\n")
PY

if [[ -f /etc/default/kiek ]]; then
  if grep -q '^KIEK_OVERSCAN=' /etc/default/kiek; then
    sed -i "s/^KIEK_OVERSCAN=.*/KIEK_OVERSCAN=$VALUE/" /etc/default/kiek
  else
    echo "KIEK_OVERSCAN=$VALUE" >>/etc/default/kiek
  fi
fi
[[ $QUIET -eq 1 ]] && exit 0
if [[ -z "$VALUE" ]]; then echo "Overscan off."; else echo "Overscan set to $VALUE pixels ($CONN)."; fi
echo "Reboot to apply:  sudo reboot"
