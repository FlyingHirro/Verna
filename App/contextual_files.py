"""Metadata and bounded thumbnails for existing attachment/preview flows."""
import base64
import io
from pathlib import Path
from App.verna_core import EXTENSOES_IMAGEM, EXTENSOES_VIDEO, EXTENSOES_SEM_LEITURA_AUTOMATICA


def describe(api, path, cid, name=None, register=True):
    path=Path(path).expanduser().resolve()
    if not path.is_file(): raise ValueError('Arquivo não está mais disponível')
    size=path.stat().st_size;ext=path.suffix.lower();reason='';thumbnail=None;text_preview=None
    kind='image' if ext in EXTENSOES_IMAGEM else 'video' if ext in EXTENSOES_VIDEO else 'file'
    if size>25*1024*1024: reason='Arquivo maior que 25 MB'
    elif ext in EXTENSOES_SEM_LEITURA_AUTOMATICA and ext not in EXTENSOES_VIDEO: reason='Formato sem leitura automática no backend'
    elif ext in EXTENSOES_IMAGEM:
        if ext in {'.png','.jpg','.jpeg','.webp','.bmp','.gif'}:
            try:
                from PIL import Image
                with Image.open(path) as image:
                    if image.width*image.height>16_000_000: reason='Imagem excede o limite de prévia compacta'
                    else:
                        from PIL import ImageOps
                        image=ImageOps.exif_transpose(image)
                        image.thumbnail((640,640));buffer=io.BytesIO()
                        image.convert('RGBA').save(buffer,format='PNG')
                        thumbnail='data:image/png;base64,'+base64.b64encode(buffer.getvalue()).decode()
            except Exception: reason='Imagem inválida ou indisponível'
    elif ext not in EXTENSOES_VIDEO and ext!='.pdf':
        with path.open('rb') as source:
            sample=source.read(4096)
            if b'\x00' in sample: reason='Conteúdo binário sem leitura automática'
            else:
                kind='text'
                text_preview=sample.decode('utf-8-sig',errors='replace')
                if size>len(sample): text_preview+='\n…'
    item=api._register_artifact(path,cid,None) if register else {}
    if item and name and item['name']!=name:
        from tools import workspace_store as store
        item=store.update('artifact',item['id'],{'name':name})
    return {'path':str(path),'name':name or path.name,'size':size,'extension':ext or 'texto',
            'supported':not reason,'reason':reason,'thumbnail':thumbnail,'artifact_id':item.get('id'),
            'kind':kind,'text_preview':text_preview}
