#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
[[ $(id -u) == 0 ]] || { echo 'Run with sudo bash install.sh'; exit 1; }
umask 077
python3 -B -m unittest test_lev test_panel test_access test_console
if [[ ${1:-} == --web-update ]]; then
    app=/opt/lev-alerts
    [[ -s /etc/lev-alerts/config.json && -f "$app/access.py" ]] || { echo 'Install LEV Alerts 3 first.'; exit 1; }
    backup=$(mktemp -d /opt/lev-alerts/.before-live.XXXXXXXX)
    files=(bot.py lev.py panel.py panel.html)
    for f in "${files[@]}"; do cp -p "$app/$f" "$backup/$f"; done
    echo "Previous code: $backup"
    active=0
    if systemctl is-active --quiet lev-alerts.service; then active=1; fi
    rollback() {
        echo 'Restoring previous code'
        for f in "${files[@]}"; do cp -p "$backup/$f" "$app/$f"; done
        if ((active)); then systemctl restart lev-alerts.service; fi
    }
    trap rollback EXIT
    for f in "${files[@]}"; do install -m 0644 "$f" "$app/$f.new"; mv -f "$app/$f.new" "$app/$f"; done
    if ((active)); then
        systemctl restart lev-alerts.service
        python3 -B -c 'import levctl as cli, json, sys; sys.exit(0 if cli.healthy(json.loads(cli.CONFIG.read_bytes()), 15) else 1)'
    fi
    trap - EXIT
    echo 'Live status installed. Sign in again to see the changes.'
    exit 0
elif [[ ${1:-} == --menu-only ]]; then
    [[ -s /etc/lev-alerts/config.json && -f /opt/lev-alerts/access.py && -f /opt/lev-alerts/setup_server.py ]] || {
        echo 'Install LEV Alerts 3 first using the README command.'
        exit 1
    }
    (cd /opt/lev-alerts && python3 -B -c 'import setup_server,access,lev,panel')
elif [[ $# == 0 ]]; then
    python3 -B setup_server.py </dev/tty
else
    echo 'Usage: bash install.sh [--menu-only|--web-update]'
    exit 1
fi
install -D -o root -g root -m 0755 levctl.py /usr/local/bin/lev-alerts
echo 'Open the management console with: lev-alerts'
