"""Запросы воркеров на нового воркера: хранилище и доставка.

Общий код для `anchor-request-worker` (его зовёт воркер) и `anchor-requests`
(им пользуется оркестратор). Запрос — один JSON-файл в ANCHOR_REQUESTS_DIR
(по умолчанию ~/.anchor/requests): файл переживает сжатие контекста и обрыв
сессии, в отличие от прозы в чате.

Запись атомарна (tmp + os.replace), переходы статуса идут под flock: двойной
`accept` не запустит двух воркеров.
"""
from anchor_settings import getenv
import contextlib
import datetime
import fcntl
import json
import os
import re
import secrets
import subprocess

HOME = os.path.expanduser("~")


def req_dir() -> str:
    d = getenv("ANCHOR_REQUESTS_DIR", os.path.join(HOME, ".anchor", "requests"))
    os.makedirs(d, exist_ok=True)
    return d


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def new_id() -> str:
    return f"rq-{datetime.datetime.now():%y%m%d-%H%M%S}-{secrets.token_hex(2)}"


def path_of(rid: str) -> str:
    if not re.fullmatch(r"rq-[0-9]{6}-[0-9]{6}-[0-9a-f]{4}", rid):
        raise ValueError(f"{rid!r}: не id запроса (rq-ГГММДД-ЧЧММСС-xxxx)")
    return os.path.join(req_dir(), rid + ".json")


def save(req: dict) -> str:
    p = path_of(req["id"])
    tmp = f"{p}.tmp.{os.getpid()}"
    with open(tmp, "w") as f:
        json.dump(req, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, p)
    return p


def load(rid: str) -> dict:
    try:
        with open(path_of(rid)) as f:
            return json.load(f)
    except FileNotFoundError:
        raise ValueError(f"запроса {rid} нет в {req_dir()}")


def all_requests() -> list:
    out = []
    for f in sorted(os.listdir(req_dir())):
        if f.endswith(".json") and f.startswith("rq-") and not f.endswith((".topic.json",)):
            try:
                with open(os.path.join(req_dir(), f)) as fh:
                    out.append(json.load(fh))
            except Exception:
                pass
    return out


def open_requests(orchestrator: str = "") -> list:
    """Открытые запросы; с orchestrator — адресованные ему и без адресата."""
    return [r for r in all_requests() if r.get("status") == "open"
            and (not orchestrator or r.get("orchestrator") in ("", None, orchestrator))]


@contextlib.contextmanager
def locked():
    with open(os.path.join(req_dir(), ".lock"), "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        yield


def close(rid: str, status: str, by: str, **fields) -> dict:
    """open → accepted|rejected под замком. Закрытый запрос не закрывается второй раз."""
    with locked():
        r = load(rid)
        if r.get("status") != "open":
            c = r.get("closed") or {}
            raise ValueError(f"{rid} уже {r.get('status')} ({c.get('by', '?')}, {c.get('at', '?')})")
        r["status"] = status
        r["closed"] = {"by": by, "at": now(), **fields}
        save(r)
        return r


def reopen(rid: str) -> None:
    with locked():
        r = load(rid)
        r["status"] = "open"
        r.pop("closed", None)
        save(r)


# --- herdr ---------------------------------------------------------------------------

def herdr_agents() -> list:
    r = subprocess.run(["herdr", "agent", "list"], capture_output=True, text=True)
    try:
        return json.loads(r.stdout)["result"]["agents"]
    except Exception:
        return []


def self_name() -> str:
    """Имя своей панели в herdr: имя агента, а у безымянного — pane_id."""
    pane = os.environ.get("HERDR_PANE_ID", "")
    for a in herdr_agents():
        if pane and a.get("pane_id") == pane:
            return a.get("name") or pane
    return getenv("ANCHOR_ORCHESTRATOR", "") or pane


def send(target: str, text: str) -> tuple:
    """herdr agent prompt <target> <text>. (ok, ошибка)."""
    try:
        r = subprocess.run(["herdr", "agent", "prompt", target, text],
                           capture_output=True, text=True, timeout=30)
    except Exception as e:
        return False, str(e)
    return r.returncode == 0, (r.stderr or r.stdout).strip()[:300]


def orchestrator_of(tree: str, explicit: str = "") -> str:
    """Кому писать: --to → ANCHOR_PARENT → строка роли в CLAUDE.local.md дерева."""
    if explicit:
        return explicit
    if os.environ.get("ANCHOR_PARENT"):
        return os.environ["ANCHOR_PARENT"]
    try:
        m = re.search(r"Оркестратор — агент herdr «([^»]+)»",
                      open(os.path.join(tree, "CLAUDE.local.md")).read())
        if m:
            return m.group(1)
    except OSError:
        pass
    return ""


def one_line(r: dict) -> str:
    who = (r.get("from") or {}).get("name") or "?"
    reuse = (f" · нужен существующий {r['reuse']} (anchor-requests accept {r['id']} --to {r['reuse']})"
             if r.get("reuse") else "")
    return (f"{r['id']} · {r.get('urgency', 'normal')} · {r.get('kind', 'claude')} · от {who} "
            f"({(r.get('from') or {}).get('anchor', '?')}){reuse}: {(r.get('why') or '')[:100]}")
