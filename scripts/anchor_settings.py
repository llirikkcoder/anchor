"""Shared Anchor settings: environment > project TOML > global TOML > caller default.

Importing this module does not inspect or change the machine. Source discovery
uses AST/literal parsing, never imports the scripts being inspected.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parent.parent
READ_ONLY = {'ANCHOR_PARENT', 'ANCHOR_KIND', 'ANCHOR_BRANCH_TAIL', 'ANCHOR_LINK_BIN', 'ANCHOR_STABLE_SCRIPTS',
             'ANCHOR_MAIL_DIR'}
ALIASES = {'ANCHOR_MAX': 'max_workers', 'ANCHOR_POLL': 'queue_poll_seconds', 'ANCHOR_STALE': 'stale_minutes'}
SENSITIVE = re.compile(r'TOKEN|KEY|SECRET|PASS', re.I)
MASK = '***'

# These defaults belong to the policy itself; numeric/path defaults remain at their callers.
POLICIES = {
    'close_confirm': ('auto', ('auto','ask'), 'Закрытие панели после main, применения, чистого дерева и завершённой приёмки'),
    'worktree_cleanup': ('auto', ('auto','ask','keep'), 'Уборка дерева после завершения темы'),
    'worker_merge': ('auto', ('auto','orchestrator','ask'), 'Кто сводит обычную готовую тему; ограничения проекта сохраняются'),
    'review_verdict_action': ('merge', ('merge','ask'), 'Действие после положительного ревью без блокеров'),
    'review_request_policy': ('pr', ('pr','never'), 'Открывать PR при сдаче или сдавать только ветку'),
    'telegram_escalation': (True, None, 'Дублировать неотвеченный вопрос в Telegram'),
    'telegram_delay_seconds': (1200, None, 'Через сколько секунд эскалировать вопрос'),
    'worker_ping_interval_seconds': (600, None, 'Интервал сообщения ждущего воркера оркестратору'),
    'sweep_interval_seconds': (600, None, 'Интервал полного обхода оркестратора'),
    'max_fix_rounds': (2, None, 'Предел попыток починки перед пересмотром постановки'),
    'max_review_rounds': (2, None, 'Предел возвратов на доработку перед пересмотром постановки'),
    'main_push_policy': ('release_batch', ('release_batch','each_merge'), 'Push main с релизом или после каждого слияния; в GitLab с ci.skip'),
}
INTERACTIVE = (*tuple(k for k in POLICIES if k != 'main_push_policy'), 'max_workers')
DESCRIPTIONS = {
    'ANCHOR_PARENT': 'Родитель сессии, записываемый в маркер сдачи',
    'ANCHOR_KIND': 'Метка вида воркера в телеметрии',
    'ANCHOR_BRANCH_TAIL': 'Вычисленный хуком хвост имени ветки',
    'ANCHOR_ORCHESTRATOR': 'Имя оркестратора в herdr',
    'ANCHOR_LINK_BIN': 'Значение 0 — хук старта не заводит ссылки команд плагина в ~/.local/bin',
    'ANCHOR_STABLE_SCRIPTS': 'Каталог scripts плагина, на который хук ставит ссылки в ~/.local/bin',
    'ANCHOR_MAX': 'Максимум одновременно работающих воркеров',
    'ANCHOR_POLL': 'Пауза проверки свободного места в очереди, секунды',
    'ANCHOR_STALE': 'Возраст отметки, после которого воркер считается молчащим, минуты',
    'ANCHOR_WORKER_PREFIX': 'Префикс имён воркеров в herdr',
    'ANCHOR_CLAUDE_MEM': 'Значение 0 — очередь не включает claude-mem в новых деревьях Claude-воркеров (HAQ выключен всегда)',
    'ANCHOR_WORKER_MODEL': 'Модель Claude-воркера; пусто — настройка CLI',
    'ANCHOR_WORKER_ADVISOR': 'Модель советника Claude; пусто — выключен',
    'ANCHOR_CODEX_MODEL': 'Модель Codex; пусто — конфигурация Codex',
    'ANCHOR_CODEX_EFFORT': 'Глубина рассуждения Codex; пусто — конфигурация Codex',
    'ANCHOR_AGY_MODEL': 'Модель agy; пусто — настройка agy',
    'ANCHOR_AGY_EFFORT': 'Глубина рассуждения agy; пусто — настройка agy',
    'ANCHOR_AGY_COLOR_SCHEME': 'Схема цветов agy',
    'ANCHOR_GUARD': 'Путь к ограде, выбираемый при запуске воркера',
    'ANCHOR_QUEUE_DIR': 'Каталог очереди тем',
    'ANCHOR_MAIL_DIR': 'Каталог почтовых ящиков anchor-mail; читает и хук на sh, поэтому только из окружения',
    'ANCHOR_QUEUE_BIN': 'Исполняемый файл очереди, куда anchor-requests ставит принятые темы',
    'ANCHOR_REQUESTS_DIR': 'Каталог запросов воркеров на нового воркера',
    'ANCHOR_HEAVY': 'Исполняемый файл очереди тяжёлых команд',
    'ANCHOR_MERGE_LOCK': 'Файл блокировки последовательного сведения',
    'ANCHOR_MERGE_LOGS': 'Каталог журналов сведения',
    'ANCHOR_METRICS_FILE': 'Файл телеметрии запусков воркеров',
    'ANCHOR_NO_MR': 'Значение 1 отключает проверку открытых PR/MR в конце обхода',
    'ANCHOR_KEEP': 'Постоянные роли: ветки или деревья через запятую',
    'ANCHOR_TG_ENV': 'Путь к файлу токена Telegram; содержимое не показывается',
    'ANCHOR_TICKET_RE': 'Шаблон кода тикета для сводки статуса',
    'ANCHOR_TICKET_STATUS_CMD': 'Команда чтения статуса тикета; обзор её не исполняет',
    'ANCHOR_CODE_RE': 'Шаблон кода тикета в коммитах доставки',
    'ANCHOR_DEPLOY_TAG_GLOB': 'Шаблон тегов выкатки для anchor-ticket (по умолчанию yc-2*)',
    'ANCHOR_BASH_PITFALLS': 'Режим проверки shell-команд: count или block',
}


class SettingsError(ValueError):
    pass


def project_root(path=None):
    here = Path(path or Path.cwd()).expanduser().resolve()
    for parent in (here, *here.parents):
        if (parent/'.git').exists():
            return parent
    return None


def key_of(name):
    return ALIASES.get(name, name.removeprefix('ANCHOR_').lower())


def env_of(key):
    return next((name for name,value in ALIASES.items() if value == key), 'ANCHOR_'+key.upper())


def env_text(value):
    return ('1' if value else '0') if isinstance(value,bool) else str(value)


def _literal(node, names):
    """Deliberately small evaluator for defaults, without eval or source execution."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name) and node.id in names:
        return names[node.id]
    if isinstance(node, ast.Call):
        fn = ast.unparse(node.func)
        args = [_literal(a,names) for a in node.args]
        functions = {'os.path.join': os.path.join, 'os.path.dirname': os.path.dirname,
                     'os.path.realpath': os.path.realpath, 'os.path.expanduser': os.path.expanduser,
                     'str': str, 'int': int, 'float': float}
        if fn in functions:
            return functions[fn](*args)
    raise ValueError('nonliteral default')


@dataclass
class Spec:
    key: str
    env: str
    default: object = None
    description: str = ''
    choices: tuple | None = None
    readonly: bool = False
    readers: list = field(default_factory=list)
    defaults: list = field(default_factory=list)
    file_supported: bool = False


def discover(root=ROOT):
    """Discover actual environment reads, including Python embedded in shell scripts."""
    root = Path(root)
    specs = {}
    def record(name, value, expression, reader, connected=False):
        key=key_of(name)
        spec=specs.setdefault(key,Spec(key,name,value,DESCRIPTIONS.get(name,'Настройка '+key.replace('_',' ')),readonly=True))
        if connected and name not in READ_ONLY:
            spec.file_supported=True
            spec.readonly=False
        if reader not in spec.readers:
            spec.readers.append(reader)
        row={'reader':reader,'expression':expression,'value':value}
        if value is not None:
            spec.defaults[:]=[d for d in spec.defaults if d['reader']!=reader or d['value'] is not None]
        known=any(d['reader']==reader and d['value'] is not None for d in spec.defaults)
        if row not in spec.defaults and (value is not None or not known):
            spec.defaults.append(row)
        if spec.default is None and value is not None:
            spec.default=value
    for folder in ('scripts','hooks'):
        for path in sorted((root/folder).glob('*')):
            if not path.is_file() or path.name in ('anchor_settings.py','anchor-settings'):
                continue
            try:
                source=path.read_text()
            except UnicodeError:
                continue
            rel=path.relative_to(root).as_posix()
            chunks=[(source,0)]
            try:
                ast.parse(source)
            except SyntaxError:
                chunks=[]
                for match in re.finditer(r"<<['\"]?(\w+)['\"]?[^\n]*\n(.*?)^\1\s*$",source,re.M|re.S):
                    chunks.append((match[2],source[:match.start(2)].count('\n')))
            for text,offset in chunks:
                try:
                    tree=ast.parse(text)
                except SyntaxError:
                    continue
                names={'HOME':str(Path.home()),'HERE':str(path.parent),'__file__':str(path)}
                for node in tree.body:
                    if isinstance(node,ast.Assign):
                        try:
                            value=_literal(node.value,names)
                            for target in node.targets:
                                if isinstance(target,ast.Name): names[target.id]=value
                        except (ValueError,TypeError):
                            pass
                parents={child:node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
                for node in ast.walk(tree):
                    if isinstance(node,ast.Call) and node.args:
                        fn=ast.unparse(node.func)
                        if not (fn.endswith(('.get','.getenv')) or fn=='getenv'):
                            continue
                        name=node.args[0]
                        if not isinstance(name,ast.Constant) or not isinstance(name.value,str) or not re.fullmatch(r'ANCHOR_[A-Z0-9_]+',name.value):
                            continue
                        default=node.args[1] if len(node.args)>1 else ast.Constant(None)
                        parent=parents.get(node)
                        if len(node.args)<2 and isinstance(parent,ast.BoolOp) and isinstance(parent.op,ast.Or) and parent.values[0] is node:
                            default=parent.values[-1]
                        try: value=_literal(default,names)
                        except (ValueError,TypeError): value=None
                        record(name.value,value,ast.unparse(default),f'{rel}:{node.lineno+offset}',connected=fn=='getenv')
                    if isinstance(node,ast.Subscript) and isinstance(node.ctx,ast.Load) and isinstance(node.slice,ast.Constant):
                        name=node.slice.value
                        if isinstance(name,str) and re.fullmatch(r'ANCHOR_[A-Z0-9_]+',name):
                            record(name,None,'контекст запуска',f'{rel}:{node.lineno+offset}')
            for match in re.finditer(r'\$\{(ANCHOR_[A-Z0-9_]+)(?::-(.*?))?\}',source):
                value=match[2]
                if value is not None:
                    value=value.replace('$HOME',str(Path.home())).replace('$here_dir',str(path.parent))
                record(match[1],value,match[2] or 'не задано',f'{rel}:{source[:match.start()].count(chr(10))+1}')
            for match in re.finditer(r'--env\s+[\"\']?(ANCHOR_[A-Z0-9_]+)[\"\']?\s+--default\s+\"([^\"]*)\"',source):
                value=match[2].replace('$HOME',str(Path.home())).replace('$here_dir',str(path.parent))
                record(match[1],value,match[2],f'{rel}:{source[:match.start()].count(chr(10))+1}',connected=True)
            # --env in shell readers and the hook's inline Python -c body.
            for match in re.finditer(r'(?:--env\s+["\']?|(?:os\.environ|e)\[["\'])(ANCHOR_[A-Z0-9_]+)',source):
                record(match[1],None,'не задано',f'{rel}:{source[:match.start()].count(chr(10))+1}')
    for key,(default,choices,description) in POLICIES.items():
        readers=[]
        for folder in ('scripts','hooks','skills/anchor','commands'):
            for path in (root/folder).glob('*'):
                if path.is_file() and path.name not in ('anchor_settings.py','anchor-settings'):
                    try: text=path.read_text()
                    except UnicodeError: continue
                    for i,line in enumerate(text.splitlines(),1):
                        if re.search(r'\b'+re.escape(key)+r'\b',line):
                            readers.append(f'{path.relative_to(root)}:{i}')
        if readers:
            specs[key]=Spec(key,env_of(key),default,description,choices,readers=readers,file_supported=True,
                            defaults=[{'reader':'scripts/anchor_settings.py:POLICIES','expression':repr(default),'value':default}])
    return specs


def _coerce(key,value,default=None):
    if key in POLICIES:
        default,choices,_=POLICIES[key]
        if choices:
            if not isinstance(value,str) or value not in choices:
                raise SettingsError(f'{key}: ожидается '+', '.join(choices))
            return value
        if isinstance(default,bool):
            if isinstance(value,bool):return value
            if isinstance(value,str) and value.lower() in ('true','false','1','0'):
                return value.lower() in ('true','1')
            raise SettingsError(f'{key}: ожидается true или false')
        if isinstance(value,bool):raise SettingsError(f'{key}: ожидается целое число')
        try: number=int(value)
        except (ValueError,TypeError):raise SettingsError(f'{key}: ожидается целое число') from None
        if str(number)!=str(value) or number < (0 if key=='telegram_delay_seconds' else 1):
            raise SettingsError(f'{key}: недопустимый интервал или предел')
        return number
    if key in ('max_workers','queue_poll_seconds','stale_minutes'):
        if isinstance(value,bool):raise SettingsError(f'{key}: ожидается положительное число')
        try:number=int(value) if key=='max_workers' else float(value)
        except (ValueError,TypeError):raise SettingsError(f'{key}: ожидается положительное число') from None
        if not math.isfinite(number) or number<=0 or (key=='max_workers' and str(number)!=str(value)):
            raise SettingsError(f'{key}: ожидается положительное число')
        return number
    if isinstance(value,bool):value='1' if value else '0'
    if not isinstance(value,(str,int,float)) or (isinstance(value,float) and not math.isfinite(value)):
        raise SettingsError(f'{key}: ожидается строка или число')
    value=str(value)
    if key=='no_mr' and value not in ('','0','1'):
        raise SettingsError('no_mr: ожидается 0 или 1')
    if key=='bash_pitfalls' and value not in ('count','block'):
        raise SettingsError('bash_pitfalls: ожидается count или block')
    if key in ('code_re','ticket_re') and value:
        try:re.compile(value)
        except re.error:raise SettingsError(f'{key}: неверное регулярное выражение') from None
    return value


@lru_cache(maxsize=32)
def _read(path,mtime,size):
    try: doc=tomllib.loads(Path(path).read_text())
    except (OSError,tomllib.TOMLDecodeError):
        raise SettingsError(f'{path}: файл настроек недоступен или содержит неверный TOML') from None
    values=doc.get('anchor',{})
    if not isinstance(values,dict):raise SettingsError(f'{path}: [anchor] должен быть таблицей')
    specs=discover()
    result={}
    for raw,value in values.items():
        key=key_of(raw) if raw.startswith('ANCHOR_') else raw
        if key not in specs:raise SettingsError(f'{path}: неподключённый ключ {raw}')
        if specs[key].readonly:raise SettingsError(f'{path}: {raw} — только окружение/контекст, файлового читателя нет')
        if key in result:raise SettingsError(f'{path}: ключ {key} задан дважды через псевдонимы')
        result[key]=_coerce(key,value,specs[key].default)
    return result


class Settings:
    def __init__(self,project=None,home=None):
        self.project=project_root(project)
        self.home=Path(home or Path.home())
        self.paths=[('global',self.home/'.anchor/settings')]
        if self.project:self.paths.append(('project',self.project/'.anchor/settings'))

    def lookup(self,key,default=None):
        name=env_of(key)
        found=_coerce(key,default) if default is not None else None;source='code'
        for scope,path in self.paths:
            if not path.exists():continue
            stat=path.stat()
            values=_read(str(path),stat.st_mtime_ns,stat.st_size)
            if key in values:found=values[key];source=scope
        if name in os.environ:
            return _coerce(key,os.environ[name],default),'environment'
        return found,source

    def get(self,key,default=None):
        if key in POLICIES:default=POLICIES[key][0]
        return self.lookup(key,default)[0]

    def set(self,assignments,scope='project'):
        specs=discover();updates={}
        for raw,value in assignments.items():
            key=key_of(raw) if raw.startswith('ANCHOR_') else raw
            if key not in specs:raise SettingsError(f'Неизвестный или неподключённый ключ {raw}')
            if specs[key].readonly:raise SettingsError(f'{raw}: только окружение/контекст, запись запрещена')
            updates[key]=_coerce(key,value,specs[key].default)
        target=dict(self.paths).get(scope)
        if target is None:raise SettingsError('Проектная запись требует Git-дерева; выбери --scope global')
        original=target.read_text() if target.exists() else ''
        if target.exists():
            stat=target.stat();_read(str(target),stat.st_mtime_ns,stat.st_size)
        # Rewrite only the dedicated [anchor] section; preserve other sections verbatim.
        match=re.search(r'^\s*\[anchor\]\s*(?:#.*)?$',original,re.M)
        values={}
        if match:
            start=match.start();next_section=re.search(r'^\s*\[',original[match.end():],re.M)
            end=match.end()+next_section.start() if next_section else len(original)
            values=tomllib.loads(original).get('anchor',{})
        else:start=end=len(original)
        for key,value in updates.items():
            values.pop(env_of(key),None);values[key]=value
        def literal(value):
            if isinstance(value,bool):return 'true' if value else 'false'
            return json.dumps(value,ensure_ascii=False)
        block='[anchor]\n'+''.join(f'{key} = {literal(value)}\n' for key,value in sorted(values.items()))+'\n'
        content=original[:start]+('\n' if not match and original and not original.endswith('\n\n') else '')+block+original[end:]
        tomllib.loads(content)
        target.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile('w',dir=target.parent,prefix='.settings-',delete=False) as stream:
            temporary=Path(stream.name);stream.write(content)
        try:
            temporary.chmod(0o600);temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        _read.cache_clear()
        return target,updates


def getenv(name,default=None,project=None):
    # Runtime identity never comes from a persistent preference file.
    if name in READ_ONLY:return os.environ.get(name,default)
    value=Settings(project).get(key_of(name),default)
    return None if value is None else env_text(value)


def policy(key,project=None):
    if key not in POLICIES:raise SettingsError(f'Неизвестная политика {key}')
    return Settings(project).get(key)


def masked(name,value):
    return MASK if value is not None and SENSITIVE.search(name) else value
