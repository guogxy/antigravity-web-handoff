#!/bin/bash
# Install this extracted plugin in the user's Antigravity profile.
set -eu

source_dir="$(cd "$(dirname "$0")" && pwd -P)"
plugin_name=antigravity-web-handoff
skill_name=web-handoff
upstream=https://github.com/guogxy/antigravity-web-handoff
config_dir="$HOME/.gemini/config"
destination="$config_dir/plugins/$plugin_name"

if [[ ! -f "$source_dir/skills/$skill_name/SKILL.md" || ! -f "$source_dir/plugin.json" ]]; then
  echo '请先解压整个 Web-Handoff-macOS.zip，再打开其中的 Install.command。' >&2
  exit 1
fi

# Stage only the files distributed by this skill. Keep examples, workspace
# rules, Git history, and integration credentials out of the installed plugin.
mkdir -p "$config_dir/plugins"
lock="$config_dir/.$plugin_name-install.lock"
if ! /usr/bin/shlock -p "$$" -f "$lock"; then
  echo '另一个安装程序正在运行，请稍后重试。' >&2
  exit 1
fi
stage=''
cleanup() {
  if [[ -n "$stage" ]]; then
    if [[ -d "$stage/previous" && ! -e "$destination" ]]; then
      mv "$stage/previous" "$destination"
    fi
    rm -rf "$stage/$plugin_name"
    rmdir "$stage" 2>/dev/null || true
  fi
  rm -f "$lock"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

if [[ -e "$destination" || -L "$destination" ]]; then
  if [[ -L "$destination" || ! -f "$destination/plugin.json" ]] ||
     [[ "$(/usr/bin/plutil -extract repository raw -o - "$destination/plugin.json" 2>/dev/null || true)" != "$upstream" ]]; then
    echo "该位置已存在其他内容，安装已停止：$destination" >&2
    exit 1
  fi
fi

stage="$(mktemp -d "$config_dir/.$plugin_name.XXXXXX")"
bundle="$stage/$plugin_name"
mkdir -p "$bundle/skills"
cp "$source_dir/plugin.json" "$source_dir/LICENSE" "$bundle/"
cp -R "$source_dir/skills/$skill_name" "$bundle/skills/"

if [[ -d "$destination" ]] && diff -qr -x __pycache__ -x .DS_Store "$bundle" "$destination" >/dev/null; then
  echo '此版本已经安装。'
  exit 0
fi

# Finder launches can have a shorter PATH than interactive shells.
agy="$(command -v agy || true)"
if [[ -z "$agy" ]]; then
  for candidate in "$HOME/.local/bin/agy" /Applications/Antigravity.app/Contents/Resources/bin/agy; do
    if [[ -x "$candidate" ]]; then
      agy="$candidate"
      break
    fi
  done
fi

if [[ -n "$agy" ]]; then
  "$agy" plugin validate --strict "$bundle"
  "$agy" plugin install "$bundle"
else
  # Antigravity App discovers global plugins in ~/.gemini/config/plugins/.
  # Keep the prior installation outside that directory if this is an update.
  if [[ -d "$destination" ]]; then
    mv "$destination" "$stage/previous"
    echo "已保留上一份插件：$stage/previous"
  fi
  mv "$bundle" "$destination"
fi

echo 'Web Handoff 已就绪。请在 Antigravity 中打开 Git 项目，开启新对话并输入 /web-handoff。'
