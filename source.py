"""Operator-only local source binding and one-package pairing. No network client."""
import argparse
import hashlib
import json
import os
import sqlite3
from getpass import getpass
from io import BytesIO
from pathlib import Path, PurePosixPath
from uuid import UUID
from zipfile import ZipFile

from fastapi import HTTPException
import handoff_package
import hub
import media


def bind(auth, folders):
    root=media.source_root(hub)
    if not root:raise SystemExit('请设置独立、可访问的绝对目录 JJRY_SOURCE_ROOT。')
    names=[];seen=set();count=0
    for folder in folders or ['.']:
        relative=PurePosixPath(folder)
        directory=media.source_path(root,relative,directory=True)
        found=[]
        with os.scandir(directory) as files:
            for file in files:
                count+=1
                if count>300:raise SystemExit('超过 300 个目录项，请限定到更小的子目录。')
                path=relative/file.name
                if path.suffix.lower() not in ('.png','.webp','.jpg','.jpeg'):continue
                media.source_path(root,path)
                stem=str(path.with_suffix('')).casefold()
                if stem in seen or len(file.name)>120:raise SystemExit('同目录图片主名重复或文件名过长。')
                seen.add(stem);found.append(str(path))
        names.extend(sorted(found))
    if not 1<=len(names)<=100:raise SystemExit('请选择共 1–100 张图的小目录。')
    with hub.tx() as db:
        space,_=hub.identity(db,auth,True)
        db.execute('INSERT OR REPLACE INTO source_mount VALUES(1,?,?,?)',
                   (space['id'],hub.digest(str(root)),json.dumps(names)))
    print(f'已绑定 {len(names)} 个文件名，请刷新图库并选择导入。')


def pair(auth, package, output):
    with hub.tx(write=False) as db:
        space,_=hub.identity(db,auth,True);sid=space['id']
        item=hub.get(db,'handoff_file',str(package),space)
        summary=json.loads(item['summary'])
        refs=summary.get('_bindings',{})
        if not refs:raise SystemExit('此包没有可配对的私有目录引用；不能由上传或预览还原原件。')
    root,catalog=media.source_catalog(hub,sid)
    if not root:raise SystemExit('请检查目录挂载和工作区绑定。')
    output=output.resolve()
    if output.is_relative_to(root) or output.exists():raise SystemExit('需要原件目录外的全新输出目录。')
    # Read the actual frozen bytes, not current sidecars, a preview or a new graph run.
    rows=[]
    with ZipFile(BytesIO(handoff_package.read_zip(hub,sid,summary))) as z:
        manifest=json.loads(z.read('manifest.json'))
        mode=manifest['format'];kind={'tags':'entity','caption':'image'}[mode]
        for entry in manifest['items']:
            line=entry['line'];meta=refs.get(str(line),{})
            if meta.get('kinds')!=[kind]:raise SystemExit(f'第 {line} 行并非纯 {kind}，请核对出口与打包格式。')
            name=catalog.get(meta.get('id'))
            if not name:raise SystemExit(f'第 {line} 行不是当前清单中的原件引用。')
            digest=hashlib.sha256(media.source_bytes(root,name)).hexdigest()
            if digest!=meta['sha']:raise SystemExit(f'第 {line} 行原件版本已变化，请重新导入并确认。')
            rows.append(dict(image=str(name),sha256=digest,text=z.read(entry['txt']).decode('utf8'),line=line,format=mode))
    if not rows:raise SystemExit('没有可配对的合格文字。')
    with hub.tx(write=False) as db:hub.identity(db,auth,True)
    output.mkdir(mode=0o700)
    with (output/'train.jsonl').open('x',encoding='utf8') as f:
        for row in rows:f.write(json.dumps(row,ensure_ascii=False)+'\n')
    print(f"train.jsonl：{mode} ({kind})，已配对 {len(rows)}/{manifest['total']}，工作包缺口 {manifest['missing']}")


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lab',action='store_true')
    parser.add_argument('--bind',nargs='*',metavar='SUBDIR',help='仅列根目录或指定相对子目录的顶层图名；每库一个绑定，新工作区将替换旧工作区的绑定')
    parser.add_argument('--allow-originals',action='store_true',help='允许核对此包涉及的原件并写出相对引用')
    parser.add_argument('package',type=UUID,nargs='?')
    parser.add_argument('output',type=Path,nargs='?')
    args=parser.parse_args(argv)
    if args.bind is not None:
        if args.package or args.output or args.allow_originals:parser.error('绑定和配对需分开操作。')
    elif not (args.package and args.output and args.allow_originals):
        parser.error('配对需指定工作包 UUID、新输出目录和 --allow-originals。')
    if args.lab:hub.use_lab()
    if not hub.DB.is_file():raise SystemExit('未找到工作库，请核对 --lab 和启动方式。')
    auth='Bearer '+getpass('WEB: ').strip()
    try:
        if args.bind is not None:
            with hub.tx(write=False) as db:hub.identity(db,auth,True)
            bind(auth,args.bind)
        else:pair(auth,args.package,args.output)
    except HTTPException as exc:raise SystemExit(exc.detail) from None
    except (OSError,sqlite3.Error):raise SystemExit('请检查工作库、挂载和输出目录权限。') from None


if __name__=='__main__':main()
