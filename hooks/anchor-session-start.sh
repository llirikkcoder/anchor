#!/bin/sh
# anchor: при старте сессии — дать смысловое ядро, назвать вкладку по якорю и
# рассказать, где мы.
#
# Хук молчит и выходит с нулём везде, где чего-то не хватает: без herdr, без
# beads, вне git, на ветке без якоря. Хук, который ломает старт сессии, будет
# снесён в первый же плохой день — и правильно.
#
# Якорь определяется по имени ветки: feature/aio-ppku-jobs-queue → aio-ppku.
# Если ветку диктует внешний трекер (TKT-2103-search-filters), якорь ищется
# по коду в заголовках задач, от самого частного к общему: ветка
# TKT-1637-SUB-036-input-validator — это подтема SUB-036, а не эпик TKT-1637.
# Второго источника правды ни то, ни другое не создаёт: правда — по-прежнему
# ветка. Файла-маркера в каталоге нет намеренно: он однажды разойдётся с
# веткой, а ветка на worktree одна и незаметно не меняется.

set -u

# Источник старта (startup | resume | clear | compact) — из JSON хука на stdin.
# Claude Code пишет его сразу и закрывает stdin. Чужой вызов (терминал, тест,
# другой скрипт) может оставить stdin открытым без данных: ждём не больше
# секунды и считаем startup — хук не должен виснуть никогда.
hook_source=startup
if [ ! -t 0 ]; then
  hook_source=$(python3 -c 'import json, select, sys
src = "startup"
try:
    if select.select([sys.stdin], [], [], 1)[0]:
        src = json.loads(sys.stdin.read() or "{}").get("source") or "startup"
except Exception:
    pass
print(src)' 2>/dev/null || echo startup)
fi

git rev-parse --git-dir >/dev/null 2>&1 || exit 0

# Всё общее для темы живёт в ОСНОВНОМ дереве репозитория, а работа идёт в
# worktree. Отсюда root — он нужен и ядру, и beads.
# Путь абсолютный намеренно: в основном дереве git-common-dir отдаёт «.git», и
# dirname от него — «.». Относительный root молча ломал две вещи. В основном
# дереве here != root, поэтому хук считал его worktree и писал в его настройки
# BEADS_DIR=./.beads — путь, верный лишь пока cwd совпадает с корнем; а строка
# «beads: общая база основного дерева» печаталась там, где базу никуда не
# уводили.
root=$(cd "$(dirname "$(git rev-parse --git-common-dir 2>/dev/null)")" 2>/dev/null && pwd)
here=$(git rev-parse --show-toplevel 2>/dev/null)

# --- Смысловое ядро -------------------------------------------------------
# Цель, язык, приоритеты и ограничения проекта — то, из чего следуют остальные
# решения. Печатается раньше якоря и не зависит от beads: воркер в изолированном
# worktree иначе не знает о продукте ничего, кроме текста присланной задачи, и
# ограничения приходится копипастить в каждый промпт оркестратора — где их
# однажды забудут или перефразируют.
#
# Ядро пишет человек. Хук его только подаёт и никогда не правит.
for candidate in "$root/CORE.md" "$root/docs/CORE.md" "$root/.anchor/core.md"; do
  [ -f "$candidate" ] || continue
  printf '\n📘 Смысловое ядро — %s\n\n' "${candidate#"$root"/}"
  # Большое ядро не печатаем целиком: оно перестаёт быть ядром, а контекст не
  # резиновый. Обрезанное честно показывает, где читать дальше.
  if [ "$(wc -c < "$candidate")" -le 6000 ]; then
    cat "$candidate"
  else
    head -n 40 "$candidate"
    printf '\n   … целиком: %s\n' "$candidate"
  fi
  break
done

# Карта кода (Graphify) — чтобы воркер читал обзор вместо слепого grep
for gmap in "$here/graphify-out/GRAPH_REPORT.md" "$root/graphify-out/GRAPH_REPORT.md"; do
  [ -f "$gmap" ] || continue
  printf '\n🗺️ Карта кода: %s (изучи до grep, чтобы экономить контекст)\n' "$gmap"
  break
done

# Фиксируем старт работы в worktree для расчёта duration_sec в worker-done
if [ -n "$here" ] && [ "$here" != "$root" ] && [ ! -f "$here/.anchor/started_at" ]; then
  mkdir -p "$here/.anchor" 2>/dev/null
  date +%s > "$here/.anchor/started_at" 2>/dev/null
  ex_file="$(git -C "$here" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)/info/exclude"
  if [ -n "$ex_file" ] && [ -d "$(dirname "$ex_file")" ]; then
    grep -qxF '/.anchor/started_at' "$ex_file" 2>/dev/null || echo '/.anchor/started_at' >> "$ex_file" 2>/dev/null
  fi
fi

# Память тупиков (DEAD ENDS) — чтобы после компакции/рестарта не повторять провальные попытки
if [ -n "$here" ] && [ -s "$here/.anchor/dead-ends.md" ]; then
  printf '\n🚫 Тупики прошлых попыток (не повторять):\n'
  tail -n 15 "$here/.anchor/dead-ends.md"
fi

# --- Команды плагина в PATH -------------------------------------------------
# Claude Code сам кладёт bin/ плагина в PATH Bash. Codex, agy и обычный
# терминал его не видят: им — ссылки в ~/.local/bin (07.12.2026: оркестратор
# звал anchor-requests полным путём — ссылки там заводили руками 15.10, новых
# команд в них не было). Только недостающие и только на стабильный клон
# marketplace, не на версионный кэш: тот уезжает с каждым обновлением.
# Чужой файл с тем же именем не трогаем. Выключить — ANCHOR_LINK_BIN=0.
plugbin="$(cd "$(dirname "$0")/../bin" 2>/dev/null && pwd)"
stable="${ANCHOR_STABLE_SCRIPTS:-$HOME/.claude/plugins/marketplaces/anchor/scripts}"
if [ "${ANCHOR_LINK_BIN:-1}" != 0 ] && [ -n "$plugbin" ] && [ -d "$stable" ] && [ -d "$HOME/.local/bin" ]; then
  for f in "$plugbin"/*; do
    n=$(basename "$f")
    if [ ! -e "$HOME/.local/bin/$n" ] && [ ! -L "$HOME/.local/bin/$n" ] && [ -x "$stable/$n" ]; then
      ln -s "$stable/$n" "$HOME/.local/bin/$n" 2>/dev/null
    fi
  done
fi

# --- Запросы воркеров — оркестратору основного дерева ----------------------
# Раньше блока beads и ветки: в репозитории без beads или на detached HEAD
# хук выходил раньше, и оркестратор запросов не видел. Хук срабатывает и после
# сжатия контекста — запрос не теряется вместе с чатом. Только адресованные
# этой панели (и без адресата): оркестраторов на машине несколько.
if [ -n "$here" ] && [ "$here" = "$root" ] && command -v herdr >/dev/null 2>&1; then
  reqs=$("$(dirname "$0")/../scripts/anchor-requests" list --brief --mine 2>/dev/null)
  if [ -n "$reqs" ]; then
    printf '\n📨 Запросы воркеров ждут решения — anchor-requests show|accept|reject <id>:\n%s\n' "$reqs"
  fi
fi

# --- Ментальность техлида -------------------------------------------------
# Что роль ставит первым, когда приоритеты сталкиваются (mindsets/README.md).
# Только в основном дереве: воркеру чужая ментальность в контексте — второй
# верхний уровень приоритетов. Печатается и после сжатия: иначе роль теряет
# порядок приоритетов ровно тогда, когда контекст уже переписан. Проект может
# держать свою — .anchor/mindsets/techlead.md основного дерева.
if [ -n "$here" ] && [ "$here" = "$root" ] && command -v herdr >/dev/null 2>&1; then
  for mind in "$root/.anchor/mindsets/techlead.md" "$(dirname "$0")/../skills/anchor/mindsets/techlead.md"; do
    [ -f "$mind" ] || continue
    printf '\n🧭 Ментальность роли — техлид:\n\n'
    head -n 40 "$mind"
    [ "$(wc -l < "$mind")" -le 40 ] || printf '\n   … целиком: %s\n' "$mind"
    break
  done
fi

# --- Подхват живых воркеров после перезапуска оркестратора -----------------
# Новая сессия (startup, resume, clear) теряет фоновые ожидания worker-done
# --wait, а новая панель — ещё и имя оркестратора. anchor-status --adopt
# называет своих и осиротевших воркеров: кто сдал без тебя (маркер уже
# лежит — ожидание его не увидит), на ком ждать заново, как вернуть имя.
# После сжатия контекста (compact) фоновые ожидания живы — там молчим.
# Скрипт только читает; --brief молчит, если подхватывать нечего.
if [ -n "$here" ] && [ "$here" = "$root" ] && command -v herdr >/dev/null 2>&1 \
   && [ "${hook_source:-startup}" != "compact" ]; then
  adopt=$("$(dirname "$0")/../scripts/anchor-status" --adopt --brief 2>/dev/null)
  [ -n "$adopt" ] && printf '\n%s\n' "$adopt"
fi

command -v bd >/dev/null 2>&1 || exit 0

branch=$(git rev-parse --abbrev-ref HEAD 2>/dev/null) || exit 0
[ -n "$branch" ] && [ "$branch" != "HEAD" ] || exit 0

# База beads живёт в основном дереве: .beads версионируется лишь частично, и в
# worktree git раскладывает огрызок — config.yaml, metadata.json, hooks. Этого
# хватает, чтобы bd счёл огрызок своим проектом, поднял над ним ПУСТОЙ
# Dolt-сервер и упал с «database not found»: воркер не может ни заявить якорь,
# ни закрыть его. Флаг --db не помогает — он не уводит поиск из рабочего
# каталога. Уводит переменная BEADS_DIR.
[ -d "$root/.beads" ] || exit 0
bd() { BEADS_DIR="$root/.beads" command bd "$@"; }

# Чтобы то же самое работало у самой сессии, а не только внутри хука, кладём
# переменную в настройки worktree. Файл дополняем, а не переписываем: там могут
# быть чужие настройки, и затирать их хуком — худший способ познакомиться.
#
# Здесь же чиним вторую беду того же рода — команды хуков через
# $CLAUDE_PROJECT_DIR. В дереве темы переменная указывает на САМО дерево, а
# скрипты хуков лежат в основном и обычно не под контролем версий: settings
# в дерево доезжают, скрипты нет. Каждая остановка сессии печатает «Hook script
# appears to be missing», и хук при этом не работает в темах вовсе.
#
# Правим путь на абсолютный, а не линкуем каталог: ссылку нужно не забыть
# создать для каждого нового дерева, и её отсутствие отказывает молча.
# ВАЖНО: настройки читаются при старте сессии, поэтому правка догоняет
# СЛЕДУЮЩУЮ сессию в этом каталоге, а не текущую. Состояние сходится, но не
# мгновенно — дерево, заведённое вручную, один раз ошибку всё же напечатает.
if [ -n "$here" ] && [ "$here" != "$root" ] && command -v python3 >/dev/null 2>&1; then
  BEADS_DIR_VALUE="$root/.beads" ROOT_DIR="$root" SETTINGS_DIR="$here/.claude" python3 - <<'PY' 2>/dev/null
import json, os, pathlib
d = pathlib.Path(os.environ["SETTINGS_DIR"]); d.mkdir(exist_ok=True)
p = d / "settings.local.json"
try:
    cfg = json.loads(p.read_text())
    if not isinstance(cfg, dict):
        raise ValueError
except Exception:
    cfg = {}

changed = False

env = cfg.setdefault("env", {})
if env.get("BEADS_DIR") != os.environ["BEADS_DIR_VALUE"]:
    env["BEADS_DIR"] = os.environ["BEADS_DIR_VALUE"]
    changed = True
# Свой Dolt-сервер дереву не нужен: см. anchor-queue (write_settings), 18.10.2026.
if env.get("BEADS_DOLT_AUTO_START") != "0":
    env["BEADS_DOLT_AUTO_START"] = "0"
    changed = True

# $CLAUDE_PROJECT_DIR в команде хука → абсолютный путь основного дерева.
# Трогаем только те команды, где подстановка ведёт к несуществующему файлу:
# если скрипт в дереве есть, значит он туда положен намеренно.
root = os.environ["ROOT_DIR"]
for group in (cfg.get("hooks") or {}).values():
    if not isinstance(group, list):
        continue
    for matcher in group:
        for h in (matcher or {}).get("hooks", []) or []:
            cmd = h.get("command")
            if not isinstance(cmd, str) or "$CLAUDE_PROJECT_DIR" not in cmd:
                continue
            here_path = cmd.replace("$CLAUDE_PROJECT_DIR", os.environ["SETTINGS_DIR"].rsplit("/.claude", 1)[0])
            script = None
            for token in here_path.replace('"', " ").split():
                if token.endswith((".py", ".sh", ".js", ".ts")):
                    script = token
                    break
            if script and os.path.isfile(script):
                continue  # скрипт на месте — не наше дело
            h["command"] = cmd.replace("$CLAUDE_PROJECT_DIR", root)
            changed = True

if changed:
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
PY
fi

# Id якоря в имени ветки: <префикс>/<id>-<что-угодно> или <id>-<что-угодно>.
# Форма id задаётся beads: буквы проекта, дефис, короткий суффикс.
last=${branch##*/}
# Суффикс id у beads разной длины: aio-ppku — четыре знака, am-9ly — три.
# Жёсткая четвёрка молча не узнавала якорь в репозиториях с коротким
# суффиксом — хук выходил как будто ветка вообще не про якорь.
# Подзадача молекулы называется am-1ua.2 — точка входит в id, а не
# отделяет хвост. Без этого якорем становился родительский эпик, и сессия
# рассказывала про тему в целом вместо своей части.
anchor=$(printf '%s' "$last" | sed -E -n 's/^([a-z][a-z0-9]*-[a-z0-9]{3,8}(\.[0-9]+)?)(-.*)?$/\1/p')
# Ветка может нести код внешнего трекера вместо id beads:
# TKT-2103-search-filters. Так живут репозитории, где имена ветвей диктует
# трекер компании, а beads — личный слой поверх него: требовать id якоря в
# начале ветки там значит требовать сменить правило всей команды.
#
# Второго источника правды это не создаёт. Якорь по-прежнему один, просто
# найден не по имени ветки, а по коду, который и так стоит в его заголовке.
#
# Кодов в имени ветки бывает несколько, и они идут от общего к частному:
# TKT-1637-SUB-036-input-validator — это подтема SUB-036 внутри эпика TKT-1637.
# Поэтому разбор идёт с конца: иначе десять ветвей одного эпика опознаются как
# один и тот же якорь, и каждая сессия рассказывает про тему в целом вместо
# своей части. И только если ни один код не открывает чей-то заголовок,
# принимается совпадение в середине текста — там код чаще всего ссылка на
# соседнюю задачу, а не имя темы.
case "$last" in
  *[A-Z]-[0-9]*)
    if [ -z "$anchor" ] && command -v python3 >/dev/null 2>&1; then
      anchor=$(bd list --limit=0 --json 2>/dev/null \
        | ANCHOR_BRANCH_TAIL="$last" python3 -c 'import json, os, re, sys
tail = os.environ["ANCHOR_BRANCH_TAIL"]
try:
    items = json.load(sys.stdin)
except Exception:
    sys.exit(0)
if not isinstance(items, list):
    items = items.get("issues", [])
rank = {"in_progress": 0, "open": 1, "blocked": 2}
codes = re.findall(r"[A-Z][A-Z0-9]*-[0-9]+", tail)
def pick(match):
    hits = [(rank.get(i.get("status"), 3), i.get("id") or "")
            for i in items if match(i.get("title") or "")]
    return sorted(hits)[0][1] if hits else ""
for leading in (True, False):
    for c in reversed(codes):
        if leading:
            rx = re.compile(r"^[^A-Za-z0-9]*(\[[^]]*\][^A-Za-z0-9]*)*"
                            + re.escape(c) + r"(?![A-Za-z0-9])")
            got = pick(rx.match)
        else:
            rx = re.compile(r"(?<![A-Za-z0-9])" + re.escape(c) + r"(?![A-Za-z0-9])")
            got = pick(rx.search)
        if got:
            print(got)
            sys.exit(0)
' 2>/dev/null)
    fi ;;
esac

# Якоря нет — значит это основное дерево (ветка main) либо ветка не по схеме.
# Основному дереву блок якоря не нужен, но нужна процедура: оркестратор —
# единственная роль, которой хук иначе не даёт НИ ИНСТРУМЕНТА, НИ КОМАНДЫ.
# Он получает ядро («темы живут в worktree») и заполняет пробел тем, чем
# заполнил бы любой — `git worktree add` и сообщением соседу. Дерево при этом
# появляется, а вкладка нет, и человек не видит, кто над чем работает.
if [ -z "$anchor" ]; then
  if [ "$here" = "$root" ] && command -v herdr >/dev/null 2>&1; then
    printf '\n🎛  Основное дерево — оркестрация. Процедура темы: навык `anchor` (/anchor)\n'
    printf '   ПРАВИЛО 1: воркер — линией ПОД этим пространством, иначе его не видно:\n'
    printf '     git worktree add -b <ветка> <абс.путь> origin/main\n'
    printf '     herdr worktree open --workspace "$HERDR_WORKSPACE_ID" --path <абс.путь> --label <якорь>\n'
    printf '   Не --cwd, не worktree create, не workspace create.\n'
    printf '   Работу соседу отдают тоже через herdr — тогда её видно в списке:\n'
    printf '     herdr agent list · herdr agent prompt <id> "…"\n'
    printf '   Дерево ДРУГОГО репозитория (не того, где ты стоишь) так не открыть —\n'
    printf '   worktree_not_found. Его ставят через anchor-queue: он откроет дерево под\n'
    printf '   пространством того репо и встанет сразу за тобой; anchor-queue plan <тема.json> — сухой прогон.\n'
  fi
  exit 0
fi

# Заголовок берём из json, а не разбираем человекочитаемый вывод: он меняется
# со сменой версии bd, и разбор развалится молча.
title=$(bd show "$anchor" --json 2>/dev/null | python3 -c 'import json,sys
try:
    d = json.load(sys.stdin)
    print((d[0] if isinstance(d, list) else d).get("title", ""))
except Exception:
    pass' 2>/dev/null)

# Ветка выглядит как якорь (регулярка сработала), а такой задачи в beads нет —
# переименовали, закрыли, или это вовсе не якорь, а случайное совпадение формы
# (ветка feature/aio-claude-plugin даёт «aio-claude», которого никогда не было).
# Раньше здесь был тихий exit 0 — тот же самый, что у «эта ветка не про якорь
# вовсе» (anchor пуст). Два разных случая выглядели для человека одинаково:
# ядро напечаталось, вкладка не переименовалась, якоря не видно — и непонятно,
# это норма или тема потерялась. Воркдерево ai-office-claude-plugin отловило
# это живьём: 12.10.2026 здесь молчало именно так.
if [ -z "$title" ]; then
  printf '\n⚠️  Ветка похожа на якорь «%s», но такой задачи в beads нет.\n' "$anchor"
  printf '   Переименовали, закрыли или ветка не про якорь — вкладка и статус темы не покажутся.\n'
  printf '   bd show %s · bd search <слово>\n' "$anchor"
  exit 0
fi

# Имя вкладки — заголовок якоря, а не его id: имя читают глазами.
#
# Переименовывается только вкладка worktree. Основное дерево — место оркестрации:
# оттуда заводят якоря, сводят в main и убирают за собой, и оно не является
# темой. Назвать его вкладку темой значит соврать дважды: сессия там не занята
# этой темой, а имя вдобавок меняется от того, на какой ветке основное дерево
# случайно осталось.
#
# Цена решения: кто работает в одном дереве без worktree, переименования не
# получит. Это следует из самой схемы — тема живёт в отдельном каталоге, — и
# лучше, чем вкладка-оркестратор с чужим именем.
if [ "${HERDR_ENV:-}" = "1" ] && [ -n "${HERDR_PANE_ID:-}" ] \
   && [ -n "$here" ] && [ "$here" != "$root" ] \
   && command -v herdr >/dev/null 2>&1; then
  tab=$(herdr pane get "$HERDR_PANE_ID" 2>/dev/null | python3 -c 'import json,sys
try: print(json.load(sys.stdin)["result"]["pane"].get("tab_id",""))
except Exception: pass' 2>/dev/null)
  # Воркера из очереди назвала сама очередь — «<тикет> <pane_id> <суть>»; хук
  # этого имени не перетирает заголовком якоря (ни на compact, ни на resume).
  if [ -s "$here/.anchor/tab-title" ]; then
    tab_title=$(head -n 1 "$here/.anchor/tab-title")
  else
    tab_title=$title
  fi
  [ -n "$tab" ] && herdr tab rename "$tab" "$tab_title" >/dev/null 2>&1
fi

# Что сессия должна знать, не спрашивая: чем занят этот якорь и что в нём открыто.
printf '\n⚓ Якорь: %s — %s\n   ветка: %s\n' "$anchor" "$title" "$branch"
children=$(bd list --status=open --limit=0 2>/dev/null | grep -F "$anchor" | head -5)
[ -n "$children" ] && printf '   открыто в теме:\n%s\n' "$children"

# Своя база у темы не заводится: и хук, и сессия ходят в основное дерево.
[ -n "$here" ] && [ "$here" != "$root" ] && \
  printf '   beads: общая база основного дерева (BEADS_DIR=%s)\n' "$root/.beads"

# Чем кончилась прошлая сессия. Спрашиваем не трекер, а репозиторий: задача
# закрывается в конце, а обрывается работа посередине — и тогда единственный
# честный ответ «на чём остановились» лежит в последнем коммите и в том, что
# осталось незакоммиченным.
tip=$(git log -1 --format='%h %s (%cr)' 2>/dev/null)
[ -n "$tip" ] && printf '   последнее: %s\n' "$tip"

dirty=$(git status --porcelain 2>/dev/null | wc -l | tr -d ' ')
if [ "${dirty:-0}" -gt 0 ]; then
  # Незакоммиченное — не беспорядок, а прерванная мысль: сказать о нём нужно
  # раньше, чем человек начнёт следующую правку поверх.
  printf '   не закоммичено файлов: %s\n' "$dirty"
fi
exit 0
