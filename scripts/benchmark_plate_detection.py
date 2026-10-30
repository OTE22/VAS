"""Offline detector experiment; no production DB, network, camera, or worker imports.

Use inside the installed vehicle-vision image. Reads manifest + saved vehicle crops,
reproduces the VAS JPEG/resize handoff, and compares fixed-size and sliced inference.
"""
import argparse
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import statistics
import time

from PIL import Image
import numpy as np
import torch
from ultralytics import YOLO


def overlap(a, b):
    area = max(0, min(a[2], b[2])-max(a[0], b[0])) * max(0, min(a[3], b[3])-max(a[1], b[1]))
    union = (a[2]-a[0])*(a[3]-a[1])+(b[2]-b[0])*(b[3]-b[1])-area
    return area/union if union else 0


def combine(boxes):
    kept=[]
    for box in sorted(boxes,key=lambda b:b['score'],reverse=True):
        if all(overlap(box['bbox'],other['bbox'])<=.7 for other in kept):
            kept.append(box)
        if len(kept)==3:
            break
    return kept


def regions(width,height):
    # Four tiles with 25% overlap along each axis; same image pixels, no synthetic detail.
    w,h=math.ceil(width/1.75),math.ceil(height/1.75)
    return [(x,y,x+w,y+h) for y in [0,height-h] for x in [0,width-w]]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--pause',type=float,default=.12)
    args=parser.parse_args()
    torch.set_num_threads(2);torch.set_num_interop_threads(1)
    assert torch.cuda.is_available()
    model_path=Path('/opt/vehicle-vision/models/LPR.pt')
    model=YOLO(str(model_path))
    manifest=json.loads((args.input/'manifest.json').read_text())
    args.output.mkdir(parents=True,exist_ok=True)
    (args.output/'crops').mkdir(exist_ok=True)
    for size in [640,960,1280]:
        model.predict(np.zeros((240,320,3),dtype=np.uint8),imgsz=size,device=0,half=True,conf=.25,max_det=3,verbose=False)
    results=[]
    for index,item in enumerate(manifest['items']):
        payload=(args.input/(item['id']+'.jpg')).read_bytes()
        assert hashlib.sha256(payload).hexdigest()==item['sha256']
        image=Image.open(BytesIO(payload)).convert('RGB')
        image.thumbnail((1280,1280))
        encoded=BytesIO();image.save(encoded,'JPEG',quality=95)
        image=Image.open(BytesIO(encoded.getvalue())).convert('RGB')
        for name,size,sliced in [('size640',640,False),('size960',960,False),('size1280',1280,False),('tiles640',640,True)]:
            windows=regions(*image.size) if sliced else [(0,0,*image.size)]
            boxes=[];torch.cuda.synchronize();started=time.perf_counter()
            for x,y,x2,y2 in windows:
                tile=np.asarray(image.crop((x,y,x2,y2)))[:,:,::-1].copy()
                prediction=model.predict(tile,imgsz=size,device=0,half=True,conf=.25,iou=.7,max_det=3,verbose=False)[0]
                for box in prediction.boxes:
                    a,b,c,d=[int(v) for v in box.xyxy[0].tolist()]
                    a,b,c,d=max(0,a+x),max(0,b+y),min(image.width,c+x),min(image.height,d+y)
                    if min(c-a,d-b)>=8:
                        boxes.append({'bbox':[a,b,c,d],'score':float(box.conf[0])})
            torch.cuda.synchronize()
            elapsed=round((time.perf_counter()-started)*1000,2)
            boxes=combine(boxes)
            for j,box in enumerate(boxes):
                filename=f"{index:03d}-{name}-{j}.png"
                image.crop(box['bbox']).save(args.output/'crops'/filename)
                box['crop']=filename
            results.append({'id':item['id'],'index':index,'kind':item['kind'],'variant':name,'elapsed_ms':elapsed,'boxes':boxes})
            time.sleep(max(0,args.pause))
        (args.output/'results.json').write_text(json.dumps(results,indent=2))
        if index%10==0 or index==len(manifest['items'])-1:
            print(json.dumps({'completed':index+1,'total':len(manifest['items'])}),flush=True)
    summary={}
    for name in ['size640','size960','size1280','tiles640']:
        group=[r for r in results if r['variant']==name]
        summary[name]={'missed_with_candidates':sum(bool(r['boxes']) for r in group if r['kind']=='missed'),
                       'missed_evaluated':sum(r['kind']=='missed' for r in group),
                       'controls_with_candidates':sum(bool(r['boxes']) for r in group if r['kind']=='control'),
                       'controls_evaluated':sum(r['kind']=='control' for r in group),
                       'candidate_boxes':sum(len(r['boxes']) for r in group),
                       'median_ms':round(statistics.median(r['elapsed_ms'] for r in group),2)}
    (args.output/'summary.json').write_text(json.dumps(summary,indent=2))
    (args.output/'metadata.json').write_text(json.dumps({'model_sha256':hashlib.sha256(model_path.read_bytes()).hexdigest(),
        'confidence':.25,'iou':.7,'max_det':3,'minimum_crop_side':8,'tile_overlap':.25,
        'input':'Saved vehicle JPEG, max-side1280 and JPEG95 handoff reproduced','note':'Candidate counts are not verified recall or OCR accuracy.'},indent=2))
    print(json.dumps(summary),flush=True)


if __name__=='__main__':
    main()
