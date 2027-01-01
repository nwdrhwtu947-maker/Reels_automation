"""Preserve original landscape graphics, slides and screen shares in vertical reels."""
import cv2
import numpy as np


def _text_rows(gray):
    """Detect aligned small high-contrast strokes characteristic of visible text."""
    if min(gray.shape) < 24:
        return 0, 0
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (11, 7))
    light = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, kernel)
    dark = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, kernel)
    mask = (np.maximum(light,dark) > 36).astype(np.uint8)
    n, _, stats, centers = cv2.connectedComponentsWithStats(mask, 8)
    points=[]
    for i in range(1,n):
        x,y,w,h,area = stats[i]
        if 2<=w<=28 and 4<=h<=26 and 5<=area<=170 and .10<=area/(w*h)<=.88:
            points.append((float(centers[i,0]),float(centers[i,1]),int(h)))
    rows=[]
    for x,y,h in sorted(points,key=lambda p:p[1]):
        near=next((r for r in rows if abs(r[0]-y)<=max(3,h*.36)),None)
        if near is None:
            rows.append([y,[(x,h)]])
        else:
            near[1].append((x,h))
    counts=[]
    for y, entries in rows:
        entries=sorted(entries)
        run=[]
        for x,h in entries:
            if run and x-run[-1][0]>24:
                if len(run)>=5 and run[-1][0]-run[0][0]>=32:
                    counts.append(len(run))
                run=[]
            run.append((x,h))
        if len(run)>=5 and run[-1][0]-run[0][0]>=32:
            counts.append(len(run))
    return len(counts),max(counts,default=0)


def _chart_panel(gray):
    """A chart-like panel has horizontal and vertical high contrast rules."""
    if min(gray.shape)<55:
        return False
    edges=cv2.Canny(gray,65,150)
    lines=cv2.HoughLinesP(edges,1,np.pi/180,24,minLineLength=max(25,min(gray.shape)//5),maxLineGap=5)
    if lines is None:
        return False
    horizontal=[];vertical=[]
    for x1,y1,x2,y2 in lines.reshape(-1,4):
        dx,dy=abs(int(x2)-int(x1)),abs(int(y2)-int(y1))
        if dx>35 and dy<4: horizontal.append((x1,y1,x2,y2))
        if dy>30 and dx<4: vertical.append((x1,y1,x2,y2))
    # Large bright or dark flat areas are typical of slides, charts and UI.
    if len(horizontal)<3 or len(vertical)<2:
        return False
    smooth=cv2.GaussianBlur(gray,(5,5),0)
    flat=(cv2.absdiff(gray,smooth)<4).mean()
    light=(gray>218).mean()
    dark=(gray<42).mean()
    return bool(flat>.76 and (light>.26 or dark>.60))


def has_graphics(frame, face_boxes=()):
    """Detect text-heavy or structured visuals outside the speaker's face/body.

    Face-free shots are conservatively preserved. This is a visual heuristic,
    so evaluate it on real source clips before relying on precise detection.
    """
    h,w=frame.shape[:2]
    if not face_boxes:
        return True
    sw=640
    sh=max(1,round(h*sw/w))
    gray=cv2.cvtColor(cv2.resize(frame,(sw,sh),interpolation=cv2.INTER_AREA),cv2.COLOR_BGR2GRAY)
    scale=sw/w
    # The chosen face may appear in a small picture-in-picture over a slide.
    largest=max(face_boxes,key=lambda b:b[2]*b[3])
    if largest[2]<w*.075 and largest[3]<h*.18:
        return True

    # Split the landscape into thirds and strips beyond faces. Text or charts
    # next to a speaker will be evaluated without the face texture itself.
    regions=[(0,0,sw//3,sh),(sw*2//3,0,sw,sh),
             (0,0,sw,sh//3),(0,sh*2//3,sw,sh)]
    for cx,cy,fw,fh in face_boxes:
        cx,cy,fw,fh=[v*scale for v in (cx,cy,fw,fh)]
        regions += [(0,0,max(0,int(cx-fw*.85)),sh),
                    (min(sw,int(cx+fw*.85)),0,sw,sh)]
    for x1,y1,x2,y2 in regions:
        if x2-x1<sw*.18 or y2-y1<sh*.20:
            continue
        roi=gray[y1:y2,x1:x2].copy()
        for cx,cy,fw,fh in face_boxes:
            cx,cy,fw,fh=[v*scale for v in (cx,cy,fw,fh)]
            ax=max(0,int(cx-fw*.95)-x1); bx=min(x2-x1,int(cx+fw*.95)-x1)
            ay=max(0,int(cy-fh*.85)-y1); by=min(y2-y1,int(cy+fh*.75)-y1)
            if ax<bx and ay<by:
                roi[ay:by,ax:bx]=int(np.median(roi))
        rows, longest = _text_rows(roi)
        if (rows>=2 and longest>=6) or longest>=10:
            return True
        if _chart_panel(roi):
            return True
    return False


def stable_modes(samples, total_frames, step):
    """Preserve a detected source graphic through brief detection gaps."""
    flags=np.asarray(samples,dtype=bool)
    if not len(flags):
        return np.ones(total_frames,dtype=bool)
    held=flags.copy()
    for i,flag in enumerate(flags):
        if flag:
            held[max(0,i-1):min(len(flags),i+2)]=True
    return held[np.minimum(np.arange(total_frames)//max(1,step),len(held)-1)]


def fit_original(frame, width=1080, height=1920):
    """Full source rectangle plus restrained blurred background and caption space."""
    h,w=frame.shape[:2]
    # Fit the entire source inside the upper content area so captions never hide a slide.
    max_w=width-32
    max_h=round(height*.54)
    scale=min(max_w/w,max_h/h)
    fw,fh=max(2,round(w*scale)),max(2,round(h*scale))
    preview=cv2.resize(frame,(48,72),interpolation=cv2.INTER_AREA)
    preview=cv2.GaussianBlur(preview,(11,11),0)
    base=cv2.resize(preview,(width,height),interpolation=cv2.INTER_LINEAR)
    base=(base.astype(np.float32)*.24).astype(np.uint8)
    # Put source center at 38% of the reel height; lower-third captions retain space.
    x=(width-fw)//2
    y=max(round(height*.08),round(height*.38-fh/2))
    fitted=cv2.resize(frame,(fw,fh),interpolation=cv2.INTER_AREA if scale<1 else cv2.INTER_LINEAR)
    base[y:y+fh,x:x+fw]=fitted
    return base
