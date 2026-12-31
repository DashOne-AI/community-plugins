"""The five scores of the example films. Listen for how each change on screen has a sound, then write your own.

  python3 scores.py      writes call.wav, lock.wav, search.wav, pick.wav and race.wav in the current folder
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from score import SR, Mix, np  # noqa: E402

# call: lounge at 84, everything stops with the picture, returns with the line
b=60/84;m=Mix(16.4);C=[(38,[60,64,65,69]),(43,[59,64,65,69]),(36,[59,62,64,67]),(33,[60,64,67,71])]
def lounge(k,b0):
    r,c=C[k%4];t=b0*b
    for o,g in((0,1),(1.5,.7)):[m.ep(n,t+o*b+i*.012,1.1*b,g,(-.4+.27*i)) for i,n in enumerate(c)]
    m.bass(r,t,.9*b);m.bass(r+7,t+1.5*b,.4*b,.8);m.kick(t,.75,.3);m.rim(t+b);
    for i in range(4):m.hat(t+i*b/2+(.04 if i%2 else 0),.55 if i%2 else .8)
for k in range(4):lounge(k,k*2)
i=int(8*b*SR);f=int(.05*SR)
for a in(m.dry,m.fx):a[i:i+f]*=np.linspace(1,0,f)[:,None];a[i+f:]=0
m.pluck(76,8*b+.25,.7);m.pluck(71,8*b+.4,.7)
for x in(9.5,10.5,11.5):m.noise(x*b,.05,1800,5000,120,.22)
m.pluck(71,12*b,.6);m.pluck(78,12*b+.12,.6);m.pad([50,57,62],12.2*b,2.2,.5,500);m.whoosh(16*b-.5,.6,.7)
for k in range(3):lounge(k,16+k*2)
for h in(74,76,79,81):m.pluck(h,(16.5+(h-74)*.12)*b,.45,.3)
m.out('call')
# lock: 100 bpm, each notification adds a layer and night filters it down
b=.6;m=Mix(17.4);at=[0,4,8,12,15,18];ch=[[57,60,64,67],[53,57,60,64],[60,64,67,71],[55,59,62,64]]
for q in range(29):
    t=q*b;c=ch[(q//4)%4];lv=sum(q>=a for a in at)
    if 18<=q<22:
        if q==18:m.pad([53,57,60,64],t,2.2,1.1,700)
        continue
    for i in range(4):
        if (i%2==0 or lv>1):m.pluck(c[(q*4+i*3)%4]+12,t+i*b/4,.55 if i else .8,(-.5,.2,.5,-.1)[i])
    if lv>1 and q%2==0:m.bass(c[0]-24+(12 if c[0]<55 else 0),t,1.2*b)
    if lv>2:m.kick(t,.8,.4)
    if lv>3:m.hat(t+b/2,.9,30)
    if lv>3 and q%2:m.snare(t,.55)
    if q%4==0:m.pad([n for n in c],t,4*b,.5+.12*lv,700)
for a in at[1:5]:m.pluck(84,a*b,1,.1);m.pluck(88,a*b+.09,1,.1)
m.pluck(79,18*b,1);m.pluck(76,18*b+.16,1);m.pluck(72,18*b+.32,1);m.whoosh(22*b-.5,.6,.7);m.out('lock')
# search: 110, minor pulse, one rising note per word, chord when the letters land
b=60/110;m=Mix(15.2)
for q in range(16):
    t=q*b;m.bass((33,33,29,31)[q//4],t,.3*b,.9);m.bass((33,33,29,31)[q//4],t+.5*b,.25*b,.6);m.hat(t+b/2,.7);m.rim(t+b*.75,.5) if q%2 else 0
    if q%4==0:m.pad([(57,60,64),(57,60,64),(53,57,60),(55,59,62)][q//4],t,4*b,.6,600)
    if q>=6:m.kick(t,.85,.45)
for a,n in zip((6,8,10,11,12,13,14),(69,72,74,76,79,81,84)):m.pluck(n,a*b,1.2,0,.5,6);m.pluck(n-12,a*b,.7)
m.whoosh(15*b,1.9*b,1.3);L=18*b
for k in range(5):
    t=L+k*2*b;c=[(45,57,60,64,71),(41,57,60,64,67)][k%2];m.bass(c[0]-12,t,1.7*b);[m.ep(n,t+i*.014,1.7*b,1.1,-.4+.25*i) for i,n in enumerate(c[1:])]
    m.kick(t,1);m.snare(t+b,.7);[m.hat(t+i*b/2,.6) for i in range(4)]
m.pad([57,64,69,72],L,8*b,.9,1300);m.out('search')
# pick: 118 house, filtered while he hesitates, a click on each decision
b=60/118;m=Mix(18.2);dec=[3,7,14,18,22]
for q in range(36):
    t=q*b;hes=10<=q<14;c=[(57,60,64,67),(62,65,69,72),(55,59,62,65),(60,64,67,71)][(q//4)%4]
    if not hes:m.kick(t,1,.6);m.hat(t+b/2,1.2,28);[m.bass(c[0]-24+(12 if c[0]<58 else 0),t+o*b,.2*b,.95) for o in(.5,.75)]
    if q%2 and not hes:m.snare(t,.5)
    for o in((0,.75) if q%2==0 else (.5,)):[m.ep(n+(0 if hes else 12),t+o*b+i*.006,.22*b,.55 if hes else .95,-.4+.27*i) for i,n in enumerate(c)]
    if hes:[m.hat(t+i*b/4,.25+.1*(q-10)) for i in range(4)]
for d in dec:m.noise(d*b-.02,.05,1200,4200,130,.75);m.pluck(76 if d!=14 else 71,d*b,.8,.2)
m.whoosh(14*b-1.1,1.1,.8);m.whoosh(25*b-.45,.6,.8);m.out('pick')
# race: 92 boom bap, blue half opens on the bar
b=60/92;m=Mix(16.2)
for q in range(25):
    t=q*b;k=q//4;r,c=[(40,(59,62,66,67)),(45,(57,61,64,67)),(38,(57,61,64,66)),(43,(59,62,66,69))][k%4]
    if q%4==0:[m.ep(n,t+i*.016,2.3*b,1.1,-.4+.27*i) for i,n in enumerate(c)];m.bass(r-12 if r>41 else r,t,1.2*b);m.kick(t,1)
    if q%4==2:m.kick(t+b/2,.8);m.bass(r-12 if r>41 else r,t+b/2,.8*b,.9);[m.ep(n+12,t+.5*b,.5*b,.5) for n in c[1:3]]
    if q%2:m.snare(t,.85)
    m.hat(t,.8);m.hat(t+b*.58,.55)
for a in(3,6,9):m.noise(a*b,.04,1500,4200,140,.35)
m.pluck(74,3.5*b,.8);m.pluck(78,6*b,1);m.pluck(81,6*b+.1,1);m.whoosh(8*b-.2,1,1);m.pluck(66,13*b,.9,0,.4);m.pluck(65,13*b+.16,.9,0,.4);m.whoosh(15*b-.4,.6,.6);m.out('race')
