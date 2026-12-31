#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
[[ $(id -u) == 0 ]] || { echo 'Use sudo bash install.sh'; exit 1; }
umask 077
python3 -c 'import sys; assert sys.version_info >= (3,10)'
python3 -B -m unittest -v test_lev test_panel
install -d -m 0755 /opt/lev-alerts
install -d -m 0700 /etc/lev-alerts
if [[ ! -e /etc/lev-alerts/config.json || "${1:-}" == "--pair" ]]; then
  if systemctl is-active --quiet lev-alerts.service; then
    systemctl stop lev-alerts.service
    trap 'systemctl start lev-alerts.service' EXIT
  fi
  python3 -B bot.py setup /etc/lev-alerts/config.json
fi
python3 - <<'PY'
import json,secrets,pathlib
p=pathlib.Path('/etc/lev-alerts/config.json')
c=json.loads(p.read_text())
if 'password' not in c:
    c['password']=secrets.token_urlsafe(20)
    print('Panel username: admin   password:',c['password'])
c.setdefault('hook',secrets.token_urlsafe(32))
tmp=p.with_suffix('.tmp')
tmp.write_text(json.dumps(c,indent=2))
tmp.chmod(0o600)
tmp.replace(p)
PY
install -m 0644 bot.py lev.py panel.py panel.html /opt/lev-alerts/
install -m 0644 lev-alerts.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable lev-alerts.service
systemctl restart lev-alerts.service
sleep 3
systemctl is-active lev-alerts.service
echo 'Panel via SSH: ssh -L 8787:127.0.0.1:8787 user@server'
echo 'Open http://127.0.0.1:8787'
echo 'Check /status in Telegram. Logs: sudo journalctl -fu lev-alerts'
