#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
[[ $(id -u) == 0 ]] || { echo 'Run with sudo bash install.sh'; exit 1; }
umask 077
python3 -B -m unittest -v test_lev test_panel test_access
exec python3 -B setup_server.py </dev/tty
