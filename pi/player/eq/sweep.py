"""Play log sweeps on a pcm and record all 8 channels (6 mics + the HAT loopback): sweep.py OUT.npz [pcm] [sweep, steps or max]
steps and max play short tones up to full level instead, to hear and measure where it distorts. Loud."""
import subprocess,sys,time,numpy as np
R=48000; T=8.0; f0,f1=35.,20000.; dev=sys.argv[2] if len(sys.argv)>2 else "dmixer"
t=np.arange(int(T*R))/R; L=np.log(f1/f0); s=np.sin(2*np.pi*f0*T/L*(np.exp(t*L/T)-1))
n=int(.05*R); w=np.ones(len(s)); w[:n]=np.linspace(0,1,n); w[-n:]=np.linspace(1,0,n); s*=w
lv=[.05,.15]; g=np.zeros(int(.8*R)); what=sys.argv[3] if len(sys.argv)>3 else "sweep"
FQ=[100,200,400,1000,2500]; DB=[-24,-18,-12,-9,-6,-3,0]; n1=int(.25*R); marks=[]
def tones(dbs):
    out=[g]; pos=len(g)
    for db in dbs:
        for f in FQ:
            e=np.ones(n1); e[:480]=np.linspace(0,1,480); e[-480:]=e[:480][::-1]
            out.append(np.sin(2*np.pi*f*np.arange(n1)/R)*e*10**(db/20)*.999); marks.append((pos,f,db)); pos+=n1
            out.append(np.zeros(2400)); pos+=2400
    return np.concatenate(out+[g])
x=np.concatenate([g]+[np.concatenate([s*a,g]) for a in lv]) if what=="sweep" else tones(DB if what=="steps" else [-6,-3,0])
tmp="/dev/shm/rec.raw"
rec=subprocess.Popen(["arecord","-q","-D","hw:seeed8micvoicec","-f","S32_LE","-c","8","-r",str(R),"-t","raw","--buffer-time=500000","-d",str(int(len(x)/R)+3),tmp],stderr=subprocess.PIPE)
time.sleep(1.0); open("/dev/shm/play.raw","wb").write((np.repeat(x[:,None],2,1)*32767).astype("<i2").tobytes())
p=subprocess.run(["aplay","-q","-D",dev,"-f","S16_LE","-r",str(R),"-c","2","-t","raw","--buffer-time=500000","/dev/shm/play.raw"],stderr=subprocess.PIPE)
print("play",p.stderr.decode()[:200],"rec",rec.communicate()[1].decode()[:200])
d=(np.fromfile(tmp,"<i4").reshape(-1,8)/2**31).astype(np.float32); import os; os.remove(tmp); os.remove("/dev/shm/play.raw")
np.savez_compressed(sys.argv[1],d=d,s=s.astype(np.float32),lv=lv,marks=np.array(marks,dtype=float)); print(what,d.shape,"peak per channel",np.round(abs(d).max(0),3))
