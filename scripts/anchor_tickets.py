"""
Общее для команд по тикетам (anchor-deployed, anchor-ticket): шаблон кода,
код в заголовке коммита, живые агенты herdr и панель тикета среди них.
Только читает.
"""

from anchor_settings import getenv
import json, os, re, subprocess


def code_pattern():
    """Шаблон кода тикета; ANCHOR_CODE_RE, по умолчанию «AS-2791»."""
    return re.compile(getenv("ANCHOR_CODE_RE", r"\b[A-Z][A-Z0-9]+-[0-9]+\b"))


def subject_code(subj, code_re=None):
    """Код тикета в начале заголовка коммита («AS-2791: …», «[AS-2787] …») или None.

    Только начало заголовка: в теле и середине — упоминания соседей, номера
    тестов, годы (03.12: шум AUD-06, HAQ-2026)."""
    code_re = code_re or code_pattern()
    m = re.match(r"\s*(?:\[?(?:Merge branch '|feature/|fix/)?)?(" + code_re.pattern.strip("\\b") + r")", subj)
    return m.group(1) if m else None


def code_rx(code):
    """Код как отдельное слово в имени (ветки, дерева, агента); AS-27 не цепляет AS-2741."""
    prefix, _, num = code.partition("-")
    return re.compile(r"(?<![a-z0-9])" + re.escape(prefix.lower()) + r"-?" + re.escape(num) + r"(?!\d)")


def live_agents():
    """Агенты herdr или None, если herdr не ответил (тогда «панель ?»)."""
    try:
        p = subprocess.run(["herdr", "agent", "list"], capture_output=True, text=True, timeout=20)
        return json.loads(p.stdout or "{}").get("result", {}).get("agents", []) if p.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def pane_hits(code, agents):
    """Агенты тикета: каталог дерева или имя агента с кодом."""
    rx = code_rx(code)
    hits = []
    for a in agents:
        where = [os.path.basename((a.get("cwd") or "").rstrip("/")).lower(), (a.get("name") or "").lower()]
        if any(rx.search(w) for w in where):
            hits.append(a)
    return hits


def panes_for(code, agents):
    return ", ".join(f"{a.get('pane_id')} {a.get('name') or '-'} ({a.get('agent_status')})"
                     for a in pane_hits(code, agents)) or "панели нет"
