"""Capture a single native window on the agent host. Never crop the desktop."""
from __future__ import annotations

import io
import os
from pathlib import Path
import subprocess
import sys
import time


def host_spec(args):
    if args['action']=='folder':
        path=Path(args['path'])
        if not path.is_absolute() or not path.is_dir():raise ValueError('invalid_folder')
        return dict(kind='host',path=str(path.resolve(strict=True)))
    pid,wid=args['pid'],args['window_id']
    if not all(type(n) is int and 0<n<2**32 for n in (pid,wid)):raise ValueError('invalid_window')
    return dict(kind='host',pid=pid,window_id=wid)


def _frame(image):
    image.thumbnail((1440,900))
    output=io.BytesIO();image.save(output,format='PNG',compress_level=1)
    return output.getvalue()


def _windows(spec):
    import ctypes
    from ctypes import wintypes
    from PIL import ImageGrab
    u=ctypes.windll.user32
    hwnd=wintypes.HWND(spec['window_id']);pid=wintypes.DWORD()
    def check():
        u.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
        if (pid.value!=spec['pid'] or not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd)
                or u.GetAncestor(hwnd,2)!=hwnd.value or u.GetDesktopWindow()==hwnd.value):
            raise ValueError('source_lost')
    while True:
        check();image=ImageGrab.grab(window=hwnd.value);check()
        yield _frame(image)


def _x11(spec):
    from Xlib import X, display
    from Xlib.ext import composite
    from PIL import Image
    import psutil
    d=display.Display();root=d.screen().root
    def prop(w,key):
        obj=w.get_full_property(d.intern_atom(key),X.AnyPropertyType)
        return list(obj.value) if obj else []
    def clients():return prop(root,'_NET_CLIENT_LIST')
    def window_pid(w):
        # XRes is server-side and works even for older clients without EWMH metadata.
        if d.has_extension('X-Resource'):
            from Xlib.ext import res
            ids=d.res_query_client_ids([dict(client=w.id,mask=res.LocalClientPIDMask)]).ids
            return [n for entry in ids for n in entry.value]
        return prop(w,'_NET_WM_PID')
    def match(w,pid):
        return (w.id in clients() and w.id!=root.id and window_pid(w)==[pid]
                and w.get_attributes().map_state==X.IsViewable and not w.get_wm_transient_for())
    app=None
    try:
        if 'path' in spec:
            previous=set(clients())
            # A private bus prevents reusing another Thunar window or navigating its tabs.
            app=subprocess.Popen(['dbus-run-session','--','thunar',spec['path']],stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
            end=time.monotonic()+8
            while time.monotonic()<end:
                if app.poll() is not None:raise ValueError('folder_unavailable')
                children=psutil.Process(app.pid).children(recursive=True)
                ids={c.pid for c in children if c.name().lower()=='thunar'}
                found=[]
                for wid in set(clients())-previous:
                    w=d.create_resource_object('window',wid)
                    for pid in ids:
                        if match(w,pid) and 'thunar' in [s.lower() for s in w.get_wm_class() or ()]:found.append((w,pid))
                if len(found)==1:
                    win,pid=found[0];time.sleep(.35);break
                time.sleep(.1)
            else:raise ValueError('folder_unavailable')
        else:
            win=d.create_resource_object('window',spec['window_id']);pid=spec['pid']
        if not match(win,pid):raise ValueError('window_mismatch')
        owner=psutil.Process(pid)
        if owner.uids().effective!=os.geteuid() or owner.name().lower() in ('chrome','chromium','firefox','xfdesktop','xfce4-panel'):
            raise ValueError('invalid_window')
        if not d.has_extension('Composite'):raise ValueError('no_composite')
        d.composite_query_version();win.composite_redirect_window(composite.RedirectAutomatic);d.sync()
        mask=X.StructureNotifyMask;win.change_attributes(event_mask=mask)
        while owner.is_running() and match(win,pid):
            while d.pending_events():
                if d.next_event().type in (X.DestroyNotify,X.UnmapNotify):return
            pix=win.composite_name_window_pixmap()
            try:
                g=pix.get_geometry()
                if g.depth not in (24,32) or g.width*g.height>16777216:raise ValueError('unsupported_window')
                raw=pix.get_image(0,0,g.width,g.height,X.ZPixmap,0xffffffff)
                image=Image.frombytes('RGB',(g.width,g.height),raw.data,'raw','BGRX')
            finally:pix.free()
            if not match(win,pid):return
            yield _frame(image)
    finally:
        d.close()
        if app and app.poll() is None:
            import signal
            try:os.killpg(app.pid,signal.SIGTERM);app.wait(timeout=2)
            except (ProcessLookupError,subprocess.TimeoutExpired):pass


def host_frames(spec,cancel):
    if os.name=='nt':
        if 'path' in spec:raise ValueError('use_explorer_window')
        yield from _windows(spec);return
    import json
    from hermes_constants import get_hermes_home
    from bots.desktop import runtime,lease
    epoch=lease.assert_agent_may_act().epoch
    env=runtime.desktop_env()
    if not env.get('DISPLAY') and 'path' in spec and runtime.status().installed:
        runtime.start();env=runtime.desktop_env()
    if not env.get('DISPLAY','').startswith(':'):raise ValueError('no_host_display')
    if cancel.is_set():return
    # Never mutate the meeting process DISPLAY or pass its secrets to GUI programs.
    keys=('DISPLAY','XAUTHORITY','HOME','LANG','PATH','USER','XDG_CONFIG_HOME','XDG_DATA_HOME',
          'XDG_CACHE_HOME','XDG_RUNTIME_DIR','XDG_SESSION_TYPE','TMPDIR','LC_ALL')
    child_env={k:env[k] for k in keys if k in env}
    lib=Path(get_hermes_home())/'meet2'/'x11-lib'
    with subprocess.Popen([sys.executable,'-I',str(Path(__file__).resolve()),str(lib)],env=child_env,
                          stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as p:
        try:
            p.stdin.write(json.dumps(spec).encode()+b'\n');p.stdin.flush()
            while not cancel.is_set():
                if lease.assert_agent_may_act().epoch!=epoch:raise ValueError('desktop_busy')
                p.stdin.write(b'1');p.stdin.flush()
                size=int.from_bytes(p.stdout.read(4),'big')
                if not 0<size<=6000000:raise ValueError('source_lost')
                raw=p.stdout.read(size)
                if len(raw)!=size or lease.assert_agent_may_act().epoch!=epoch:raise ValueError('source_lost')
                yield raw
        finally:
            p.stdin.close()
            try:p.wait(timeout=3)
            except subprocess.TimeoutExpired:p.terminate()


if __name__=='__main__':
    import json
    sys.path.append(sys.argv[1])
    frames=_x11(json.loads(sys.stdin.buffer.readline()))
    try:
        while sys.stdin.buffer.read(1):
            data=next(frames);sys.stdout.buffer.write(len(data).to_bytes(4,'big')+data);sys.stdout.buffer.flush()
    finally:frames.close()
