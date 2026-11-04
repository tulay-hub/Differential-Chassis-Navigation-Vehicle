"""Explicit, bounded import of local trinary ROS maps into the web map catalog."""
import json
import math
from pathlib import Path
import re
import shlex

from .navigation_data import map_resource

NAME=re.compile(r'^[A-Za-z0-9_-]{1,100}\.yaml$')
MAX_PIXELS=4_000_000


def _regular(directory,name,maximum):
    base=Path(directory).resolve(strict=True)
    if not isinstance(name,str) or Path(name).name!=name or name in ('.','..'):raise ValueError('地图文件名无效')
    path=base/name
    if path.is_symlink() or path.resolve(strict=True).parent!=base or not path.is_file():raise ValueError('地图文件必须位于配置目录且不能是符号链接')
    if path.stat().st_size>maximum:raise ValueError('地图文件过大')
    return path


def list_ros_maps(directory):
    if not directory:return []
    try:base=Path(directory).resolve(strict=True)
    except OSError:return []
    if not base.is_dir():return []
    return sorted(p.name for p in base.iterdir() if NAME.fullmatch(p.name) and not p.name.startswith('webmap_')
                  and not p.is_symlink() and p.is_file() and p.stat().st_size<=32768)[:200]


def _yaml_map(data):
    # ROS map-server YAML is a simple top-level scalar mapping.  Reject
    # aliases, nesting and unfamiliar forms instead of loading executable tags.
    text=data.decode('utf-8-sig');result={}
    for line in text.splitlines():
        stripped=line.strip()
        if not stripped or stripped.startswith('#'):continue
        match=re.fullmatch(r'([A-Za-z_]+)\s*:\s*(.*)',stripped)
        if not match:raise ValueError('地图 YAML 格式不受支持')
        key,raw=match.groups()
        if key in result:raise ValueError('地图 YAML 有重复字段')
        if key=='origin':
            try:value=json.loads(raw.split('#',1)[0].strip())
            except (ValueError,TypeError):raise ValueError('地图 origin 格式无效') from None
        else:
            try:parts=shlex.split(raw,comments=True,posix=True)
            except ValueError:raise ValueError('地图 YAML 引号无效') from None
            if len(parts)!=1:raise ValueError('地图 YAML 字段格式无效')
            value=parts[0]
        result[key]=value
    required={'image','resolution','origin','negate','occupied_thresh','free_thresh'}
    if not required<=set(result) or set(result)-required-{'mode'}:raise ValueError('地图 YAML 字段缺失或包含不支持的字段')
    if result.get('mode','trinary')!='trinary':raise ValueError('仅支持 trinary 地图模式')
    try:
        resolution=float(result['resolution']);origin=[float(x) for x in result['origin']]
        occupied=float(result['occupied_thresh']);free=float(result['free_thresh']);negate=int(result['negate'])
    except (ValueError,TypeError):raise ValueError('地图 YAML 数值无效') from None
    if (not all(math.isfinite(v) for v in [resolution,*origin,occupied,free]) or resolution<=0 or len(origin)!=3
            or not 0<=free<occupied<=1 or negate not in (0,1)):raise ValueError('地图 YAML 参数超出范围')
    image=result['image']
    if image.startswith('./'):image=image[2:]
    if Path(image).name!=image or not image.lower().endswith('.pgm'):raise ValueError('只接受同目录中的 PGM 地图图像')
    return {'image':image,'resolution':resolution,'origin':origin,'occupied':occupied,'free':free,'negate':negate}


def _pgm(data):
    index=0
    def token():
        nonlocal index
        while index<len(data):
            if data[index] in b' \t\r\n':index+=1;continue
            if data[index]==35:
                end=data.find(b'\n',index)
                if end<0:raise ValueError('PGM 注释格式无效')
                index=end+1;continue
            break
        start=index
        while index<len(data) and data[index] not in b' \t\r\n#':index+=1
        if start==index:raise ValueError('PGM 标头不完整')
        return data[start:index]
    try:
        magic=token();width=int(token());height=int(token());maximum=int(token())
    except (ValueError,OverflowError):raise ValueError('PGM 标头无效') from None
    if magic not in (b'P2',b'P5') or not 0<width<=8192 or not 0<height<=8192 or width*height>MAX_PIXELS or not 1<=maximum<=255:
        raise ValueError('PGM 格式或尺寸不支持')
    if magic==b'P5':
        if index>=len(data) or data[index] not in b' \t\r\n':raise ValueError('PGM 图像分隔符无效')
        index+=2 if data[index:index+2]==b'\r\n' else 1
        pixels=data[index:]
        if len(pixels)!=width*height:raise ValueError('PGM 像素长度与尺寸不一致')
        if maximum!=255:
            if any(x>maximum for x in pixels):raise ValueError('PGM 像素超出范围')
            pixels=bytes(round(x*255/maximum) for x in pixels)
    else:
        try:values=[int(token()) for _ in range(width*height)]
        except ValueError:raise ValueError('PGM 像素数据不完整') from None
        if any(x<0 or x>maximum for x in values):raise ValueError('PGM 像素超出范围')
        pixels=bytes(round(x*255/maximum) for x in values)
    return width,height,pixels


def import_ros_map(store,filename,name,request_id):
    if not isinstance(filename,str) or not NAME.fullmatch(filename) or filename.startswith('webmap_'):
        raise ValueError('请选择目录内的 ROS 地图 YAML')
    if not store.export_directory:raise ValueError('尚未配置 ROS 地图目录')
    directory=store.export_directory;yaml_path=_regular(directory,filename,32768);parsed=_yaml_map(yaml_path.read_bytes())
    image_path=_regular(directory,parsed['image'],MAX_PIXELS+32768)
    width,height,pixels=_pgm(image_path.read_bytes())
    # OccupancyGrid begins at bottom left; PGM image rows begin at top left.
    cells=[]
    for row in range(height-1,-1,-1):
        for gray in pixels[row*width:(row+1)*width]:
            probability=gray/255 if parsed['negate'] else (255-gray)/255
            cells.append(100 if probability>parsed['occupied'] else 0 if probability<parsed['free'] else -1)
    meta,png=map_resource(width,height,parsed['resolution'],parsed['origin'],'map',cells)
    return store.save_snapshot(name or filename[:-5],meta,png,request_id)
