# Спецификация: журнал событий и исполняемые сценарии Anchor
Фича: «сделано» значит «все сценарии темы зелёные»
Фича: история темы читается из журналов трекера, а не из памяти
Фича: старые машинные файлы читаются новым кодом

## красный сценарий не сдаётся
Дано: в дереве темы .anchor/specs.md, один сценарий красный
Когда: воркер зовёт worker-done «сделано»
Тогда: отказ до push, маркера нет, красный сценарий назван
Проверка: python3 -m unittest -q tests.test_delivery.DeliveryTests.test_red_specs_block_done_before_push

## сдача оставляет причину, счёт сценариев, историю маркеров и следы
Дано: все сценарии зелёные
Когда: worker-done --why «…», затем повторная сдача
Тогда: в якоре «Почему» и отчёт сценариев, в маркере format/why/specs
И: прежний маркер — строкой в .anchor/done.history.jsonl
И: в трекере следы commit и handoff
Проверка: python3 -m unittest -q tests.test_delivery.DeliveryTests.test_green_specs_why_history_format_and_provenance

## пропавший сценарий назван для приёмки
Дано: сценарий был в базе
Когда: его удалили из .anchor/specs.md
Тогда: anchor-specs check --base называет его
Проверка: python3 -m unittest -q tests.test_anchor_specs_formats.SpecsTest.test_removed_scenarios_are_named

## история темы по времени
Дано: у задачи след handoff и гейт ожидания
Когда: anchor-beads trail <задача>
Тогда: видны и след (один раз, повтор не дублирует), и метка waits
Проверка: python3 -m unittest -q tests.test_anchor_beads.BeadsTest.test_record_and_trail

## журнал пишется без правки config.yaml трекера
Дано: events-journal в config.yaml выключен
Когда: Anchor меняет трекер
Тогда: изменение есть в bd events, config.yaml не тронут
Проверка: python3 -m unittest -q tests.test_anchor_beads.BeadsTest.test_journal_written_without_config

## старые маркеры и темы читаются, новее плагина — громкий отказ
Дано: образцы форматов в tests/fixtures/formats
Когда: их читают anchor-queue и anchor-status
Тогда: все поднимаются до текущей версии; запись новее — «обнови плагин»
Проверка: python3 -m unittest -q tests.test_anchor_specs_formats.FormatsTest

## формула начинает с красного сценария
Дано: формула bugfix
Когда: anchor-formula apply
Тогда: первый готовый шаг — «Воспроизвести … падающим сценарием», в теме format 1
Проверка: python3 -m unittest -q tests.test_anchor_formula.FormulaTest.test_apply_pours_molecule_and_topic

## Обновление подписи вкладки сохраняет имя пространства Herdr
Дано: у воркера есть пространство с именем роли и вкладка темы
Когда: очередь подписывает вкладку после запуска
Тогда: вкладка получает тикет, pane_id и суть, а имя пространства сохраняется
Проверка: python3 -m unittest -q tests.test_worker_requests.QueueLabelTests.test_label_panel_preserves_workspace_and_writes_tab_marker

## техлид получает свою ментальность, воркер — нет
Дано: основное дерево и worktree темы того же репозитория
Когда: стартует сессия
Тогда: в основном дереве хук печатает ментальность техлида, в дереве темы — нет
Проверка: python3 -m unittest -q tests.test_mindsets.Hook

## постоянный воркер получает ментальность роли в CLAUDE.local.md
Дано: тема с полем mindset=reviewer
Когда: очередь пишет роль воркера
Тогда: текст ментальности ревьюера лежит в CLAUDE.local.md; проектный файл важнее общего; неизвестная роль — отказ
Проверка: python3 -m unittest -q tests.test_mindsets.Queue

## уже запущенный воркер получает ментальность без перезапуска
Дано: дерево живого воркера с CLAUDE.local.md от очереди
Когда: техлид зовёт anchor-queue mindset reviewer <дерево>
Тогда: блок ментальности дописан к роли; повторный вызов заменяет блок, а не дублирует; дерево без файла роли — отказ
Проверка: python3 -m unittest -q tests.test_mindsets.LiveWorker

## новый ответ требует подтверждения от каждого дерева
Дано: два воркера ждут одного решения и почта может повторить доставку после сбоя
Когда: оба обработали ответ и владелец изменил решение
Тогда: повторная доставка одной версии не дублирует письмо, старая версия не закрывает новую
Проверка: python3 -m unittest -q tests.test_decisions.Decisions.test_fanout_retry_after_read_and_revised_answer

## поздний вопрос получает уже принятый ответ
Дано: вопрос по тикету и ключу решён, и первый воркер подтвердил ответ
Когда: другой воркер задаёт тот же вопрос, с id доски или без него
Тогда: нового вопроса нет, воркер получает действующий ответ письмом и подтверждает его
Проверка: python3 -m unittest -q tests.test_decisions.Decisions.test_late_asker_joins_resolved_question

## постоянный воркер-маркетолог получает общую роль из навыка
Дано: тема с полем mindset=marketer и без проектной ментальности маркетолога
Когда: очередь пишет роль воркера
Тогда: в CLAUDE.local.md лежит ментальность маркетолога с запретом публиковать и тратить без «да» владельца и путь к справочнику marketing.md; справочник покрывает подчинение, бриф, направления, метрики и сдачу
Проверка: python3 -m unittest -q tests.test_mindsets.Queue.test_marketer_general_role_written_with_its_limits tests.test_mindsets.MarketerReference

## постоянный воркер-продажник получает общую роль из навыка
Дано: тема с полем mindset=sales и без проектной ментальности продажника
Когда: очередь пишет роль воркера
Тогда: в CLAUDE.local.md лежит ментальность продажника с запретом писать клиенту, отправлять КП и договор, давать скидку, подписывать и выставлять счёт без «да» владельца и путь к справочнику sales.md; справочник покрывает подчинение, бриф, направления, метрики и сдачу, а правило о заявке одно в sales.md, marketing.md и roles.md
Проверка: python3 -m unittest -q tests.test_mindsets.Queue.test_sales_general_role_written_with_its_limits tests.test_mindsets.SalesReference
