"""Версии машинных форматов Anchor и их подъём при чтении.

ЗАЧЕМ (10.12.2026, по уроку «Versioning» модуля Event Sourcing Абдуллина).
Маркер worker-done и тема anchor-queue живут дольше кода, который их пишет:
старые темы лежат в ~/.anchor, маркеры — в деревьях, которые не убраны неделями.
Формат меняется — читатель обязан понимать и старое. Правило автора: у записи
есть номер формата, а старое поднимается до текущего при чтении (апгрейдер),
а не ломает чтение и не правится руками по всем деревьям.

Как менять формат:
  1. поднять MARKER или TOPIC;
  2. дописать шаг в upgrade_marker / upgrade_topic: «было N-1 → стало N»;
  3. положить образец старой версии в tests/fixtures/formats/ — контрактный
     тест читает каждый образец всеми читателями.
Запись новее, чем знает код, — не молчать: значит, плагин отстал.
"""

MARKER = 1   # .anchor/done.json — пишет worker-done
TOPIC = 1    # JSON темы anchor-queue — пишет anchor-formula или оркестратор


class TooNew(ValueError):
    pass


def _version(d: dict, kind: str, current: int) -> int:
    v = d.get("format", 0)
    if not isinstance(v, int) or v < 0:
        raise ValueError(f"{kind}: format={v!r} — не номер версии")
    if v > current:
        raise TooNew(f"{kind} формата {v}, а этот Anchor знает до {current} — обнови плагин")
    return v


def upgrade_marker(d: dict) -> dict:
    """Маркер любой известной версии → текущая. Вход не меняется."""
    d = dict(d)
    v = _version(d, "маркер", MARKER)
    if v < 1:
        # 0 — маркеры до 10.12.2026 без номера. Списки бывали пропущены у
        # «не сделано» без PR; читатели проверяли это каждый по-своему.
        d.setdefault("branches", [])
        d.setdefault("prs", [])
        d.setdefault("gates", "none")
        d.setdefault("risk", "normal")
        d["format"] = 1
    return d


def upgrade_topic(d: dict) -> dict:
    """Тема любой известной версии → текущая. Вход не меняется."""
    d = dict(d)
    v = _version(d, "тема", TOPIC)
    if v < 1:
        # 0 — темы без номера (до 10.12.2026); поля те же, что у версии 1.
        d["format"] = 1
    return d
