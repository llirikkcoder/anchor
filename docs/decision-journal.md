# Журнал решений Кирилла

Страница: https://claude.ai/artifact/QbGMj9EccAgPRYLfpZWB9w (приватная, база `db`).
Лента времени (темы по строкам, время по Тбилиси UTC+4, в базе UTC) и список с фильтром по дню, проекту, теме.
Клик по точке или строке показывает источник: доску, тикет EvaTeam, результат.

Принцип: запись — структурированный факт с источником. Пересказ модели не доказательство.
В журнал не попадают текст досье, секреты, переписка Татьяны, Цемы и Гио; решение пишется коротко.

## Коллекции

`decisions` — одно решение: `ts` (ISO UTC), `text` (слова Кирилла дословно, коротко), `topic` (AS-xxxx или тема),
`project` (haq / anchor / atlas / прочее), `where` (`доска <id>` / `чат оркестратора` / `окно воркера <панель>` / `Telegram`),
`outcome` (коммит, PR, id комментария EvaTeam, статус), `by` (кто записал). Необязательные: `question`, `source` (https-ссылка), `ticket`.

`lanes` — полоса работы: `topic`, `label`, `start`, `end` (пусто, пока идёт), `worker`; необязательные `project`, `source`, `anchor`.

## Добавить решение из чата (одной записью)

Вызов ArtifactData (`doc_id` любой уникальный, например `d-<время>`):

```
ArtifactData action=set
  url=https://claude.ai/artifact/QbGMj9EccAgPRYLfpZWB9w
  collection=decisions  doc_id=d-20261208-0930-as2850
  data={"ts":"2026-12-08T05:30:00Z","text":"Сливаем PR после проверки на стенде",
        "topic":"AS-2850","project":"haq","where":"чат оркестратора",
        "outcome":"PR !412, слит","by":"оркестратор w2:p7"}
```

`ts` берите из времени сообщения Кирилла (UTC; Тбилиси минус 4 часа). Закрыть полосу: `action=update`
у документа `lanes/<id>` с `if_version` и `data={"end":"2026-12-08T07:00:00Z"}`.

## Сборщик

`scripts/decision-journal-collect` собирает новые записи из доски, комментариев EvaTeam («Решение Кирилла», тикеты
спринта SPR-000245) и очереди воркеров (полосы: `~/.anchor/queue/started`, `.anchor/done.json`, bd). Только чтение.

1. Выгрузить доску (её сборщик не трогает), агентом:
   `ArtifactData action=list url=<доска DTtfiCH8NhKgn3qhBV7fCk> collection=questions query={"limit":1000} out_dir=/tmp/board`
2. Запустить: `scripts/decision-journal-collect --since 2026-12-08 --until 2026-12-09 --board-dir /tmp/board/questions --out jo`
   (даты по Тбилиси; `--until` — день после последнего). Токен EvaTeam берётся из
   `haq-ai-concept/get-tickets/.env`, значения не печатаются.
3. Передать в ArtifactData `action=batch` массив `writes` из `jo/batch-001.json`, `002`… (до 50 записей на файл;
   данные лежат в `jo/data/...`, `file_path` в записях относительный, вызывать из каталога сборки).
4. После успешной записи: `scripts/decision-journal-collect mark jo`. Id записей — хэш источника и времени; уже
   отмеченные в `~/.anchor/decision-journal/seen.json` пропускаются, повторный запуск дублей не даёт.
   Если seen.json потерян, выгрузите id из базы и передайте `--known-ids` (JSON-список `collection/doc_id`).

Решение с доски и дублирующий комментарий EvaTeam сливаются в одну запись (комментарий уходит в `outcome`).
Другие источники (чат, окна воркеров, Telegram) пишет агент вручную по примеру выше; claude-mem позже станет
источником кандидатов (этап 2).
