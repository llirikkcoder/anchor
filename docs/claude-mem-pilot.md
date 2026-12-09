# Пилот памяти claude-mem для Anchor

Проверен 07.12.2026, задача `haq-ai-concept-gsx8`: claude-mem 17.2.4,
Bun 1.4.5, Claude Code 2.1.332. Наблюдатель использует подписку Claude;
Cloud Sync выключен. Это локальная настройка машины, PR её не устанавливает.

## Состояние на 08.12.2026: включён для всех

Кирилл решил встроить claude-mem в Anchor (08.12.2026) и прошёл мастер установки
(`http://localhost:37701/?setup=1`). Мастер установил плагин в scope `user`: в глобальных
`enabledPlugins` теперь `"claude-mem@thedotmack": true`, память пишут **все** сессии Claude Code, не только
деревья Anchor. Очередь всё равно пишет локальное включение в новые деревья Claude-воркеров (если плагин
установлен; `ANCHOR_CLAUDE_MEM=0` — нет), чтобы Anchor не зависел от глобального флага, а деревьям HAQ
(`haq-ai-concept`, `haq-wt`) — локальное **выключение**, оно перекрывает глобальное. Codex читает хуки
claude-mem глобально (`~/.codex/hooks.json`), локально их не выключить — там HAQ держит только
`CLAUDE_MEM_EXCLUDED_PROJECTS`. Мастер подключил и другие среды:
Codex CLI (`~/.codex/hooks.json`, `config.toml`), OpenCode, Kimi, Antigravity, DeepSeek Harness
(для него нужен `pnpm` — без него шаг падает и мастер висит в «waiting-for-choice»).

Что это меняет:
- HAQ теперь защищает только исключение по пути (`CLAUDE_MEM_EXCLUDED_PROJECTS`); на Codex и других средах
  оно вживую не проверено.
- Мастер импортировал историю сессий других проектов. Среди них есть записи с именами проектов вида `haq-…`
  без `cwd` (`haq-target-work`, `haq-cmd`, `haq-atlas-codeboarding`): шаблоны `haq-ai-concept`/`haq-wt` их не
  ловят. Содержимое не читалось. Удалять ли и расширять ли исключение — решение Кирилла.
- Сборщик журнала решений берёт из claude-mem кандидатов (docs/decision-journal.md, «Кандидаты из claude-mem»).

### Решения Кирилла 08.12.2026 (доска вопросов)

- **Среды** (`a8qa1208-claudemem-envs`): расширить на Codex-воркеров только после проверки, что HAQ
  в Codex исключён; остальные среды мастера не включать.
  - Проверка 08.12 (`codex exec` 0.174.0 с меткой: в дереве Anchor и в `/private/tmp/haq-wt/…`):
    **не записался ни один запуск, включая контрольный в Anchor**. Хуки claude-mem в
    `~/.codex/hooks.json` мастер дописал, но в `hooks.state` `~/.codex/config.toml` они не подтверждены,
    и Codex их не запускает; все Codex-сессии в базе — импорт истории (без `memory_session_id`).
    Исключение HAQ в Codex поэтому **не проверено**, Codex-воркерам память **не включена**. Следующий
    шаг — Кирилл подтверждает хуки claude-mem в интерактивном Codex (настройка безопасности, агент её
    не делает), затем повторить те же два запуска: в Anchor запись есть, в `haq-wt` — нет.
  - Мастер уже подключил claude-mem к Antigravity (`~/.gemini/config/hooks.json`, MCP,
    `~/.agents/rules/claude-mem-context.md`), OpenCode, Kimi и DeepSeek Harness. Antigravity — это и
    agy-воркеры Anchor: их хуки глобальные, очередь их не выключает. Снять эти среды
    (`npx claude-mem uninstall --ide <среда>` или мастер) — действие Кирилла.
- **Телеметрия** (`a8qa1208-claudemem-telemetry`): выключить. Переключатель в мастере меняет Кирилл;
  на 08.12 `~/.claude-mem/telemetry.json` → `"enabled": true`, мастер выбирал `telemetryEnabled: true`.

Ниже — пилот 07.12 как был; раздел «Исправление» про локальную установку устарел.

## Что мешало записи

1. Launcher, собранный Bun 1.3.14, не проходил `codesign --verify --strict`.
   После `bun upgrade` до 1.4.5 launcher пересобран официальным installer;
   `doctor` и проверка подписи проходят. Старый binary оставлен рядом как
   `~/.local/bin/claude-mem.pre-gsx8`.
2. Главная причина отсутствия сессий Anchor: пользовательская настройка
   `enabledPlugins["claude-mem@thedotmack"]=false`. Claude Code учитывал локальное
   включение, но claude-mem проверял только глобальный запрет и завершал hook
   с кодом 0 до обработки события. Поэтому успешный exit не доказывал capture.

Исправление: пользовательская регистрация удалена через
`claude plugin uninstall claude-mem@thedotmack --scope user`, плагин установлен
локально через `claude plugin install claude-mem@thedotmack --scope local`.
В глобальных `enabledPlugins` ключ отсутствует; локальные настройки Anchor
включают плагин. Не устанавливать глобальное `false` как способ ограничения
этой версии: оно подавляет и локальные hooks. Новому worktree требуется своё
локальное включение. Codex и другие среды в пилот не входят.

## Настройки данных

В `~/.claude-mem/settings.json` действуют:

```json
{
  "CLAUDE_MEM_PROVIDER": "claude",
  "CLAUDE_MEM_AUTO_UPDATE": "false",
  "CLAUDE_MEM_WORK_STATE_ENABLED": "false",
  "CLAUDE_MEM_REDACT_ENABLED": "true",
  "CLAUDE_MEM_CONTEXT_PROJECTS": "current",
  "CLAUDE_MEM_PROJECT_NAME_SOURCE": "git-remote",
  "CLAUDE_MEM_EXCLUDED_PROJECTS": "haq-ai-concept,**/haq-ai-concept/**,haq-wt,**/haq-wt/**"
}
```

Cloud Sync дополнительно выключен installer-ом при выборе локального Claude.
`git-remote` даёт Anchor и его worktree общий ключ `llirikkcoder/anchor`.
Память — подсказка: состояние Git/PR, доставку вопроса и разрешения нужно
перепроверять по первоисточнику. Собственный список задач claude-mem отключён,
поскольку задачи и состояние Anchor ведут bd и worker-state.

Исключения проверяются по пути: `**` покрывает несколько каталогов, `*` — один.
Запрет действует на новые записи. Он не удаляет ранее записанные данные и
не служит разграничением доступа к существующей базе. Пять прежних наблюдений
HAQ оставлены без изменения; импортировать их в Anchor нельзя.
`<private>…</private>` подходит для отдельных фрагментов, но не заменяет
исключение всего проекта HAQ.

## Проверки и доказательства

- `bun --version` → 1.4.5; `codesign --verify --strict ~/.local/bin/claude-mem`
  → exit 0; `npx claude-mem doctor` → required checks passed, Cloud Sync off,
  auto-update off, observer claude.
- Новая сессия `claude -p` в Anchor с разрешённым `Read` прочитала README.
  В SQLite появилась сессия `llirikkcoder/anchor` и наблюдение #8
  `Anchor panel auto-close conditions documented in README`.
- Следующий вызов `claude-mem hook claude-code context` с JSON
  `session_id`, `cwd` Anchor и `source=startup` вернул это наблюдение.
- `POST /api/memory/save` с синтетическим текстом и `cwd` основного HAQ
  либо вложенного `haq-wt` вернул
  `{"success":false,"skipped":true,"reason":"project_excluded"}`.
- Свежий `claude -p` в `/private/tmp/haq-wt/gsx8-synthetic` с явно загруженным
  `--plugin-dir` claude-mem ответил `EXCLUSION_PROBE_OK`. Sentinel prompt
  `GSX8_EXCLUDED_CLAUDE_DEC07` и сессия этого пути в SQLite отсутствуют;
  количество исторических наблюдений HAQ осталось 5.

Для повторной проверки читать базу через SQLite `mode=ro`, сверять
`sdk_sessions.cwd`, `user_prompts.prompt_text` и `observations.project`.
Не читать реальные досье ради тестирования исключений. Тестовый текст должен
быть синтетическим. Не считать ручной `memory/save` проверкой автоматического
наблюдателя: нужна свежая сессия, событие инструмента и запись после него.

## Отключение и ограничения

В Anchor: `claude plugin disable claude-mem@thedotmack --scope local` и новая
сессия. Данные сохранятся. Для остановки сервиса — `claude-mem stop`.
Cloud Sync и автообновления не включать при повторной установке. Также
отключено `thedotmack.autoUpdate` в `~/.claude/plugins/known_marketplaces.json`:
обновление marketplace со стороны Claude Code независимо от
`CLAUDE_MEM_AUTO_UPDATE`.

Текущий вход Claude предупреждает о возможном истечении до 10.12.2026.
При ошибке авторизации наблюдателя потребуется обновить вход. За пределами
этого пилота остались интеграция с журналом решений (сделана 08.12, кандидатами), Codex
(подключён мастером 08.12, не проверен), автоматическое принятие уроков и очистка исторической памяти HAQ.

Официальные источники: [установка](https://docs.claude-mem.ai/installation),
[настройки и исключения](https://docs.claude-mem.ai/configuration).
