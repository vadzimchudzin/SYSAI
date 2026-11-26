import ctypes, sys
from ctypes import wintypes as W
u=ctypes.windll.user32
EnumProc=ctypes.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
def text(h):
    n=u.SendMessageW(h,0x000E,0,0)
    b=ctypes.create_unicode_buffer(n+1); u.SendMessageW(h,0x000D,n+1,b); return b.value
def cls(h):
    b=ctypes.create_unicode_buffer(256); u.GetClassNameW(h,b,256); return b.value
def rect(h):
    r=W.RECT(); u.GetWindowRect(h,ctypes.byref(r)); return (r.left,r.top,r.right,r.bottom)
def tops():
    out=[]
    def cb(h,l):
        if u.IsWindowVisible(h): out.append(h)
        return True
    u.EnumWindows(EnumProc(cb),0); return out
def kids(p):
    out=[]
    def cb(h,l): out.append(h); return True
    u.EnumChildWindows(p,EnumProc(cb),0); return out
def find_top(title):
    for h in tops():
        if title in text(h): return h
cmd=sys.argv[1]
if cmd=='tops':
    for h in tops(): print(h,cls(h),repr(text(h)),rect(h))
elif cmd=='kids':
    p=find_top(sys.argv[2])
    for h in kids(p): print(h,cls(h),repr(text(h)[:80]),rect(h),'vis' if u.IsWindowVisible(h) else '')
elif cmd=='settext':
    h=int(sys.argv[2]); t=open(sys.argv[3],encoding='utf-8').read() if sys.argv[3].startswith('@') is False and False else sys.argv[3]
    if t.startswith('@'): t=open(t[1:],encoding='utf-8').read()
    u.SendMessageW(h,0x000C,0,ctypes.c_wchar_p(t)); print('ok',repr(text(h)[:60]))
elif cmd=='click':
    h=int(sys.argv[2]); u.PostMessageW(h,0x00F5,0,0); print('clicked')
elif cmd=='type':
    import time
    h=int(sys.argv[2]); t=sys.argv[3]
    if t.startswith('@'): t=open(t[1:],encoding='utf-8').read()
    for ch in t:
        if ch=='\n':
            u.PostMessageW(h,0x0100,0x0D,0); u.PostMessageW(h,0x0102,13,0); u.PostMessageW(h,0x0101,0x0D,0)
        else:
            vk=u.VkKeyScanW(ord(ch))&0xff
            u.PostMessageW(h,0x0100,vk,0); u.PostMessageW(h,0x0102,ord(ch),0); u.PostMessageW(h,0x0101,vk,0)
        time.sleep(0.02)
    print('typed',len(t))
elif cmd=='btn':
    import time
    for _ in range(60):
        p=find_top(sys.argv[2])
        if p: break
        time.sleep(0.5)
    for h in kids(p):
        if text(h)==sys.argv[3] and u.IsWindowVisible(h): u.PostMessageW(h,0x00F5,0,0); print('clicked',h); break
elif cmd=='editat':
    p=find_top(sys.argv[2]); x=int(sys.argv[3]); y=int(sys.argv[4]); t=sys.argv[5]
    for h in kids(p):
        r=rect(h)
        if cls(h) in ('Edit','ThunderRT6TextBox') and r[0]==x and r[1]==y:
            u.SendMessageW(h,0x000C,0,ctypes.c_wchar_p(t)); print('set',h,repr(text(h))); break
elif cmd=='wait':
    import time
    for _ in range(int(sys.argv[3]) if len(sys.argv)>3 else 60):
        if find_top(sys.argv[2]): print('found'); break
        time.sleep(0.5)
elif cmd=='dbl':
    p=find_top(sys.argv[2]); x=int(sys.argv[3]); y=int(sys.argv[4])
    best=None
    for h in kids(p):
        r=rect(h)
        if u.IsWindowVisible(h) and r[0]<=x<r[2] and r[1]<=y<r[3]:
            if best is None or (r[2]-r[0])*(r[3]-r[1]) < (rect(best)[2]-rect(best)[0])*(rect(best)[3]-rect(best)[1]): best=h
    r=rect(best); lx=x-r[0]; ly=y-r[1]; lp=(ly<<16)|lx
    print('target',best,cls(best))
    u.SendMessageW(best,0x0201,1,lp); u.SendMessageW(best,0x0202,0,lp)
    u.SendMessageW(best,0x0203,1,lp); u.SendMessageW(best,0x0202,0,lp)
