"""Public, synthetic darkroom examples. No shared grants or model calls."""
import json
from pathlib import Path
from . import gallery, ingest

STILLS = [
    ('晨光里的蓝杯','蓝色马克杯和茶匙在阳光下。',['马克杯','茶匙','钴蓝色']),
    ('落日台灯','橙色蘑菇灯在柔和的粉色墙前。',['台灯','橙色','圆顶']),
    ('小白花','墨绿花瓶里插着几枝白花。',['花瓶','白花','墨绿']),
    ('条纹上的甜橙','切开的橙子放在蓝白条纹布上。',['甜橙','条纹','柑橘']),
    ('窗边咖啡','白瓷咖啡杯放在窗边的木桌上。',['咖啡杯','白瓷','木桌']),
    ('弯木椅','弯木椅旁放着一盆绿植。',['木椅','盆栽','原木色']),
    ('蓝天下的拱门','',[]),
    ('胶片时光','银黑相机放在红色的背景前。',[]),
    ('黄昏阅读','暖色的台灯挨着一摞书。',['台灯','书本','橙色']),
]


def still_life():
    files, rows = [], []
    for n, (name, caption, tags) in enumerate(STILLS, 1):
        files.append((name+'.png',gallery.png(gallery.tile(n))))
        ann = [dict(kind='image',text=caption)] if caption else []
        ann += [dict(kind='entity',text=tag,vertex=str(i)) for i,tag in enumerate(tags)]
        if n == 1:
            ann[1]['bbox'] = [.21,.23,.85,.81]
            ann[2]['bbox'] = [.38,.7,.94,.94]
            ann.append(dict(kind='relation',text='茶匙在杯子右侧',vertex='near',
                            links=[dict(target='0',text='杯子'),dict(target='1',text='茶匙')]))
        if n == 2:
            ann[1]['bbox'] = [.15,.07,.84,.94]
        rows.append(json.dumps(dict(file=name+'.png',post_id=f'p{(n+1)//2}',author_id=f'a{(n-1)//3+1}',annotations=ann)))
    return ingest.parse_files(files+[('manifest.jsonl','\n'.join(rows).encode())])


def sample_files(folder: Path):
    names = ['01-boat.png','02-tea.png','03-flowers.png']
    if all((folder/name).is_file() for name in names):
        files = [(name,(folder/name).read_bytes()) for name in names]
    else:
        pictures = [gallery.boat(),gallery.tile(5),gallery.tile(3)]
        files = [(name,gallery.png(pic)) for name,pic in zip(names,pictures,strict=True)]
    for name in ('01-boat.json','03-flowers.json'):
        files.append((name,(folder/name).read_bytes()))
    return files
