```bash
(set -e; d=$(mktemp -d); curl -qfsS --retry 3 https://codeload.github.com/smilec0der/LEV-Alerts/tar.gz/refs/heads/main -o "$d/lev.tgz"; tar -xzf "$d/lev.tgz" -C "$d" --strip-components=1; sudo bash "$d/install.sh")
```
