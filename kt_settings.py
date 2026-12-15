"""Old site: workspace API. Pilot: private KT subscription OR explicitly authorized site API."""
import asyncio
import ctypes
import hashlib
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from functools import lru_cache
from typing import Literal
from uuid import UUID, uuid4
from urllib.parse import urlsplit

from fastapi import Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from starlette.concurrency import run_in_threadpool

import planner

LOOPBACK = ('127.0.0.1', 'localhost')


class Settings(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, hide_input_in_errors=True)
    enabled: bool
    base_url: str = Field(max_length=512)
    model: str = Field(max_length=160)
    api_key: SecretStr | None = None
    no_key: bool = False


def setup(db):
    db.execute('''CREATE TABLE IF NOT EXISTS kt_settings(
        space TEXT PRIMARY KEY, enabled INTEGER NOT NULL, base_url TEXT NOT NULL,
        model TEXT NOT NULL, secret BLOB NOT NULL)''')


    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pilot_user'").fetchone():
        db.execute('''CREATE TABLE IF NOT EXISTS pilot_kt(
            space TEXT PRIMARY KEY, enabled INTEGER NOT NULL, source TEXT NOT NULL,
            share INTEGER NOT NULL, secret BLOB NOT NULL,
            CHECK ((source='installed' AND share=0 AND length(secret)=0) OR
                   (source='site' AND length(secret)>0)))''')
        # Keep pilot_kt's five-column format, including for pre-upgrade databases.
        db.execute('''CREATE TABLE IF NOT EXISTS pilot_kt_revision(
            space TEXT PRIMARY KEY, revision TEXT NOT NULL)''')


def enabled(db, sid, hub=None):
    if hub and hub.PILOT:
        return _access(db, sid, hub) is not None
    return bool(db.execute('SELECT 1 FROM kt_settings WHERE space=? AND enabled=1', (sid,)).fetchone())


def _row(db, sid):
    return db.execute('SELECT * FROM kt_settings WHERE space=?', (sid,)).fetchone()


def _public(row):
    return dict(enabled=bool(row and row['enabled']), configured=bool(row), has_key=bool(row and row['secret']),
                base_url=row['base_url'] if row else '', model=row['model'] if row else '')


def _dpapi(sid, url, value, decrypt=False):
    # Current Windows user, no prompts, extra entropy binds the blob to this endpoint and space.
    class Blob(ctypes.Structure):
        _fields_ = [('size', ctypes.c_uint32), ('data', ctypes.c_void_p)]

    def blob(raw):
        return Blob(len(raw), ctypes.cast(ctypes.create_string_buffer(raw), ctypes.c_void_p))

    try:
        api = ctypes.windll.crypt32
        fn = api.CryptUnprotectData if decrypt else api.CryptProtectData
        out = Blob()
        if not fn(ctypes.byref(blob(value)), None, ctypes.byref(blob(f'jjry:{sid}:{url}'.encode())),
                  None, None, 1, ctypes.byref(out)):
            raise ValueError
        try:
            return ctypes.string_at(out.data, out.size)
        finally:
            ctypes.memset(out.data, 0, out.size)
            ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(out.data))
    except (AttributeError, OSError, ValueError):
        raise HTTPException(503, '无法使用当前 Windows 用户保护的密钥，请重新填写。') from None


def _endpoint(value):
    url = value.strip().rstrip('/')
    err = HTTPException(422, '请填公网 HTTPS 基础地址（如 https://api.example.com/v1），或本机 http://127.0.0.1:端口/v1。')
    if not re.fullmatch(r'https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~-]+)*', url):
        raise err
    parts = urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        raise err from None
    host = parts.hostname
    if port == 0 or set(parts.path.split('/')) & {'.', '..'} or parts.path.endswith('/chat/completions'):
        raise err
    if host in LOOPBACK:
        if not port or port < 1024 or port in (8782, 8793):
            raise err
    else:
        if parts.scheme != 'https' or '.' not in host or host.endswith(('.local', '.localhost', '.internal')):
            raise err
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            if not re.fullmatch(r'(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]*', host):
                raise err
        else:
            if not ip.is_global or ip.is_multicast:
                raise err
    return url


def _candidate(form, sid, old):
    url, model = _endpoint(form.base_url), form.model.strip()
    if not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_./:@+-]*', model):
        raise HTTPException(422, '请填写服务提供的模型 ID。')
    key = form.api_key.get_secret_value().strip() if form.api_key else ''
    if form.no_key:
        if urlsplit(url).hostname not in LOOPBACK or key:
            raise HTTPException(422, '免密仅限本机回环地址，且密钥须留空。')
        return url, model, None
    if not key:
        if not old or url != old['base_url'] or not old['secret']:
            raise HTTPException(422, '请填写 API 密钥，或为本机服务勾选免密。')
        key = _dpapi(sid, url, old['secret'], True).decode('ascii')
    if not re.fullmatch(r'[!-~]{1,4096}', key) or key in url or key in model:
        raise HTTPException(422, '密钥格式无效，或填写在了公开字段中。')
    return url, model, key


INSTALLED = 'oc-go/deepseek'
OUTPUT_TOKENS = 4096
READ_TIMEOUT = 60
WORKER_TIMEOUT = 90
SITE_URL = 'https://api.deepseek.com'
# https://api-docs.deepseek.com/quick_start/pricing (use the current Flash ID, not its retired alias)
SITE_MODEL = 'deepseek-flash'
TESTS_PER_DAY = 3
PLANS_PER_HOUR = 20


class HostedSettings(BaseModel):
    model_config = Settings.model_config
    enabled: bool
    source: Literal['installed', 'site']
    share: bool = False
    api_key: SecretStr | None = None


class Probe(BaseModel):
    model_config = Settings.model_config
    consent: bool
    key: str = Field(max_length=36)


def _hosted(db, owner):
    row = db.execute('SELECT * FROM pilot_kt WHERE space=?', (owner,)).fetchone()
    return row or dict(space=owner, enabled=True, source='installed', share=False, secret=b'')


def _status(row):
    return dict(enabled=bool(row['enabled']), source=row['source'], share=bool(row['share']),
                model=INSTALLED if row['source'] == 'installed' else SITE_MODEL, has_key=bool(row['secret']))


def _access(db, sid, hub):
    # A workspace owner is NOT the host. Never infer subscription rights from a shared flag.
    user = hub.site_auth.user(db, sid)
    admins = db.execute('''SELECT space FROM pilot_user JOIN space ON space.id=pilot_user.space
                           WHERE admin=1 AND revoked=0 LIMIT 2''').fetchall()
    if len(admins) != 1:
        return None
    owner = admins[0]['space']
    row = _hosted(db, owner)
    if not row['enabled']:
        return None
    if user['admin'] and sid == owner:
        return row
    if row['source'] == 'site' and row['share'] and row['secret']:
        return row
    return None


def _route(db, sid, row):
    if row is None:
        return None
    revision = db.execute('SELECT revision FROM pilot_kt_revision WHERE space=?', (row['space'],)).fetchone()
    target = (INSTALLED, OC_ENDPOINT) if row['source'] == 'installed' else (SITE_MODEL, SITE_URL)
    # Neither credentials nor their fingerprints participate. Scope to the viewing workspace.
    data = [sid, row['space'], row['source'], target, revision[0] if revision else 'initial']
    return dict(source=row['source'], id=hashlib.sha256(json.dumps(data).encode()).hexdigest()[:32])


def route(db, sid, hub):
    return _route(db, sid, _access(db, sid, hub))


def require_route(current, expected):
    if not current or current != expected:
        raise HTTPException(412, '规划目标已变更或不可用，未发送、未扣点。请刷新目标并重新确认。')


def _save_hosted(db, owner, form):
    secret = b''
    if form.source == 'installed':
        if form.share or form.api_key:
            raise HTTPException(422, '已安装的 KT 授权仅限站主本人，不接受密钥或共享。')
    else:
        old = _hosted(db, owner)
        key = form.api_key.get_secret_value().strip() if form.api_key else ''
        if key:
            if not re.fullmatch(r'[!-~]{1,4096}', key) or key in SITE_URL or key in SITE_MODEL:
                raise HTTPException(422, '站点 API 密钥格式无效。')
            secret = _dpapi(owner, SITE_URL, key.encode('ascii'))
        elif old['source'] == 'site' and old['secret']:
            secret = old['secret']
        else:
            raise HTTPException(422, '请提供已获授权的站点 API 密钥。')
    db.execute('INSERT OR REPLACE INTO pilot_kt(space,enabled,source,share,secret) VALUES(?,?,?,?,?)',
               (owner, form.enabled, form.source, form.share, secret))
    db.execute('INSERT OR REPLACE INTO pilot_kt_revision(space,revision) VALUES(?,?)', (owner, uuid4().hex))
    return _status(_hosted(db, owner))


@contextmanager
def billing(hub, sid, key, *, test=False, route=None):
    """Reserve once. Successful delivery and payment commit together in the caller's tx."""
    try:
        key = str(UUID(str(key)))
    except ValueError:
        raise HTTPException(422, '需要本次确认的请求号。') from None
    action = 'deepseek_test' if test else 'deepseek'
    with hub.tx() as db:
        row = _access(db, sid, hub)
        if route is not None:
            require_route(_route(db, sid, row), route)
        if row is None or (test and sid != row['space']):
            raise HTTPException(403, '未授权使用托管规划。')
        hub.wallet.reserve(db, sid, action, key, 1)
        # Admissions remain in the ledger even after a failed/unknown settlement or restart.
        window, budget = (86400, TESTS_PER_DAY) if test else (3600, PLANS_PER_HOUR)
        attempts = db.execute('''SELECT count(*) FROM wallet_event WHERE space=? AND action=?
                                 AND result='held' AND at>?''', (sid, action, int(time.time()) - window))
        if attempts.fetchone()[0] > budget:
            raise HTTPException(429, f'连接测试每 24 小时最多 {budget} 次。' if test else
                                f'托管规划每小时最多 {budget} 次，包含失败请求。')

    settled = False

    def settle(db, delivered=True):
        nonlocal settled
        hub.wallet.finish(db, sid, action, key, int(delivered and not test), 'success' if delivered else 'no_plan')
        settled = True

    try:
        yield settle
        if not settled:
            raise RuntimeError('missing KT delivery settlement')
    except BaseException:
        # Also covers cancellation and rollback after the caller ran settle(db).
        with hub.tx() as db:
            hub.wallet.finish(db, sid, action, key, 0, 'failed')
        raise


def _install_hosted(app, hub):
    @app.get('/kt/settings')
    def status(authorization: str = Header('')):
        with hub.tx(write=False) as db:
            owner = hub.site_auth.require_admin(db, authorization)
            return _status(_hosted(db, owner['id']))

    @app.post('/kt/settings')
    def save(form: HostedSettings, authorization: str = Header('')):
        # The same slot spans draft admission, provider dispatch and delivery. Never
        # queue a settings change behind a request or wait while holding SQLite.
        with hub.tx(write=False) as db:
            hub.site_auth.require_admin(db, authorization)
        if not hub.KT_SLOT.acquire(False):
            raise HTTPException(429, 'KT 正忙，设置未修改，请稍后重试。')
        try:
            with hub.tx() as db:
                owner = hub.site_auth.require_admin(db, authorization)
                return _save_hosted(db, owner['id'], form)
        finally:
            hub.KT_SLOT.release()

    @app.delete('/kt/settings')
    def clear(authorization: str = Header('')):
        return save(HostedSettings(source='installed', enabled=False), authorization)

    @app.post('/kt/settings/test')
    async def probe(form: Probe, authorization: str = Header('')):
        with hub.tx(write=False) as db:
            sid = hub.site_auth.require_admin(db, authorization)['id']
        if not form.consent:
            raise HTTPException(403, '请确认本次连接测试。')
        if not hub.KT_SLOT.acquire(False):
            raise HTTPException(429, 'KT 正忙。')
        try:
            hub.rate_limit(sid, 'kt')
            with billing(hub, sid, form.key, test=True) as settle:
                try:
                    result = await plan(hub, sid, '只保留物品标签', {'count': 0}, [])
                    _, spec = planner.chat_response(result)
                    errors, _ = hub.validate(planner.compile_graph(spec))
                    if errors:
                        raise ValueError
                except HTTPException:
                    raise
                except Exception:
                    raise HTTPException(502, 'KT 测试未收到可通过校验的方案。') from None
                with hub.tx() as db:
                    hub.site_auth.require_admin(db, authorization)
                    settle(db)
                return {'ok': True}
        finally:
            hub.KT_SLOT.release()


def install(app, hub):
    if hub.PILOT:
        return _install_hosted(app, hub)

    @app.get('/kt/settings')
    def settings(authorization: str = Header('')):
        with hub.tx(write=False) as db:
            s, _ = hub.identity(db, authorization, True)
            return _public(_row(db, s['id']))

    @app.post('/kt/settings')
    def save(form: Settings, authorization: str = Header('')):
        with hub.tx() as db:
            s, _ = hub.identity(db, authorization, True)
            sid = s['id']
            url, model, key = _candidate(form, sid, _row(db, sid))
            # Empty BLOB means no credential, compatible with the original NOT NULL column.
            secret = _dpapi(sid, url, key.encode('ascii')) if key else b''
            db.execute('INSERT OR REPLACE INTO kt_settings(space,enabled,base_url,model,secret) VALUES(?,?,?,?,?)',
                       (sid, form.enabled, url, model, secret))
            return _public(_row(db, sid))

    @app.delete('/kt/settings')
    def clear(authorization: str = Header('')):
        with hub.tx() as db:
            s, _ = hub.identity(db, authorization, True)
            db.execute('DELETE FROM kt_settings WHERE space=?', (s['id'],))
            return _public(None)

    @app.post('/kt/settings/test')
    async def test(form: Settings, authorization: str = Header('')):
        with hub.tx(write=False) as db:
            s, _ = hub.identity(db, authorization, True)
            config = _candidate(form, s['id'], _row(db, s['id']))
        if not hub.KT_SLOT.acquire(False):
            raise HTTPException(429, 'KT 正忙，请稍后重试。', headers={'Retry-After': '2'})
        try:
            hub.rate_limit(s['id'], 'kt')
            try:
                result = await run_in_threadpool(_invoke, config, '只保留物品标签', {'count': 0}, [])
                _, spec = planner.chat_response(result)
                errors, _ = hub.validate(planner.compile_graph(spec))
                if errors:
                    raise ValueError
            except HTTPException:
                raise
            except Exception:
                raise HTTPException(502, 'KT 测试未收到可通过校验的方案。') from None
            return {'ok': True}
        finally:
            hub.KT_SLOT.release()


def _operation(item):
    name, _, arg = item.partition(':')
    if name == 'kinds' and all(k in planner.LABELS.values() for k in arg.split(',')):
        return item
    if name == 'limit' and re.fullmatch(r'[1-9][0-9]{0,2}', arg) and int(arg) <= 200:
        return item
    return name if name in {'kinds', 'match', 'exact', 'category', 'glossary', 'limit', 'exclude', 'linked', 'sink'} else None


def _anchor(context):
    # Allow only counts, operations, fixed kind names and per-image limits.
    anchor = {'count': int(context['count'])}
    if 'inventory' in context:
        inventory = context['inventory']
        anchor['inventory'] = {k: int(inventory[k]) for k in ('tagged', 'relations', 'regions', 'missing')}
    if 'step' in context and (op := _operation(context['step']['type'])):
        step = anchor['step'] = {'type': op}
        params = context['step'].get('params', {})
        keep = params.get('keep')
        limit = params.get('per_image')
        if op == 'kinds' and isinstance(keep, list) and keep and all(k in planner.LABELS.values() for k in keep):
            step['params'] = {'keep': keep}
        elif op == 'limit' and type(limit) is int and 1 <= limit <= 200:
            step['params'] = {'per_image': limit}
    if 'branches' in context:
        anchor['branches'] = [[name for op in chain if (name := _operation(op))] for chain in context['branches']]
        viewed = context.get('viewed_output')
        if 'step' not in context and type(viewed) is int and 1 <= viewed <= len(anchor['branches']):
            anchor['viewed_output'] = viewed
    return anchor


_SENSITIVE = re.compile(r'(?i)bearer\s|\bsk-[a-z0-9_-]{10,}|data:image/|-----BEGIN [^\n]*PRIVATE KEY|(?:api[_-]?key|password|access_token)\s*[:=]')


def _recent(history):
    if history is None:
        return None
    turns = []
    for turn in history[-6:]:
        pair = {k: turn[k] for k in ('user', 'assistant')}
        if all(isinstance(v, str) and 0 < len(v) <= 600 and not _SENSITIVE.search(v) for v in pair.values()):
            turns.append(pair)
    return turns


@lru_cache(maxsize=256)
def _session(conversation):
    # Opaque per-dialogue ID, never the UI token, login, workspace or asset.
    return str(uuid4())


async def plan(hub, sid, text, context, history, conversation=None, *, route=None):
    if hub.PILOT:
        with hub.tx(write=False) as db:
            row = _access(db, sid, hub)
            if route is not None:
                require_route(_route(db, sid, row), route)
            if not row:
                raise HTTPException(403, '未授权使用托管规划。')
            if row['source'] == 'installed':
                config = {'installed': _session((sid, INSTALLED, conversation or str(uuid4())))}
            else:
                key = _dpapi(row['space'], SITE_URL, row['secret'], True).decode('ascii')
                config = SITE_URL, SITE_MODEL, key
        # Only Core can populate history, from consented same-thread server records.
        recent = history if conversation else ([] if history is not None else None)
        return await run_in_threadpool(_invoke, config, text, _anchor(context), _recent(recent))

    # /draft already requires an owner, explicit consent and a KT slot. Never send step params.
    with hub.tx(write=False) as db:
        row = _row(db, sid)
        if not row or not row['enabled']:
            raise HTTPException(403, '请先启用 KT。')
        url = _endpoint(row['base_url'])
        key = _dpapi(sid, url, row['secret'], True).decode('ascii') if row['secret'] else None
        config = url, row['model'], key
    return await run_in_threadpool(_invoke, config, text, _anchor(context), _recent(history))


def _invoke(config, text, context, history):
    # One-shot KT runtime: only the private route resolves the installed KT provider.
    # Site API workers have temporary homes and cannot inherit any profile or SDK keys.
    with tempfile.TemporaryDirectory() as root:
        env = {k: os.environ[k] for k in ('SYSTEMROOT', 'WINDIR', 'PATH', 'COMSPEC') if k in os.environ}
        env.update(HOME=root, USERPROFILE=root, APPDATA=root, LOCALAPPDATA=root, TEMP=root, TMP=root,
                   KT_CONFIG_DIR=root, PYTHONPATH=os.pathsep.join(filter(None, sys.path)), PYTHONUTF8='1')
        if isinstance(config, dict) and 'installed' in config:
            # Only KT resolves the named provider. Do not copy profiles, tokens or SDK env vars.
            env['KT_CONFIG_DIR'] = os.environ.get('KT_CONFIG_DIR') or os.path.expanduser('~/.kohakuterrarium')
        try:
            proc = subprocess.run([sys.executable, '-BS', os.path.abspath(__file__), '--envelope'], cwd=root, env=env,
                                  input=json.dumps([config, text, context, history]).encode(),
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=WORKER_TIMEOUT, check=True)
            code, result = json.loads(proc.stdout)
        except subprocess.TimeoutExpired:
            code = 'timeout'
        except (OSError, subprocess.SubprocessError, ValueError):
            code = 'runtime'
        if code == 'ok':
            return result
        raise HTTPException(502, _failure_message(code)) from None


def _address(url):
    parts = urlsplit(_endpoint(url))
    if parts.hostname in LOOPBACK:
        return '127.0.0.1'
    addresses = [ipaddress.ip_address(item[4][0]) for item in
                 socket.getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)]
    if not addresses or any(not ip.is_global or ip.is_multicast or ip.is_reserved for ip in addresses):
        raise ValueError('expected a public address')
    return str(min(addresses, key=lambda ip: ip.version))


# https://opencode.ai/docs/console/harnesses/ — never send to a pay-as-you-go route.
OC_ENDPOINT = 'https://opencode.ai/inference/go/openai/v1/chat/completions'
OC_MODELS = ('deepseek-v4-pro', 'deepseek-v4.1-flash')
OC_BASES = (OC_ENDPOINT.removesuffix('/chat/completions'), 'https://opencode.ai/zen/go/v1')


def _payload(model, text, context, history):
    # The same data envelope is used at the final boundary on both routes. No profile
    # extras, model-selected tools, caller headers, or client-generated message IDs.
    prompt = planner.prompt_for(context, chat=history is not None)
    data = dict(request=text, anchor=_anchor(context))
    recent = _recent(history)
    if recent == []:
        data['history'] = []
    messages = [{'role': 'system', 'content': prompt}]
    for turn in recent or ():
        messages.extend({'role': role, 'content': turn[role]} for role in ('user', 'assistant'))
    messages.append({'role': 'user', 'content': json.dumps(data, ensure_ascii=False)})
    return dict(model=model, messages=messages, stream=True, max_tokens=OUTPUT_TOKENS)


def _legacy_payload(model, text, context, history, *, hosted):
    # Old Pilot parents authorized counters and operation names only. The old
    # workspace site could also supply dialogue inside the single user message.
    anchor = _anchor(context)
    anchor.pop('viewed_output', None)
    if 'step' in anchor:
        anchor['step'] = {'type': anchor['step']['type'].partition(':')[0]}
    if 'branches' in anchor:
        anchor['branches'] = [[op if not hosted and op.startswith('kinds:') else op.partition(':')[0]
                               for op in chain] for chain in anchor['branches']]
    data = dict(request=text, anchor=anchor)
    if history is not None:
        data['history'] = [] if hosted else _recent(history)
    # Don't instruct the old compiler to use the new branch-edit grammar.
    prompt = planner.prompt_for({'step': anchor.get('step')}, chat=history is not None)
    prompt = prompt.replace(f'最多 {planner.MAX_OUTPUTS} 路', '最多 3 路')
    if history is not None and anchor.get('branches'):
        prompt += '\n只修改一路时带上 change，如 {"output":2,"mode":"append"}，只给该路的追加操作。替换整路用 replace。'
    messages = [{'role': 'system', 'content': prompt},
                {'role': 'user', 'content': json.dumps(data, ensure_ascii=False)}]
    return dict(model=model, messages=messages, stream=True, max_tokens=1300)


class _Failure(Exception):
    pass


def _failure_message(code):
    if type(code) is int and 300 <= code <= 599:
        return f'KT 上游请求未成功（HTTP {code}），未自动重试。'
    return {'timeout': 'KT 等待模型响应超时，未自动重试。',
            'truncated': 'KT 模型回复过长或被截断，请分次提出要求。',
            'network': 'KT 无法连接上游或响应中断，请检查网络。',
            'empty': 'KT 模型未返回正文，可能已用尽推理预算。',
            'format': 'KT 模型回复结构不正确或内容不完整。',
            'sensitive': '内容可能含凭据或图片数据，请移除后再试。',
            'provider': 'KT 未能加载已授权的模型，请检查服务端配置。',
            'upstream': 'KT 上游响应异常，未自动重试。',
            }.get(code, 'KT 规划进程异常，请检查服务端运行环境。')


async def _envelope(args):
    # Never pass exceptions, upstream error bodies, reasoning or tracebacks over IPC.
    import httpx
    import openai
    try:
        return 'ok', json.loads(await _worker(*args))
    except _Failure as exc:
        code = exc.args[0]
    except (TimeoutError, httpx.TimeoutException, openai.APITimeoutError):
        code = 'timeout'
    except openai.APIStatusError as exc:
        code = exc.status_code
    except (OSError, httpx.TransportError, openai.APIConnectionError):
        code = 'network'
    except openai.APIError:
        code = 'upstream'
    except planner.PlannerError as exc:
        code = exc.code
    except (ValueError, TypeError, RecursionError):
        code = 'format'
    except Exception:
        code = 'runtime'
    return code, None


def _registration():
    # Only resolve the named provider; never silently use a generic DeepSeek alias.
    from kohakuterrarium.llm.profiles.resolve import get_profile
    profile = get_profile('deepseek', 'oc-go')
    if (not profile or profile.provider != 'oc-go' or profile.name != 'deepseek'
            or profile.model not in OC_MODELS or profile.base_url.rstrip('/') not in OC_BASES
            or profile.backend_type != 'openai'):
        raise ValueError
    return profile.base_url.rstrip('/') + '/chat/completions', profile.model


async def _installed(text, context, history, session, *, legacy=False):
    # This guard runs only in the disposable worker. The installed KT runtime owns
    # authentication. Fail closed on provider fallback, redirects and SDK replays.
    from kohakuterrarium.bootstrap.llm import create_llm_provider
    from kohakuterrarium.core.config.types import AgentConfig
    from kohakuterrarium.llm.openai.provider import OpenAIProvider
    try:
        endpoint, model = _registration()
        registered = create_llm_provider(AgentConfig(name='jjry-planner', ephemeral=True), INSTALLED)
    except Exception:
        raise _Failure('provider') from None
    try:
        if type(registered) is not OpenAIProvider or registered.config.model != model:
            raise _Failure('provider')
        # The KT provider already owns one SDK client. Borrow it, never instantiate
        # another registered transport or read provider tokens from the profile.
        sdk = registered._open_client()
        if str(sdk.base_url).rstrip('/') + '/chat/completions' != endpoint:
            raise _Failure('provider')
        base = OC_ENDPOINT.removesuffix('/chat/completions')
        return await _send(base, model, None, text, context, history, sdk=sdk, session=session, legacy=legacy)
    finally:
        await registered.close()


async def _send(url, model, key, text, context, history, *, sdk=None, session=None, legacy=False):
    import httpx
    from importlib.metadata import version
    from kohakuterrarium.llm.openai.provider import OpenAIProvider
    from openai import AsyncOpenAI

    endpoint = httpx.URL(url + '/chat/completions')
    address = None if sdk else _address(url)
    agent = 'JJRY-Pilot/1.0 KohakuTerrarium/' + version('kohakuterrarium')
    if legacy:
        payload = _legacy_payload(model, text, context, history, hosted=sdk is not None or url == SITE_URL)
        if sdk is None:
            payload['temperature'] = 0
    else:
        payload = _payload(model, text, context, history)
    if key and any(key in item['content'] for item in payload['messages'][1:]):
        raise _Failure('sensitive')
    read_timeout = 30 if legacy else READ_TIMEOUT
    timeout = httpx.Timeout(read_timeout, connect=10)
    sent = False

    async def once(request):
        nonlocal sent
        if sent or request.method != 'POST' or request.url != endpoint:
            raise ValueError
        body = json.loads(await request.aread())
        if body['model'] != model or 'authorization' not in request.headers:
            raise ValueError
        headers = {'Host': request.headers['Host']}
        if sdk or key:
            headers['Authorization'] = request.headers['Authorization']
        target = endpoint
        extensions = {'timeout': timeout.as_dict()}
        if sdk:
            headers.update({'User-Agent': agent, 'x-opencode-session': session})
        else:
            # Keep the TLS name and Host; don't resolve a user-supplied name twice.
            extensions['sni_hostname'] = endpoint.host
            target = endpoint.copy_with(host=address)
        sent = True
        return httpx.Request('POST', target, headers=headers, json=payload, extensions=extensions)

    class OneShot(httpx.AsyncHTTPTransport):
        async def handle_async_request(self, request):
            return await super().handle_async_request(await once(request))

    class Provider(OpenAIProvider):
        def _new_client(self):
            client = httpx.AsyncClient(trust_env=False, follow_redirects=False, transport=OneShot(retries=0))
            options = dict(base_url=url, http_client=client, max_retries=0, timeout=timeout)
            return sdk.with_options(**options) if sdk else AsyncOpenAI(api_key=key or 'local-no-auth', **options)

        async def _recover_context(self, *args, **kwargs):
            # KT context recovery may independently replay rejected requests.
            return None

        async def jjry_plan(self, text, context, history):
            raw = ''
            async for piece in self.chat(payload['messages']):
                raw += piece
                if len(raw) > (5000 if legacy else 32768):
                    raise planner.PlannerError('truncated')
            return raw

    async with Provider(api_key='kt-managed', model=model, base_url=url, api_dialect='generic',
                        max_tokens=payload['max_tokens'], timeout=read_timeout, max_retries=0) as provider:
        if legacy:
            # Old parents require a JSON object even in chat, never a plain-text fallback.
            spec = planner.decode_reply(await provider.jjry_plan(text, context, history), chat=False)
        else:
            spec = await planner.kt_spec(text, provider, context, history)
        if not sent or not isinstance(spec, dict):
            raise _Failure('format')
        result = json.dumps(spec, allow_nan=False)
        if _SENSITIVE.search(result) or (key and json.dumps(key)[1:-1] in result):
            raise _Failure('sensitive')
        return result


async def _worker(config, text, context, history, *, legacy=False):
    if _SENSITIVE.search(text):
        raise _Failure('sensitive')
    if isinstance(config, dict) and 'installed' in config:
        return await _installed(text, context, history, str(UUID(config['installed'])), legacy=legacy)
    url, model, key = config
    if key is None and urlsplit(url).hostname not in LOOPBACK:
        raise _Failure('provider')
    return await _send(url, model, key, text, context, history, legacy=legacy)


if __name__ == '__main__':
    import logging
    logging.disable(logging.CRITICAL)
    # Decide before reading any request. A running pre-envelope parent still
    # launches this file with no arguments and expects a bare object or exit != 0.
    if sys.argv[1:] not in ([], ['--envelope']):
        sys.exit(2)
    try:
        args = json.load(sys.stdin)
        if not isinstance(args, list) or len(args) != 4:
            sys.exit(2)
        if sys.argv[1:]:
            print(json.dumps(asyncio.run(_envelope(args)), allow_nan=False))
        else:
            print(asyncio.run(asyncio.wait_for(_worker(*args, legacy=True), timeout=35)))
    except Exception:
        sys.exit(1)
