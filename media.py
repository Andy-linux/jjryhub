"""Local, owner-selected stills. Keep only a WebP preview and immutable annotations.

Browser uploads identify only a basename. The optional local mount uses opaque
IDs from an operator allowlist. Version is the original byte digest. Selection
uses (asset,line); aliases can share bytes without sharing keys or permissions.
Only a configured provider's direct response can attest to a recipe. No implicit
vision calls, no paths from the client, no network storage.

Only the site installs POST /media/annotate-batch. The owner's ordered lines
become one immutable result set. visual_call identifies the containing asset,
not its first line; unknown results retain errors and cannot trigger a resend.
Pilot meters new successful inputs only, and exports annotations by asset line.
"""
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path,PurePosixPath,PureWindowsPath
import hashlib,json,os,re,stat,time,secrets,threading
from urllib.parse import urlsplit
from zipfile import ZipFile,ZIP_DEFLATED
import httpx
from PIL import Image,ImageOps,UnidentifiedImageError
from fastapi import Header,Request,HTTPException
from fastapi.responses import Response,FileResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel,ConfigDict,Field

MAX_FILE=10*1024*1024
MAX_RESULT=390000
MAX_BATCH=64*1024*1024
MAX_IMAGES=20
PILOT_PREVIEW_LIMIT=1024**3
VISION=False
SITE=False
LOCAL_URL='http://127.0.0.1:8791/gbc'
SITE_URL='http://127.0.0.1:8793/gbc'
LOCAL_PROFILE='kohaku-lfm3-owlv2-mini-v1'
slot=threading.BoundedSemaphore(1)
imports=threading.BoundedSemaphore(1)


def setup(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS source_mount(
      singleton INTEGER PRIMARY KEY CHECK(singleton=1), space TEXT, root_hash TEXT, images TEXT);
    CREATE TABLE IF NOT EXISTS image_ref(
      space TEXT,asset TEXT,sha TEXT,metadata TEXT,source TEXT,created INTEGER,
      PRIMARY KEY(space,asset));
    CREATE TABLE IF NOT EXISTS image_line(
      space TEXT,asset TEXT,line INTEGER,sha TEXT,metadata TEXT,source TEXT,created INTEGER,
      PRIMARY KEY(space,asset,line));
    INSERT OR IGNORE INTO image_line SELECT space,asset,1,sha,metadata,source,created FROM image_ref;
    CREATE TABLE IF NOT EXISTS visual_call(
      space TEXT,sha TEXT,profile TEXT,state TEXT,asset TEXT,created INTEGER,
      PRIMARY KEY(space,sha,profile));
    ''')


def endpoint():
    if VISION:return (SITE_URL if SITE else LOCAL_URL) if os.getenv('JJRY_GBC_KEY') else None
    url=os.getenv('JJRY_GBC_URL','').strip()
    if not url:return None
    parsed=urlsplit(url)
    if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
            or not (parsed.scheme=='https' or (parsed.scheme=='http' and parsed.hostname in ('localhost','127.0.0.1','::1')))):
        return None
    return url


def status():
    url=endpoint()
    return dict(enabled=bool(url),host=urlsplit(url).netloc if url else None,
                profile=LOCAL_PROFILE if VISION else os.getenv('JJRY_GBC_PROFILE','default')[:80],max_bytes=MAX_FILE)


def info(data):
    if not data or len(data)>MAX_FILE:raise HTTPException(413,'请选择不超过 10 MB 的图片。')
    try:
        with Image.open(BytesIO(data),formats=['JPEG','PNG','WEBP']) as src:
            if getattr(src,'is_animated',False) or src.width*src.height>24000000:raise ValueError
            fmt=src.format
            img=ImageOps.exif_transpose(src).convert('RGB')
            meta={'width':img.width,'height':img.height,'format':fmt,'bytes':len(data),
                  'sha':hashlib.sha256(data).hexdigest()}
            img.thumbnail((1280,1280))
            img.info.clear()
            out=BytesIO();img.save(out,'WEBP',quality=86,method=3,lossless=VISION)
            return meta,out.getvalue()
    except (UnidentifiedImageError,Image.DecompressionBombError,OSError,ValueError,TypeError,SyntaxError,OverflowError):
        raise HTTPException(422,'需静态 JPG、PNG、WebP，最多 2400 万像素。')


def provider_post(url,profile,files,timeout,limit):
    headers={};key=os.getenv('JJRY_GBC_KEY')
    if key:headers['Authorization']='Bearer '+key
    with httpx.Client(timeout=httpx.Timeout(timeout,connect=8),trust_env=False,follow_redirects=False) as client:
        with client.stream('POST',url,headers=headers,data={'profile':profile},files=files) as response:
            response.raise_for_status();buf=bytearray()
            for part in response.iter_bytes():
                if len(buf)+len(part)>limit:raise ValueError
                buf.extend(part)
    return json.loads(buf)


def provider_call(url,preview,profile):
    return provider_post(url,profile,{'image':('preview.webp',preview,'image/webp')},110,MAX_RESULT)


def provider_many(previews,profile):
    files=[('image',(f'{i:02d}.webp',preview,'image/webp')) for i,preview in enumerate(previews)]
    data=provider_post(SITE_URL+'/batch',profile,files,3600,len(files)*(MAX_RESULT+4096))
    # The adapter maps job keys back to input positions. Each success must also
    # attest to that position's exact preview, even for identical basenames.
    items=data.get('items') if isinstance(data,dict) else None
    if not isinstance(items,list):raise ValueError
    if len(items)==len(files):return items
    # Never shift replies around a missing job. Keep only signed candidates at
    # their original positions; checked_entry still verifies each input digest.
    missing={'error':'本机 GBC 批回执数量不符，该图回执缺失或错位。'}
    return [items[i] if i<len(items) and isinstance(items[i],dict) and 'receipt' in items[i]
            else missing for i in range(len(files))]


def local_rejection(exc):
    # Only the fixed local adapter rejects these requests before inference.
    code=exc.response.status_code if isinstance(exc,httpx.HTTPStatusError) else None
    reason={403:'本机 GBC 凭据不匹配，请核对服务配置。',
            409:'本机 GBC 配方不匹配，请核对服务配置。',
            429:'本机 GBC 服务正忙，请稍后重试。'}.get(code)
    if isinstance(exc,(httpx.ConnectError,httpx.ConnectTimeout)):
        return 503,'未连上本机 GBC 服务，请启动服务后重试。'
    return code,reason


def sample_bytes(hub,line):
    if not 1<=line<=9:raise HTTPException(404,'没有这张示例图。')
    from gallery import png,tile
    return png(tile(line))


def asset_slots(hub,db,sid):
    used=db.execute('SELECT count(*) FROM asset WHERE space=?',(sid,)).fetchone()[0]
    return max(0,hub.MAX_ASSETS-used)


def metadata(hub,sid,aid,line=1,db=None):
    with hub.tx() if db is None else nullcontext(db) as conn:
        r=conn.execute('SELECT metadata,source,created FROM image_line WHERE space=? AND asset=? AND line=?',
                       (sid,aid,line)).fetchone()
    if not r:return None
    meta=json.loads(r['metadata'])
    # Legacy single-image rows never recorded an attestation, even on HTTP 200.
    meta.setdefault('gbc_state','missing' if r['source']=='本机图片' else 'unverified')
    if meta['gbc_state']=='complete':
        # Preserve the old observation, but do not satisfy a newly selected recipe.
        url=endpoint()
        # Only the pinned site batch adapter shares the legacy local recipe.
        if SITE and url==SITE_URL:url=LOCAL_URL
        if url and meta['provider_id']!=hub.digest(url+'|'+status()['profile']):
            meta['gbc_state']='unverified'
    return dict(meta,source=r['source'],created=r['created'],version=meta['sha'],
                source_key='mounted:'+meta['mount_id'] if 'mount_id' in meta else 'local:'+hub.digest(sid+'|'+meta['name']))


def attach(hub,sid,aid,rows,db=None):
    with hub.tx() if db is None else nullcontext(db) as conn:
        for row in rows:
            m=metadata(hub,sid,aid,row['line'],conn)
            # Show an interrupted call as 待核 on its original card, not as a
            # result asset (which would disable the other rows of this batch).
            if (m and getattr(hub,'PILOT',False) and m['gbc_state']=='missing' and not m.get('gbc_error')
                    and conn.execute("""SELECT 1 FROM visual_call WHERE space=? AND sha=? AND profile=?
                                        AND state='unknown' AND asset IS NULL""",
                                     (sid,m['sha'],hub.digest(LOCAL_URL+'|'+LOCAL_PROFILE))).fetchone()):
                m['gbc_state']='unverified'
            row['media']=m
            row['gbc_state']=m['gbc_state'] if m else ('unverified' if row.get('has_graph') else 'missing')
    return rows


def cache_path(hub,sid,sha):return hub.DATA/sid/('preview-'+sha+'.webp')


def preview_bytes(hub,sid,aid,line,db=None):
    """Internal: caller must authorize the exact space, asset and line first."""
    with hub.tx() if db is None else nullcontext(db) as conn:
        m=metadata(hub,sid,aid,line,conn)
        if not m:raise HTTPException(404,'没有关联图片。')
        try:data=cache_path(hub,sid,m['sha']).read_bytes()
        except OSError:raise HTTPException(409,'预览缺失。')
        if not data or (m.get('preview_sha256') and hashlib.sha256(data).hexdigest()!=m['preview_sha256']):
            raise HTTPException(409,'预览与导入记录不符。')
        return data


def detach(hub,db,sid,aid):
    refs=db.execute('SELECT sha FROM image_line WHERE space=? AND asset=?',(sid,aid)).fetchall()
    db.execute('DELETE FROM image_ref WHERE space=? AND asset=?',(sid,aid))
    db.execute('DELETE FROM image_line WHERE space=? AND asset=?',(sid,aid))
    # A renamed copy can still supply the same verified computation. Never promote
    # an imported graph, nor clear unknown/in-flight calls when a source is deleted.
    db.execute('''UPDATE visual_call SET asset=(
        SELECT asset FROM image_line WHERE space=visual_call.space AND sha=visual_call.sha
        AND json_extract(metadata,'$.provider_id')=visual_call.profile LIMIT 1)
        WHERE space=? AND asset=? AND state='done' ''',(sid,aid))
    db.execute("DELETE FROM visual_call WHERE space=? AND asset IS NULL AND state='done'",(sid,))
    for ref in refs:
        if not db.execute('SELECT 1 FROM image_line WHERE space=? AND sha=?',(sid,ref[0])).fetchone():
            cache_path(hub,sid,ref[0]).unlink(missing_ok=True)


def entry(meta,preview,record,*,labels=False,recipe=None,receipt=None,error=None):
    """Only pass recipe/receipt from a direct trusted call or its verified cache."""
    mount_id=meta.get('mount_id');distinct=meta.get('distinct')
    meta={k:meta[k] for k in ('width','height','format','bytes','sha','name')}
    meta['preview_sha256']=hashlib.sha256(preview).hexdigest()
    meta['gbc_state']='missing'
    if record is None:
        source='本机图片';row={'annotations':[]}
    elif labels and 'annotations' in record and not {'graph','vertices','caption'}.intersection(record):
        source='导入标签';row={'annotations':record['annotations']}
    elif labels and 'caption' in record and not {'graph','vertices','annotations'}.intersection(record):
        source='导入描述';row={'annotations':[{'kind':'image','text':record['caption']}]}
    else:
        graph=record.get('graph',record)
        if not isinstance(graph,dict) or not isinstance(graph.get('vertices'),list):
            raise HTTPException(422,'需要单张 GBC 结果（含 vertices）。')
        source='导入 GBC';row={'graph':graph};meta['gbc_state']='unverified'
        if recipe:
            profile,provider_id=recipe
            source='GBC · '+profile
            meta.update(profile=profile,provider_id=provider_id)
            row['provider_id']=provider_id
            if isinstance(receipt,dict):
                if receipt.get('input_sha256',meta['preview_sha256'])!=meta['preview_sha256']:
                    raise ValueError('GBC input mismatch')
                if receipt.get('profile',profile)!=profile:raise ValueError('GBC profile mismatch')
                if (profile and receipt.get('complete') is True and receipt.get('profile')==profile
                        and receipt.get('input_sha256')==meta['preview_sha256']):
                    meta['gbc_state']='complete'
                    meta['receipt']=row['receipt']=dict(profile=profile,complete=True,input_sha256=meta['preview_sha256'])
    row.update(key=meta['name'],image_sha=meta['sha'],origin=source)
    if error:
        # Failed attempts are distinct from imports but never grant a receipt.
        meta['gbc_error']=row['gbc_error']=error
        meta['attempt_id']=row['attempt_id']=recipe[1]
    if distinct:
        meta['distinct']=True
        row['key']+=' · '+meta['sha']
    if mount_id:
        # The immutable JSONL digest must distinguish even same-name, same-byte originals.
        meta['mount_id']=row['mount_id']=mount_id
        row['key']+=' · '+mount_id
    raw=json.dumps(row,ensure_ascii=False,allow_nan=False)
    if len(raw.encode())>MAX_RESULT:raise HTTPException(413,'单图结果过大。')
    return meta,preview,source,raw


def check_preview_space(hub,db,sid,entries):
    # Same key as cache_path and detach. Legacy rows only stored the original's size.
    sizes=dict(db.execute("""SELECT sha,max(json_extract(metadata,'$.preview_bytes'))
                             FROM image_line WHERE space=? GROUP BY sha""",(sid,)))
    added=sum({m['sha']:len(p) for m,p,_,_ in entries if m['sha'] not in sizes}.values())
    if not added:return  # Even accounts already over the limit can reuse existing previews.
    try:
        used=sum(n if n is not None else cache_path(hub,sid,sha).stat().st_size for sha,n in sizes.items())
    except OSError:
        raise HTTPException(409,'无法核对已有预览大小，本批未保存。请联系管理员。')
    excess=used+added-PILOT_PREVIEW_LIMIT
    if excess>0:
        def size(n):return f'{n:,} B' if n<1024**2 else f'{n/1024**2:.2f} MiB'
        raise HTTPException(409,f'预览空间不足，已用 {size(used)}，本批未保存。还需释放 {size(excess)}。'
                                '请在图库用“移除本批”清理不再需要的批次；同图的最后一个引用移除后才释放空间。')


def save(hub,authorization,entries,db=None,*,reservation=None):
    raw='\n'.join(item[3] for item in entries)
    rows=hub.normalize(raw)
    with hub.tx() if db is None else nullcontext(db) as db:
        if reservation is None:
            s,_=hub.identity(db,authorization,True)
            sid=s['id']
        else:
            # Only an already admitted local inference can finish after logout.
            # The site owner binding outlives a session, not workspace revocation.
            sid,provider,pending=reservation
            owners='pilot_user' if getattr(hub,'PILOT',False) else 'site_owner'
            if not (SITE and pending and db.execute(f'''SELECT 1 FROM space s JOIN {owners} a ON a.space=s.id
                    WHERE s.id=? AND s.revoked=0''',(sid,)).fetchone()):
                raise HTTPException(401,'原工作区不可用。')
            for image in pending:
                if not db.execute("SELECT 1 FROM visual_call WHERE space=? AND sha=? AND profile=? AND state='running'",
                                  (sid,image,provider)).fetchone():
                    raise HTTPException(409,'原标注请求已失效。')
        sha=hub.digest(raw)
        prior=db.execute('SELECT id FROM asset WHERE space=? AND sha=?',(sid,sha)).fetchone()
        if prior:
            # Plain JSONL can contain identical keys/digests. It is NOT a media binding.
            refs=db.execute('SELECT count(*) FROM image_line WHERE space=? AND asset=?',(sid,prior[0])).fetchone()[0]
            if refs!=len(entries):raise HTTPException(409,'已有同内容的文本批次，未更改原绑定。')
            return {'asset':prior[0],'dedup':True}
        if not asset_slots(hub,db,sid):
            raise HTTPException(409,'工作区已满，请换用新工作区。')
        pilot=getattr(hub,'PILOT',False)
        if pilot:check_preview_space(hub,db,sid,entries)
        aid=secrets.token_hex(8);created=int(time.time())
        target=hub.asset_path(sid,aid);target.parent.mkdir(exist_ok=True,parents=True)
        label=entries[0][0]['name'][:36]+' · '+(f'{len(rows)} 张' if len(rows)>1 else entries[0][2][:10])+' · '+aid[:8]
        written=[]
        try:
            for line,(meta,preview,source,_) in enumerate(entries,1):
                path=cache_path(hub,sid,meta['sha'])
                if not path.exists():
                    written.append(path);path.write_bytes(preview)
                elif hashlib.sha256(path.read_bytes()).hexdigest()!=meta['preview_sha256']:
                    raise HTTPException(409,'同图已有不同预览，未覆盖。')
                if pilot:meta=dict(meta,preview_bytes=len(preview))
                db.execute('INSERT INTO image_line VALUES(?,?,?,?,?,?,?)',
                           (sid,aid,line,meta['sha'],json.dumps(meta,ensure_ascii=False),source,created))
            written.append(target);target.write_bytes(raw.encode())
            db.execute('INSERT INTO asset VALUES(?,?,?,?,?,?,?,?)',
                       (aid,sid,label,sha,target.stat().st_size,len(rows),sum(len(r['items']) for r in rows),created))
        except Exception:
            for path in written:path.unlink(missing_ok=True)
            raise
    return {'asset':aid,'dedup':False}


def filename(upload):
    if not getattr(upload,'filename',None):raise HTTPException(422,'请选择文件。')
    name=upload.filename.replace('\\','/').split('/')[-1].strip()
    if not name or len(name)>120 or not name.isprintable():raise HTTPException(422,'文件名无效。')
    return PurePosixPath(name)


def import_files(hub,authorization,fields,batch):
    image_key,side_key=('images','sidecars') if batch else ('image','gbc')
    images=fields.getlist(image_key);sides=fields.getlist(side_key)
    if (set(fields)-{image_key,side_key} or not 1<=len(images)<=(MAX_IMAGES if batch else 1)
            or len(sides)>len(images)):
        raise HTTPException(422,'请选择 1–20 张静图及对应的标注。' if batch else '请选择单张图片和可选 GBC。')
    names=[filename(f) for f in images]
    stems=[n.stem.casefold() for n in names]
    records={}
    for side in sides:
        name=filename(side);stem=name.stem.casefold() if batch else stems[0]
        if batch and (name.suffix.lower() not in ('.json','.jsonl') or stems.count(stem)!=1 or stem in records):
            raise HTTPException(422,'每份 JSON 标注需唯一对应一张同名图片。')
        data=side.file.read(MAX_RESULT+1)
        if len(data)>MAX_RESULT:raise HTTPException(413,'标注文件过大。')
        record=json.loads(data)
        if not isinstance(record,dict):raise ValueError
        records[stem]=record
    unique={};site=getattr(hub,'SITE',False)
    for image,name,stem in zip(images,names,stems):
        meta,preview=info(image.file.read(MAX_FILE+1));meta['name']=str(name)
        if site and names.count(name)>1:meta['distinct']=True
        item=entry(meta,preview,records.get(stem),labels=batch)
        # Keep separate named sources in a site selection; only inference is shared.
        key=(name,meta['sha']) if site else meta['sha']
        previous=unique.get(key)
        if previous:
            if stem not in records:continue
            if previous[2]!='本机图片':raise HTTPException(422,'同图收到多份标注，请只保留一份。')
        unique[key]=item
    result=save(hub,authorization,list(unique.values()))
    if batch:result.update(images=len(unique),duplicates=len(images)-len(unique))
    return result


def source_root(hub):
    root=Path(os.getenv('JJRY_SOURCE_ROOT',''))
    if not root.is_absolute():return None
    try:root=root.resolve(strict=True)
    except (OSError,RuntimeError):return None
    if (not root.is_dir() or hub.DB.resolve().is_relative_to(root)
            or hub.DATA.resolve().is_relative_to(root) or root.is_relative_to(hub.DATA.resolve())):
        return None
    return root


def source_catalog(hub,sid):
    # Multi-user pilot never resolves a host directory, even if one was bound.
    if getattr(hub,'PILOT',False):return None,{}
    with hub.tx(write=False) as db:
        row=db.execute('SELECT * FROM source_mount WHERE space=?',(sid,)).fetchone()
    root=source_root(hub) if row else None
    if root is None or hub.digest(str(root))!=row['root_hash']:return None,{}
    return root,{hub.digest(sid+'|'+row['root_hash']+'|'+name):PurePosixPath(name)
                 for name in json.loads(row['images'])}


def source_path(root,relative,*,directory=False):
    # Relative names only come from the operator's bounded index, never HTTP.
    path=root
    for part in relative.parts:
        if (part in ('.','..') or not part.isprintable() or any(c in part for c in '/\\:')
                or part.endswith((' ','.')) or PureWindowsPath(part).is_reserved()):
            raise HTTPException(409,'私有目录文件名无效。')
        path=path/part
        s=path.lstat()
        if stat.S_ISLNK(s.st_mode) or getattr(s,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise HTTPException(409,'私有目录不接受符号链接或重解析点。')
    if not directory and (path==root or not stat.S_ISREG(s.st_mode) or s.st_nlink>1):
        raise HTTPException(409,'需要独立的普通文件。')
    return path


def source_bytes(root,relative,limit=MAX_FILE):
    path=source_path(root,relative)
    with path.open('rb') as f:data=f.read(limit+1)
    if len(data)>limit:raise HTTPException(413,'私有目录单文件过大。')
    return data


def import_source(hub,authorization,sid,ids):
    root,catalog=source_catalog(hub,sid)
    if any(key not in catalog for key in ids):raise HTTPException(409,'目录未绑定或清单已变化，请刷新。')
    entries=[];size=0
    for key in ids:
        name=catalog[key]
        data=source_bytes(root,name);size+=len(data)
        record=None
        for suffix in ('.json','.jsonl'):
            try:side=source_bytes(root,name.with_suffix(suffix),MAX_RESULT)
            except FileNotFoundError:continue
            if record is not None:raise HTTPException(422,'同名标注有多份，请只保留一份。')
            size+=len(side);record=json.loads(side)
            if not isinstance(record,dict):raise ValueError
        if size>MAX_BATCH:raise HTTPException(413,'目录批次超过 64 MiB。')
        meta,preview=info(data);meta.update(name=name.name,mount_id=key)
        entries.append(entry(meta,preview,record,labels=True))
    return dict(save(hub,authorization,entries),images=len(entries),duplicates=0)


class SourceSelection(BaseModel):
    model_config=ConfigDict(strict=True,extra='forbid')
    ids:list[str]=Field(min_length=1,max_length=MAX_IMAGES)


class Action(BaseModel):
    model_config=ConfigDict(strict=True,extra='forbid')
    asset:str=Field(pattern='^([0-9a-f]{16}|sample)$')
    line:int=Field(gt=0,le=400000)
    confirm:bool=False
    host:str=''
    profile:str=''


def original(hub,asset):
    try:raw=hub.asset_path(asset['space'],asset['id']).read_text(encoding='utf8')
    except (OSError,UnicodeError):raise HTTPException(409,'原始标注缺失或损坏。')
    if hub.digest(raw)!=asset['sha']:raise HTTPException(409,'原始标注已变化。')
    return raw


def annotation_zip(hub,raw,refs):
    """ZIP paths depend only on result line numbers, never on uploaded names or graph fields."""
    rows=hub.normalize(raw)
    if not 1<=len(refs)==len(rows)<=MAX_IMAGES:raise HTTPException(409,'请选择图片批次。')
    out=BytesIO();manifest=[];graphs=[];captions=[];missing=[]
    def encode(value):return json.dumps(value,ensure_ascii=False,allow_nan=False)
    # Strip source bindings, including nested fields in imported sidecars.
    location=re.compile(r'://|[a-zA-Z]:[/\\]|\\\\|(?:^|[\s:：])/(?!\s)')
    def portable(value):
        if isinstance(value,dict):
            for k,v in value.items():
                binding=k.lower().endswith(('path','url','uri','filename','mount_id'))
                value[k]=None if binding else portable(v)
        elif isinstance(value,list):return [portable(v) for v in value]
        elif isinstance(value,str) and location.search(value):return '[路径已隐藏]'
        return value
    with ZipFile(out,'w',ZIP_DEFLATED) as z:
        for line,(row,ref,text) in enumerate(zip(rows,refs,raw.splitlines()),1):
            meta=json.loads(ref['metadata']);record=json.loads(text)
            if (row['line']!=line or ref['line']!=line or ref['sha']!=record.get('image_sha')
                    or meta['sha']!=ref['sha']):raise HTTPException(409,'图片和标注行不匹配。')
            key=dict(line=line,filename=meta['name'],sha256=ref['sha'])
            item=dict(key,gbc_state=meta['gbc_state'],graph_line=None,caption_line=None,txt=None)
            graph=record.get('graph')
            if graph:
                graphs.append(encode(dict(key,graph=portable(graph)))+'\n');item['graph_line']=len(graphs)
            if row['items']:
                texts=[v['text'] for v in row['items'] if v['kind']=='image']
                caption='\n'.join(portable(texts or [v['text'] for v in row['items']]))
                captions.append(encode(dict(key,caption=caption))+'\n');item['caption_line']=len(captions)
                item['txt']=f'captions/{line:04d}.txt'
                z.writestr(item['txt'],caption+'\n')
            if not graph:
                reason=record.get('gbc_error') or ('仅有文字标注，缺少图谱。' if row['items'] else '尚未标注。')
                missing.append(dict(key,reason=portable(reason)))
            manifest.append(item)
        z.writestr('manifest.json',encode(dict(rows=manifest,total=len(rows))))
        z.writestr('graphs.jsonl',''.join(graphs))
        z.writestr('captions.jsonl',''.join(captions))
        z.writestr('missing.json',encode(missing))
    return out.getvalue()


def install(app,hub):
    @app.get('/media.js')
    def js():return FileResponse(hub.ROOT/'media.js',media_type='application/javascript')

    @app.get('/media.css')
    def css():return FileResponse(hub.ROOT/'media.css',media_type='text/css')

    @app.get('/media/provider')
    def provider(authorization:str=Header('')):
        with hub.tx(write=False) as db:
            s,_=hub.identity(db,authorization,True)
            return dict(status(),asset_slots=asset_slots(hub,db,s['id']),max_assets=hub.MAX_ASSETS)

    @app.get('/media/source')
    def catalog(authorization:str=Header('')):
        with hub.tx(write=False) as db:s,_=hub.identity(db,authorization,True)
        root,items=source_catalog(hub,s['id'])
        return dict(enabled=root is not None,items=[dict(id=k,name=p.name) for k,p in items.items()])

    @app.post('/media/source')
    def select(form:SourceSelection,authorization:str=Header('')):
        if getattr(hub,'PILOT',False):raise HTTPException(404,'请上传图片。')
        with hub.tx(write=False) as db:s,_=hub.identity(db,authorization,True)
        if len(set(form.ids))!=len(form.ids) or any(len(k)!=64 or not all(c in '0123456789abcdef' for c in k) for k in form.ids):
            raise HTTPException(422,'请选择不重复的清单项。')
        hub.rate_limit(s['id'],'batch')
        if not imports.acquire(False):raise HTTPException(429,'已有图片正在导入。',headers={'Retry-After':'2'})
        try:return import_source(hub,authorization,s['id'],form.ids)
        except OSError:raise HTTPException(409,'私有目录文件缺失或不可读。')
        except (ValueError,RecursionError):raise HTTPException(422,'请提供单个有效的同名标注 JSON 对象。')
        finally:imports.release()

    @app.post('/media/batch')
    @app.post('/media/import')
    async def upload(request:Request,authorization:str=Header('')):
        with hub.tx() as db:s,_=hub.identity(db,authorization,True)
        batch=request.url.path=='/media/batch'
        if not batch and getattr(hub,'PILOT',False):raise HTTPException(404,'请使用批量上传。')
        limit=MAX_BATCH if batch else MAX_FILE+MAX_RESULT+8192
        length=request.headers.get('content-length','')
        if not length.isdecimal():raise HTTPException(411,'请声明内容长度。')
        if len(length)>8 or int(length)>limit:raise HTTPException(413,'图片请求过大。')
        if request.headers.get('content-type','').partition(';')[0].lower().strip()!='multipart/form-data':
            raise HTTPException(422,'请用 multipart 上传图片。')
        if batch:hub.rate_limit(s['id'],'batch')
        if not imports.acquire(False):raise HTTPException(429,'已有图片正在导入。',headers={'Retry-After':'2'})
        try:
            async with request.form(max_files=2*MAX_IMAGES if batch else 2,max_fields=0) as fields:
                if sum(f.size for _,f in fields.multi_items())>limit:raise HTTPException(413,'图片请求过大。')
                return await run_in_threadpool(import_files,hub,authorization,fields,batch)
        except (ValueError,RecursionError,UnicodeError):raise HTTPException(422,'请提供与图片对应的单个有效标注 JSON 对象。')
        finally:imports.release()

    @app.get('/media/{aid}/graph/{line}')
    def export_graph(aid:str,line:int,authorization:str=Header('')):
        if aid=='sample':
            raw=hub.example_input()
        else:
            with hub.tx() as db:
                s,_=hub.identity(db,authorization,True)
                raw=original(hub,hub.get(db,'asset',aid,s))
        records=raw.splitlines()
        if line<1 or line>len(records) or not records[line-1].strip():
            raise HTTPException(404,'没有该记录。')
        record=json.loads(records[line-1]);graph=record.get('graph',record)
        if not isinstance(graph,dict) or 'vertices' not in graph:raise HTTPException(404,'该记录没有原始 GBC 图。')
        return dict(key=record.get('key',str(line)),graph=graph)

    @app.get('/media/{aid}/preview')
    @app.get('/media/{aid}/preview/{line}')
    def thumb(aid:str,line:int=1,authorization:str=Header('')):
        with hub.tx() as db:
            s,_=hub.identity(db,authorization,True);hub.get(db,'asset',aid,s)
            return Response(preview_bytes(hub,s['id'],aid,line,db),media_type='image/webp')

    @app.post('/media/annotate')
    def annotate(form:Action,authorization:str=Header('')):
        if getattr(hub,'PILOT',False):raise HTTPException(404,'请使用批量标注。')
        if getattr(hub,'SITE',False):
            # A site cache hit may point inside a multi-row asset, not line 1.
            result=annotate_many(hub,authorization,form.asset,[form.line])
            row=result['rows'][0]
            if row['error']:raise HTTPException(502,row['error'])
            return dict(asset=result['asset'],reused=row['status']=='reused',line=1,gbc_state='complete')
        with hub.tx() as db:
            s,_=hub.identity(db,authorization,True);sid=s['id']
            sample=VISION and form.asset=='sample'
            if sample:
                rows=hub.normalize(hub.example_input())
            else:
                a=hub.get(db,'asset',form.asset,s)
                rows=hub.asset_rows(db,sid,form.asset)
            row=next((r for r in rows if r['line']==form.line),None)
            if not row:raise HTTPException(404,'没有这条素材。')
            if sample or a['sha']==hub.digest(hub.example_input()):
                meta,preview=info(sample_bytes(hub,form.line));meta['name']=row['key']
            else:
                meta=metadata(hub,sid,form.asset,form.line,db)
                if not meta:raise HTTPException(409,'此条未绑定图片，请先导入图片。')
                preview=preview_bytes(hub,sid,form.asset,form.line,db)
        config=status();url=endpoint()
        if not url or not config['profile']:raise HTTPException(409,'未配置 GBC 单图服务。可以先导入已有 GBC 文件。')
        if not VISION and (not form.confirm or (form.host,form.profile)!=(config['host'],config['profile'])):
            raise HTTPException(403,'请核对接收端和配置后确认标注。')
        if not slot.acquire(False):raise HTTPException(429,'当前有标注进行中。',headers={'Retry-After':'2'})
        profile=config['profile']
        identity=(sid,meta['sha'],hub.digest(url+'|'+profile))
        recipe=(profile,identity[2])
        try:
            with hub.tx() as db:
                hub.identity(db,authorization,True)
                if not sample:hub.get(db,'asset',form.asset,s)
                previous=db.execute('SELECT state,asset FROM visual_call WHERE space=? AND sha=? AND profile=?',identity).fetchone()
                if previous:
                    if previous['state']!='done':
                        raise HTTPException(409,'此前请求尚未核实，请先检查服务记录，未再次发送。')
                    source=hub.get(db,'asset',previous['asset'],s)
                    cached=json.loads(original(hub,source))
                    saved=metadata(hub,sid,source['id'],1,db)
                    if not saved or saved['sha']!=meta['sha'] or (saved.get('preview_sha256')
                            and saved['preview_sha256']!=hashlib.sha256(preview).hexdigest()):
                        raise HTTPException(409,'缓存与图片不符，未重新调用。')
                    if saved['name']==meta['name'] and saved.get('mount_id')==meta.get('mount_id'):
                        return dict(asset=source['id'],reused=True,line=1,gbc_state=saved['gbc_state'])
                else:
                    if not asset_slots(hub,db,sid):
                        raise HTTPException(409,f'每张新标注需 1 个批次；剩余 0/{hub.MAX_ASSETS}，未发送。')
                    hub.rate_limit(sid,'gbc')
                    db.execute("INSERT INTO visual_call VALUES (?,?,?,'running',NULL,?)",(*identity,int(time.time())))
            if previous:
                # Share only the observation, never the first caller's name or export key.
                item=entry(meta,preview,cached,recipe=recipe,receipt=cached.get('receipt'))
                result=save(hub,authorization,[item])
                return dict(asset=result['asset'],reused=True,line=1,gbc_state=item[0]['gbc_state'])
            try:
                record=provider_call(url,preview,profile)
                if not isinstance(record,dict):raise ValueError
                item=entry(meta,preview,record,recipe=recipe,receipt=record.get('receipt'))
                result=save(hub,authorization,[item])
            except Exception as exc:
                code,reason=local_rejection(exc)
                if VISION and url==LOCAL_URL and reason:
                    with hub.tx() as db:db.execute('DELETE FROM visual_call WHERE space=? AND sha=? AND profile=?',identity)
                    raise HTTPException(code,reason) from exc
                with hub.tx() as db:db.execute("UPDATE visual_call SET state='unknown' WHERE space=? AND sha=? AND profile=?",identity)
                raise HTTPException(502,'服务未返回可验证的图；未自动重试，请核对该次调用。') from exc
            with hub.tx() as db:db.execute("UPDATE visual_call SET state='done',asset=? WHERE space=? AND sha=? AND profile=?",(result['asset'],*identity))
            return dict(asset=result['asset'],reused=False,line=1,gbc_state=item[0]['gbc_state'])
        finally:slot.release()


class BatchAction(BaseModel):
    model_config=ConfigDict(strict=True,extra='forbid')
    asset:str=Field(pattern='^[0-9a-f]{16}$')
    lines:list[int]=Field(min_length=1,max_length=MAX_IMAGES)


def install_site(app,hub):
    global SITE
    if not hub.SITE or not VISION:raise RuntimeError('Batch annotation requires site mode')
    SITE=True

    if getattr(hub,'PILOT',False):
        @app.get('/media/{aid}/annotations.zip')
        def download(aid:str,authorization:str=Header('')):
            with hub.tx(write=False) as db:
                s,_=hub.identity(db,authorization,True)
                asset=hub.get(db,'asset',aid,s)
                raw=original(hub,asset)
                refs=db.execute('SELECT line,sha,metadata FROM image_line WHERE space=? AND asset=? ORDER BY line',
                                (s['id'],aid)).fetchall()
            data=annotation_zip(hub,raw,refs)
            return Response(data,media_type='application/zip',headers={
                'Content-Disposition':f'attachment; filename="annotations-{asset["id"]}.zip"'})

    @app.post('/media/annotate-batch')
    def batch(form:BatchAction,authorization:str=Header('')):
        return annotate_many(hub,authorization,form.asset,form.lines)


def cached_observation(hub,db,s,call,sha,provider,archives):
    """Resolve by identity inside the saved set, never by filename or line 1."""
    if call['state']=='running':raise HTTPException(409,'该图已提交，尚未核实，未再次发送。')
    aid=call['asset']
    if getattr(hub,'PILOT',False) and call['state']=='unknown' and not aid:
        return {'error':'此前标注结果待核，未扣点，未再次发送。请联系管理员核对。'}
    for ref in db.execute('SELECT line,metadata FROM image_line WHERE space=? AND asset=? AND sha=?',
                          (s['id'],aid,sha)):
        saved=json.loads(ref['metadata'])
        if call['state']=='unknown' and saved.get('attempt_id')==provider:
            return {'error':saved['gbc_error']}
        if (call['state']=='done' and saved.get('provider_id')==provider and saved.get('gbc_state')=='complete'):
            if aid not in archives:archives[aid]=original(hub,hub.get(db,'asset',aid,s)).splitlines()
            record=json.loads(archives[aid][ref['line']-1])
            if record.get('image_sha')==sha and record.get('provider_id')==provider:return record
    return {'error':'此前请求未能核实，未再次发送。'}


def checked_entry(hub,meta,preview,record,recipe):
    error='本机 GBC 回执不完整或与图片不符。'
    if isinstance(record,dict):
        if 'error' in record:
            message=record['error']
            if isinstance(message,str) and message.strip() and message.isprintable():error=message[:160]
        elif 'graph' in record:
            try:
                item=entry(meta,preview,record,recipe=recipe,receipt=record.get('receipt'))
                if item[0]['gbc_state']=='complete':
                    hub.normalize(item[3])  # A signed but empty/invalid graph is not a success.
                    return item
            except (HTTPException,ValueError,TypeError,RecursionError):
                error='本机 GBC 标注为空、损坏或超出限制。'
    return entry(meta,preview,None,recipe=recipe,error=error)


def annotate_many(hub,authorization,asset,lines):
    with hub.tx(write=False) as db:
        s,_=hub.identity(db,authorization,True)
        hub.get(db,'asset',asset,s)
    if len(set(lines))!=len(lines) or any(not 1<=i<=MAX_IMAGES for i in lines):
        raise HTTPException(422,'请选择 1–20 张不重复的图片。')
    if not slot.acquire(False):raise HTTPException(429,'当前有标注进行中。',headers={'Retry-After':'2'})
    try:return run_many(hub,authorization,s,asset,lines)
    finally:slot.release()


def run_many(hub,authorization,s,asset,lines):
    sid=s['id'];profile=LOCAL_PROFILE;provider=hub.digest(LOCAL_URL+'|'+profile)
    frozen=[];previews={};observations={};archives={}
    pilot=getattr(hub,'PILOT',False)
    with hub.tx(write=False) as db:
        source=hub.get(db,'asset',asset,s)
        original(hub,source)
        for line in lines:
            meta=metadata(hub,sid,asset,line,db)
            if not meta:raise HTTPException(409,'所选行未绑定图片。')
            frozen.append(meta)
            previews[meta['sha']]=preview_bytes(hub,sid,asset,line,db)
    with hub.tx() as db:
        hub.identity(db,authorization,True);hub.get(db,'asset',asset,s)
        for sha in previews:
            call=db.execute('SELECT state,asset FROM visual_call WHERE space=? AND sha=? AND profile=?',
                            (sid,sha,provider)).fetchone()
            if call:observations[sha]=cached_observation(hub,db,s,call,sha,provider,archives)
        pending=[sha for sha in previews if sha not in observations]
        if pending:
            if endpoint()!=SITE_URL:raise HTTPException(409,'未配置本机 GBC 服务。')
            if not asset_slots(hub,db,sid):raise HTTPException(409,'工作区已满，未发送。')
            if pilot:
                key=secrets.token_hex(16)
                hub.wallet.reserve(db,sid,'gbc',key,len(pending))
            hub.rate_limit(sid,'gbc')
            db.executemany("INSERT INTO visual_call VALUES (?,?,?,'running',NULL,?)",
                           [(sid,sha,provider,int(time.time())) for sha in pending])

    # No DB transaction during the physical batch. Only definite pre-inference
    # failures may be retried. An ambiguous outcome must never trigger a resend.
    rejected=False;unknown=False
    try:
        if pending:
            try:items=provider_many([previews[sha] for sha in pending],profile)
            except (httpx.HTTPError,ValueError,RecursionError) as exc:
                code,reason=local_rejection(exc)
                if reason:
                    rejected=True
                    raise HTTPException(code,reason) from exc
                unknown=True
                items=[{'error':'本机 GBC 未返回有效批回执，请核对服务记录，未重试。'}]*len(pending)
            observations.update(zip(pending,items))

        entries=[];rows=[];generated=set()
        for line,meta in zip(lines,frozen):
            sha=meta['sha']
            item=checked_entry(hub,meta,previews[sha],observations[sha],(profile,provider))
            entries.append(item);error=item[0].get('gbc_error')
            state='failed' if error else 'reused'
            if not error and sha in pending and sha not in generated:
                state='generated';generated.add(sha)
            rows.append(dict(line=line,result_line=len(entries),status=state,error=error))
        with hub.tx() as db:
            hub.get(db,'asset',asset,s)
            reservation=(sid,provider,pending) if pending else None
            aid=save(hub,authorization,entries,db,reservation=reservation)['asset']
            db.executemany("UPDATE visual_call SET state=?,asset=? WHERE space=? AND sha=? AND profile=?",
                           [('done' if sha in generated else 'unknown',aid,sid,sha,provider) for sha in pending])
            if pilot and pending:
                result='success' if len(generated)==len(pending) else 'partial' if generated else 'failed'
                hub.wallet.finish(db,sid,'gbc',key,len(generated),'unknown' if unknown else result)
    except Exception:
        # Archive rollback (including revocation) must release the hold without
        # allowing a second physical call. Only pre-inference rejection can retry.
        if pending and (pilot or rejected):
            with hub.tx() as db:
                op='DELETE FROM visual_call' if rejected else "UPDATE visual_call SET state='unknown'"
                db.executemany(op+" WHERE space=? AND sha=? AND profile=? AND state='running'",
                               [(sid,sha,provider) for sha in pending])
                if pilot:hub.wallet.finish(db,sid,'gbc',key,0,'failed' if rejected else 'unknown')
        raise
    # Deliver only to the original live session, after the archive is durable.
    with hub.tx(write=False) as db:
        current,_=hub.identity(db,authorization,True)
        if current['id']!=sid:raise HTTPException(401,'请重新登录。')
    stats={k:sum(r['status']==k for r in rows) for k in ('generated','reused','failed')}
    if pilot:stats['charged']=len(generated)*hub.wallet.GBC_COST
    return dict(asset=aid,rows=rows,stats=dict(stats,total=len(rows),sent=len(pending)))
