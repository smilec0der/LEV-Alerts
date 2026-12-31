#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
[[ $(id -u) == 0 ]] || { echo 'Run with sudo bash install.sh'; exit 1; }
umask 077
python3 -B -m unittest test_lev test_panel test_access test_console
if [[ ${1:-} == --menu-only ]]; then
    [[ -s /etc/lev-alerts/config.json && -f /opt/lev-alerts/access.py && -f /opt/lev-alerts/setup_server.py ]] || {
        echo 'Install LEV Alerts 3 first using the README command.'
        exit 1
    }
    (cd /opt/lev-alerts && python3 -B -c 'import setup_server,access,lev,panel')
elif [[ $# == 0 ]]; then
    python3 -B setup_server.py </dev/tty
else
    echo 'Usage: bash install.sh [--menu-only]'
    exit 1
fi
install -D -o root -g root -m 0755 levctl.py /usr/local/bin/lev-alerts
echo 'Open the management console with: lev-alerts'
