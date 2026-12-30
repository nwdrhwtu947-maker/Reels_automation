"""Roman Hindi captions and sparse, synthetic non-musical accents."""
import re
import wave
import unicodedata
import numpy as np

LEX = dict(x.split(':') for x in """
है:hai हैं:hain हूँ:hoon हो:ho था:tha थी:thi थे:the मैं:main में:mein ये:ye यह:yeh वो:woh वह:woh
और:aur नहीं:nahi हाँ:haan क्या:kya क्यों:kyun कैसे:kaise कहाँ:kahan कहां:kahan यहाँ:yahan यहां:yahan
आप:aap आपको:aapko अपने:apne आपका:aapka हम:hum हमसे:humse तुम:tum मुझे:mujhe बहुत:bahut
आज:aaj भी:bhi सिर्फ:sirf आपसे:aapse एक:ek इसे:ise इससे:isse के:ke की:ki का:ka लिए:liye
जो:jo तो:to पर:par से:se को:ko कि:ki करना:karna कर:kar करवा:karwa रहे:rahe रही:rahi जाएगा:jayega
सकते:sakte लेने:lene आना:aana चाहिए:chahiye जयपुर:Jaipur आनंद:Anand इंटीरियर:Interior
पीवीसी:PVC पेंट:paint ऑप्शन:option बेटर:better प्रीमियम:premium फ्लूटेड:fluted पैनल:panel पैनल्स:panels
बिजनेस:business वीडियो:video रील:reel पैसा:paisa पैसे:paise ज़िंदगी:zindagi ज़िन्दगी:zindagi
अगर:agar लेकिन:lekin अपना:apna अपनी:apni अब:ab जब:jab फिर:phir या:ya सबसे:sabse
""".split())
CON = dict(zip('कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसहळ','k kh g gh n ch chh j jh n t th d dh n t th d dh n p ph b bh m y r l v sh sh s h l'.split()))
VOW = dict(zip('अआइईउऊऋएऐओऔऑािीुूृेैोौॉंँः','a aa i ee u oo ri e ai o au o a i i u oo ri e ai o au o n n h'.split()))
def _word(m):
    word=m.group()
    if word in LEX:
        return LEX[word]
    out=''
    for i,c in enumerate(word):
        nxt=word[i+1:i+2]
        if c in CON:
            out+=CON[c]
            if nxt in CON or nxt in ('ं','ँ'):
                out+='a'
        elif c in VOW:
            out+=VOW[c]
        elif c=='़':
            out=out.removesuffix(CON.get(word[i-1],''))+{'फ':'f','ज':'z','ड':'d','ढ':'dh','क':'q'}.get(word[i-1],CON.get(word[i-1],''))
            if nxt in CON:
                out+='a'
        elif c not in '्':
            raise ValueError('Review unsupported caption character '+repr(c))
    return out

def roman(text):
    s=unicodedata.normalize('NFC',text or '').translate(str.maketrans('०१२३४५६७८९।॥','0123456789..'))
    s=re.sub(r'[ऀ-ॿ]+',_word,s)
    if any('DEVANAGARI' in unicodedata.name(c,'') for c in s):
        raise ValueError('Caption needs Roman spelling')
    return s

def accents(cards,duration,path):
    rate=48000
    data=np.zeros(round(rate*duration))
    rng=np.random.default_rng(117)
    last=-5
    count=0
    for card in cards:
        start=card['start']
        if start-last<3.6 or card.get('quiet'):
            continue
        kind=count%3
        at=card['words'][-1]['s'] if kind==1 else start
        idx=int(rate*at)
        if idx<0 or idx>=len(data):
            continue
        t=np.arange(min(int(rate*.24),len(data)-idx))/rate
        if kind==0:
            sig=np.sin(2*np.pi*(79*t+3*(1-np.exp(-50*t))))*np.exp(-21*t)
        elif kind==1:
            sig=np.sin(2*np.pi*(410*t+4*(1-np.exp(-90*t))))*np.exp(-58*t)
        else:
            noise=rng.standard_normal(len(t))
            sig=noise
            sig=np.convolve(sig,np.ones(min(20,len(t)))/5,'same')*np.sin(np.pi*t/.24)**3
        sig*=np.minimum(t/.004,1)*np.minimum(t[::-1]/.02,1)
        data[idx:idx+len(t)]+=sig*[.085,.038,.048][kind]/max(.1,np.max(abs(sig)))
        last=at
        count+=1
    with wave.open(str(path),'wb') as f:
        f.setparams((1,2,rate,0,'NONE',''))
        f.writeframes((data*32767).astype('<i2').tobytes())

MIX='[0:a][1:a]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.96:level=false:latency=true[a]'
