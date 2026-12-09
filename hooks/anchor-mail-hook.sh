#!/bin/sh
# anchor-mail: подмешать непрочитанные письма в контекст (UserPromptSubmit,
# PostToolUse). Хук срабатывает на КАЖДОМ вызове инструмента в каждой сессии
# с плагином, поэтому без писем он выходит, не запуская ни python, ни git:
# одна проверка файлов своего ящика. Ящик — каталог запуска агента (корень
# дерева) побайтно, как slug() в scripts/anchor-mail.
root="${ANCHOR_MAIL_DIR:-$HOME/.anchor/mail}"
[ -d "$root" ] || exit 0
for d in "${CLAUDE_PROJECT_DIR:-}" "$PWD"; do
  [ -n "$d" ] || continue
  real=$(cd "$d" 2>/dev/null && pwd -P) || continue
  s=$(printf '%s' "$real" | LC_ALL=C tr -c 'A-Za-z0-9._-' '-')
  for f in "$root/$s"/new/*.json; do
    [ -e "$f" ] && exec python3 "$(dirname "$0")/../scripts/anchor-mail" hook "${1:-UserPromptSubmit}"
    break
  done
done
exit 0
