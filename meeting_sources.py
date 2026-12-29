"""Local operator-selected documents and short-lived loopback window relay."""
from __future__ import annotations

import base64
import io
import re
import secrets
import threading
import time
import zipfile
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT=37942


def frame(image):
    # Downsample the source; Pillow still applies its decompression-bomb guard.
    image.thumbnail((1440,900));image=image.convert('RGB');image.info.clear()
    buf=io.BytesIO();image.save(buf,format='PNG',compress_level=2)
    return base64.b64encode(buf.getvalue()).decode('ascii')


class _RenderedPages:
    """Indexable, on-demand presentation pages; retains source, not rendered frames."""
    def __init__(self,count,render,cleanup=None):self._count=count;self._render=render;self._cleanup=cleanup
    def __len__(self):return self._count
    def __getitem__(self,index):
        if isinstance(index,slice):return [self[i] for i in range(*index.indices(self._count))]
        if index<0:index+=self._count
        if not 0<=index<self._count:raise IndexError(index)
        return self._render(index)
    def close(self):
        cleanup,self._cleanup=self._cleanup,None
        if cleanup:cleanup()


def _validate_path(filename):
    path=Path(filename)
    if not path.is_absolute() or path.resolve()!=path or not path.is_file():raise ValueError('invalid_file')
    return path


def _office_text(path):
    """Extract text from Office Open XML without adding system dependencies."""
    with zipfile.ZipFile(path) as archive:
        names=archive.namelist();suffix=path.suffix.lower()
        if suffix=='.docx':selected=['word/document.xml'] if 'word/document.xml' in names else []
        elif suffix=='.pptx':selected=sorted((n for n in names if re.fullmatch(r'ppt/slides/slide[0-9]+\.xml',n)),key=lambda n:int(re.search(r'slide([0-9]+)',n).group(1)))
        else:selected=sorted((n for n in names if re.fullmatch(r'xl/worksheets/sheet[0-9]+\.xml',n)))
        if not selected:raise ValueError('invalid_office_document')
        parts=[]
        for name in selected:
            # OOXML is locally selected but still untrusted; refuse entity/DTD declarations.
            with archive.open(name) as source:
                xml=source.read()
            if re.search(br'<!\s*(?:DOCTYPE|ENTITY)\b',xml,re.I):raise ValueError('unsafe_office_xml')
            root=ET.fromstring(xml)
            parts.append('\n'.join(node.text or '' for node in root.iter() if node.tag.endswith('}t')))
        return '\n\n'.join(parts)


def _text_pages(text):
    rows=[]
    for line in text.splitlines() or ['']:
        while len(line)>78:rows.append(line[:78]);line=line[78:]
        rows.append(line)
    count=max(1,(len(rows)+24)//25)
    def render(i):
        from PIL import Image,ImageDraw,ImageFont
        try:font=ImageFont.truetype('DejaVuSansMono.ttf',26)
        except OSError:font=ImageFont.load_default(size=24)
        image=Image.new('RGB',(1440,900),'white')
        ImageDraw.Draw(image).multiline_text((48,44),'\n'.join(rows[i*25:(i+1)*25]),font=font,fill='black',spacing=7)
        return frame(image)
    return _RenderedPages(count,render)


def open_pages(filename):
    """Open a locally selected document as a lazy indexable sequence of PNGs."""
    path=_validate_path(filename);suffix=path.suffix.lower()
    import mimetypes
    mime=mimetypes.guess_type(path.name)[0] or ''
    if mime.startswith('text/') or suffix in ('.md','.txt','.json','.yaml','.yml','.toml','.csv'):
        return _text_pages(path.read_text('utf-8-sig'))
    if suffix in ('.docx','.pptx','.xlsx'):return _text_pages(_office_text(path))
    if suffix in ('.jpg','.jpeg','.png','.webp','.bmp','.gif','.tif','.tiff'):
        from PIL import Image
        with Image.open(path,formats=('PNG','JPEG','WEBP','BMP','GIF','TIFF')) as image:data=frame(image)
        return _RenderedPages(1,lambda i:data)
    if suffix=='.pdf':
        import sys
        from .meeting_config import path as config_path
        lib=config_path().parent/'pdf-lib'
        if lib.is_dir() and not lib.is_symlink() and str(lib) not in sys.path:sys.path.append(str(lib))
        import pypdfium2 as pdf
        doc=pdf.PdfDocument(str(path))
        def render(i):
            page=doc[i];width,height=page.get_size();bitmap=page.render(scale=min(1440/width,900/height))
            try:return frame(bitmap.to_pil())
            finally:bitmap.close();page.close()
        return _RenderedPages(len(doc),render,doc.close)
    raise ValueError('unsupported_format')


def pages(filename):
    """Compatibility adapter for legacy JSON presentation queue."""
    result=open_pages(filename)
    try:return [result[i] for i in range(len(result))]
    finally:result.close()


class Window:
    """One user gesture on the operator's computer; only the newest frame lives in RAM."""
    def __init__(self,key,port=PORT,*,tab_only=False):
        self.tab_only=tab_only
        if not re.fullmatch('[a-zA-Z0-9_-]{43}',key):raise ValueError('pairing_required')
        self.deadline=time.monotonic()+120;self.lock=threading.Lock();self.latest=None;self.closed=False;owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def setup(self):super().setup();self.connection.settimeout(3)
            def reply(self,status,data=b'',kind='text/plain'):
                self.send_response(status);self.send_header('Content-Type',kind+'; charset=utf-8');self.send_header('Content-Length',str(len(data)))
                self.send_header('Cache-Control','no-store');self.send_header('Referrer-Policy','no-referrer')
                self.send_header('Content-Security-Policy',"default-src 'none'; frame-ancestors 'none'; script-src 'self'; connect-src 'self'; style-src 'unsafe-inline'; base-uri 'none'")
                self.end_headers()
                if data:self.wfile.write(data)
            def valid(self):return 'http://'+self.headers.get('Host','')==owner.origin and not owner.ended()
            def do_GET(self):
                if not self.valid():return self.reply(403)
                if self.path=='/':
                    view=VIEW
                    if owner.tab_only:
                        view=view.replace('id=start>Escolher janela ou aba','id=start data-tab-only=true>Escolher aba autenticada')
                        view=view.replace('Abra o arquivo ou programa em uma janela separada.',
                            'Abra a página no seu navegador e confira a conta. Escolha somente a aba que deseja mostrar. Você controla a navegação. Não digite senhas durante a transmissão.')
                    return self.reply(200,view.encode(),'text/html')
                if self.path=='/window.js':return self.reply(200,Path(__file__).with_name('meeting_window.js').read_bytes(),'text/javascript')
                self.reply(404)
            def do_POST(self):
                if (not self.valid() or self.path!='/frame' or self.headers.get('Origin')!=owner.origin or not secrets.compare_digest(self.headers.get('X-Pair','').encode(),key.encode())):return self.reply(403)
                try:
                    size=int(self.headers.get('Content-Length','-1'))
                    if not 0<=size<=5_000_000:raise ValueError
                    if size:
                        from PIL import Image
                        with Image.open(io.BytesIO(self.rfile.read(size)),formats=('PNG','JPEG')) as image:
                            if image.width>1600 or image.height>1000:raise ValueError
                            payload=frame(image)
                except Exception:return self.reply(400)
                with owner.lock:
                    if owner.ended():return self.reply(410)
                    if size:owner.latest=payload;owner.deadline=time.monotonic()+5
                    else:owner.closed=True;owner.latest=None
                self.reply(204)
        self.server=ThreadingHTTPServer(('127.0.0.1',port),Handler);self.origin='http://127.0.0.1:'+str(self.server.server_port)
        threading.Thread(target=self.server.serve_forever,args=(.1,),daemon=True).start()
    def ended(self):return self.closed or time.monotonic()>self.deadline
    def take(self):
        with self.lock:
            data,self.latest=self.latest,None
            return None if self.ended() else data
    def close(self):
        self.closed=True;self.server.shutdown();self.server.server_close();self.latest=None
    def __enter__(self):return self
    def __exit__(self,*args):self.close()


VIEW="""<!doctype html><html lang=pt-BR><meta charset=utf-8><title>Apresentar no Meet</title>
<style>body{background:#0b1323;color:#edf6ff;font:18px/1.5 system-ui;max-width:640px;margin:10vh auto;padding:1em}button{cursor:pointer;padding:.8em 1em;border:0;border-radius:.6em;background:#69e4ff;font:inherit}button:disabled{opacity:.4}#end{background:#ffd399}</style>
<h1>Apresentar no Meet</h1><p>Abra o arquivo ou programa em uma janela separada. Selecione apenas o que todos na reunião podem ver. O conteúdo visual segue pelo túnel privado, sem áudio.</p>
<button id=start>Escolher janela ou aba</button> <button disabled id=end>Parar transmissão</button>
<p role=status id=status>O compartilhamento só começa após a sua escolha.</p><script src=/window.js></script></html>"""
