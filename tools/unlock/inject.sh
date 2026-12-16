#!/bin/bash
# Chèn bộ khóa kích hoạt (mã mở khóa như Đo Sóng CGI) vào project Android ngay trước khi build.
# Dùng được cho project có sẵn trong repo lẫn project tạo ra lúc build.
cd "${GITHUB_WORKSPACE:-.}"
HERE="tools/unlock"
P=$(echo "${PUB:-$PUB_DEFAULT}" | tr -d ' \r\n')
N=0
for MAN in $(grep -rl --include=AndroidManifest.xml "android.intent.category.LAUNCHER" . 2>/dev/null \
      | grep "/src/main/AndroidManifest.xml" | grep -v "/build/\|node_modules\|/\.git/\|tools/unlock"); do
  D="$(dirname "$MAN")/java/app/unlock"
  mkdir -p "$D"
  cp "$HERE"/app/unlock/*.java "$D"/
  if ! grep -q "app.unlock.UnlockInit" "$MAN"; then
    python3 - "$MAN" <<'PY'
import sys
p = sys.argv[1]
s = open(p, encoding='utf-8').read()
add = ('        <activity android:name="app.unlock.UnlockActivity" android:exported="false"\n'
       '            android:theme="@android:style/Theme.Material.Light.NoActionBar" />\n'
       '        <provider android:name="app.unlock.UnlockInit"\n'
       '            android:authorities="${applicationId}.unlockinit" android:exported="false" />\n')
i = s.rindex('</application>')
open(p, 'w', encoding='utf-8').write(s[:i] + add + s[i:])
PY
  fi
  if [ -n "$P" ]; then sed -i "s|__UNLOCKPUB__|$P|" "$D/Activation.java"; fi
  echo "Da chen khoa vao: $MAN"
  N=$((N+1))
done
[ -n "$P" ] && echo "::add-mask::$P"
if [ -n "$P" ]; then echo "Kich hoat: BAT ($N app)"; else echo "Kich hoat: TAT - chua co khoa ($N app)"; fi
