```bash
(set -e; d=$(mktemp -d); curl -qfsSL --proto '=https' --proto-redir '=https' -u smilec0der https://api.github.com/repos/smilec0der/LEV-Alerts/tarball/main -o "$d/lev.tgz"; tar -xzf "$d/lev.tgz" -C "$d" --strip-components=1; sudo bash "$d/install.sh")
```
