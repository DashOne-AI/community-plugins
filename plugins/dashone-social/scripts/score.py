"""Small synth for reel scores: soft electric piano, bass, pads, plucks and drums. Needs numpy and scipy.

  from score import Mix
  m = Mix(12); beat = 60 / 96
  m.ep(60, 0, beat); m.kick(0); m.pluck(76, 4 * beat); m.out("song")      # writes song.wav

Notes are MIDI numbers, times are seconds. Put a sound on every change the viewer sees. templates/examples/scores.py has five pieces.
"""
import numpy as np
from scipy.signal import butter,sosfilt,fftconvolve
from scipy.io import wavfile
SR=48000;rng=np.random.default_rng(3);hz=lambda m:440*2**((m-69)/12)
def filt(x,f,k='low',o=2): return sosfilt(butter(o,f,k,fs=SR,output='sos'),x,axis=0)
class Mix:
    def __init__(s,D): s.D=D;s.n=int((D+3)*SR);s.dry=np.zeros((s.n,2));s.wet=np.zeros((s.n,2));s.duck=np.ones(s.n);s.fx=np.zeros((s.n,2))
    def put(s,x,t,g=1,pan=0,rev=.2,bus='dry'):
        i=int(t*SR);x=x[:max(0,s.n-i)]
        st=np.stack([x*np.cos((pan+1)*np.pi/4),x*np.sin((pan+1)*np.pi/4)],1)*g*1.4
        getattr(s,bus)[i:i+len(x)]+=st;s.wet[i:i+len(x)]+=st*rev
    def kick(s,t,g=1,duck=.55):
        n=int(.42*SR);u=np.arange(n)/SR;s.put((np.sin(2*np.pi*(46*u+2.6*(1-np.exp(-u*38))))*np.exp(-u*9)+.25*np.exp(-u*600)*rng.normal(size=n)*.3),t,.62*g,0,.02,'fx')
        i=int(t*SR);m=int(.26*SR);v=1-duck*(1-np.arange(m)/m)**1.6;e=min(s.n,i+m);s.duck[i:e]=np.minimum(s.duck[i:e],v[:e-i])
    def noise(s,t,d,lo,hi,dec,g,pan=0,rev=.15): n=int(d*SR);u=np.arange(n)/SR;s.put(filt(rng.normal(size=n),[lo,hi],'band')*np.exp(-u*dec)*np.minimum(1,u*900),t,g,pan,rev,'fx')
    def snare(s,t,g=1): s.noise(t,.22,900,5200,22,.34*g,.05,.3);n=int(.12*SR);u=np.arange(n)/SR;s.put(np.sin(2*np.pi*185*u)*np.exp(-u*32),t,.2*g,0,.1,'fx')
    def hat(s,t,g=1,d=60): s.noise(t,.12,7000,15000,d,.13*g,.25,.05)
    def rim(s,t,g=1): s.noise(t,.05,1500,3800,90,.4*g,-.2,.3)
    def ep(s,m,t,d,g=1,pan=0,rev=.25):   # soft electric piano
        n=int((d+.5)*SR);u=np.arange(n)/SR;f=hz(m);mod=np.sin(2*np.pi*f*u)*1.1*np.exp(-u*3.2)+np.sin(2*np.pi*f*14*u)*.09*np.exp(-u*16)
        x=np.sin(2*np.pi*f*u+mod)*np.exp(-u*1.15)*np.minimum(1,u*260);x*=np.where(u<d,1,np.exp(-(u-d)*14));s.put(x*(1+.12*np.sin(2*np.pi*4.6*u)),t,.115*g,pan,rev)
    def bass(s,m,t,d,g=1): n=int((d+.08)*SR);u=np.arange(n)/SR;f=hz(m);x=np.tanh(1.5*(np.sin(2*np.pi*f*u)+.32*np.sin(4*np.pi*f*u)*np.exp(-u*4)))*np.minimum(1,u*160)*np.where(u<d,np.exp(-u*.9),np.exp(-d*.9-(u-d)*45));s.put(x,t,.27*g,0,.01)
    def pad(s,ms,t,d,g=1,cut=900):
        n=int((d+1)*SR);u=np.arange(n)/SR
        for i,m in enumerate(ms):
            for de,p in((-.07,-.7),(.06,.7)):
                f=hz(m+de);x=sum(np.sin(2*np.pi*f*h*u+i*h)/h for h in range(1,8));s.put(filt(x,cut)*np.minimum(1,u/.5)*np.where(u<d,1,np.exp(-(u-d)*4)),t,.026*g,p,.5)
    def pluck(s,m,t,g=1,pan=0,rev=.35,dec=9): n=int(.9*SR);u=np.arange(n)/SR;f=hz(m);x=(np.sin(2*np.pi*f*u)+.35*np.sin(2*np.pi*3.99*f*u)*np.exp(-u*22))*np.exp(-u*dec)*np.minimum(1,u*700);s.put(x,t,.2*g,pan,rev)
    def whoosh(s,t,d,g=1,up=True):
        n=int(d*SR);u=np.arange(n)/n;z=rng.normal(size=n);x=filt(z,[300,1400],'band')*(1-u)+filt(z,[1500,6500],'band')*u if up else filt(z,[1200,5000],'band')*(1-u)+filt(z,[200,900],'band')*u;s.put(x*np.sin(np.pi*u)**2,t,.24*g,0,.35,'fx')
    def out(s,name):
        n=int(1.7*SR);u=np.arange(n)/SR;ir=filt(rng.normal(size=(n,2))*np.exp(-u*3.6)[:,None],5200);ir=filt(ir,220,'high');ir/=np.sqrt((ir**2).sum(0))
        wet=np.stack([fftconvolve(s.wet[:,c],ir[:,c])[:s.n] for c in(0,1)],1);d=s.dry.copy()
        x=(d+wet*.55)*s.duck[:,None]+s.fx;x=x[:int(s.D*SR)];x=filt(x,32,'high');x=np.tanh(x*1.5/np.percentile(abs(x),99.7)*.62);k=int(.9*SR);x[-k:]*=(np.cos(np.linspace(0,np.pi,k))*.5+.5)[:,None]
        wavfile.write(name+'.wav',SR,(x/abs(x).max()*.9*32767).astype(np.int16))
