"""Local PaddleOCR-VL-1.5 replay; run offline in a disposable CUDA container.

Uses official OCR prompt, original camera JPEGs, and recreated synthetic controls.
No camera, database, API, credentials, or automatic associations.
"""
import argparse, base64, hashlib, html, json, statistics, time, unicodedata
from pathlib import Path

def key(text):
    return ''.join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in unicodedata.normalize('NFKC',text).upper() if not c.isspace())

def main():
    ap=argparse.ArgumentParser()
    for name in ('model','input','baseline','output'): ap.add_argument('--'+name,type=Path,required=True)
    args=ap.parse_args()
    import torch, transformers
    from PIL import Image, ImageDraw, ImageFont
    from transformers import AutoProcessor, AutoModelForImageTextToText
    assert torch.cuda.is_available(), 'CUDA required; no silent CPU fallback'
    torch.set_num_threads(2)
    torch.cuda.set_per_process_memory_fraction(.35)
    model=AutoModelForImageTextToText.from_pretrained(args.model,local_files_only=True,dtype=torch.bfloat16,attn_implementation='sdpa').to('cuda').eval()
    processor=AutoProcessor.from_pretrained(args.model,local_files_only=True)
    baseline=json.loads(args.baseline.read_text())
    manifest={x['id']:x for x in json.loads((args.input/'manifest.json').read_text())}
    args.output.mkdir(parents=True,exist_ok=True)
    rows=[]
    # Controls first make failures visible promptly; order is recorded.
    baseline.sort(key=lambda x:x['kind']!='synthetic_control')
    for item in baseline:
        identity=item['id']; reference=item['reference']
        if item['kind']=='synthetic_control':
            image=Image.new('RGB',(560,120),'white')
            ImageDraw.Draw(image).text((24,22),reference,fill='black',font=ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',52))
        else:
            p=args.input/(identity+'.jpg')
            assert hashlib.sha256(p.read_bytes()).hexdigest()==manifest[identity]['sha256']
            image=Image.open(p).convert('RGB')
        image.save(args.output/(identity+'.png'))
        messages=[{'role':'user','content':[{'type':'image','image':image},{'type':'text','text':'OCR:'}]}]
        torch.cuda.synchronize();start=time.perf_counter();torch.cuda.reset_peak_memory_stats()
        inputs=processor.apply_chat_template(messages,add_generation_prompt=True,tokenize=True,return_dict=True,return_tensors='pt',images_kwargs={'size':{'shortest_edge':processor.image_processor.size['shortest_edge'],'longest_edge':1280*28*28}}).to(model.device)
        with torch.inference_mode():
            outputs=model.generate(**inputs,max_new_tokens=64,do_sample=False)
        torch.cuda.synchronize();elapsed=(time.perf_counter()-start)*1000
        generated=outputs[0][inputs['input_ids'].shape[-1]:]
        text=processor.decode(generated,skip_special_tokens=True).strip()
        row={'id':identity,'kind':item['kind'],'reference':reference,'text':text,
             'exact':key(text)==key(reference) if reference is not None else None,
             'elapsed_ms':round(elapsed,2),'peak_allocated_mib':round(torch.cuda.max_memory_allocated()/2**20,1),
             'peak_reserved_mib':round(torch.cuda.max_memory_reserved()/2**20,1),
             'generated_tokens':len(generated),'hit_token_limit':len(generated)>=64,
             'baseline':{p:'\n'.join(l['text'] for l in o['lines']) for p,o in item['outputs'].items()}}
        rows.append(row);(args.output/'results.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2))
        print(json.dumps(row,ensure_ascii=False),flush=True)
        time.sleep(.25)
    camera=[r for r in rows if r['kind']=='saved_camera']; labeled=[r for r in camera if r['reference'] is not None]
    summary={'model':'PaddlePaddle/PaddleOCR-VL-1.5','torch':torch.__version__,'transformers':transformers.__version__,
             'samples':len(rows),'camera_crops':len(camera),'camera_references':len(labeled),
             'camera_reference_exact':sum(r['exact'] for r in labeled),'camera_nonempty':sum(bool(r['text']) for r in camera),
             'median_ms':round(statistics.median(r['elapsed_ms'] for r in rows),2),'max_ms':max(r['elapsed_ms'] for r in rows),
             'peak_allocated_mib':max(r['peak_allocated_mib'] for r in rows),'peak_reserved_mib':max(r['peak_reserved_mib'] for r in rows),
             'token_limit_hits':sum(r['hit_token_limit'] for r in rows),
             'synthetic_controls':[{'id':r['id'],'expected':r['reference'],'actual':r['text'],'exact':r['exact']} for r in rows if r['kind']=='synthetic_control'],
             'limitations':'Only three labeled camera crops. Controls are synthetic. Timing includes processor and generation, excludes model load and queueing. Raw OCR, not automatic confirmation.'}
    (args.output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    esc=lambda x:html.escape(str(x if x is not None else 'Unlabeled'))
    cells=[]
    for r in rows:
        data=base64.b64encode((args.output/(r['id']+'.png')).read_bytes()).decode()
        cells.append('<tr><td><img src="data:image/png;base64,'+data+'"><br>'+esc(r['id'])+'</td>'+''.join('<td dir="auto">'+esc(t)+'</td>' for t in [r['reference'],r['baseline']['ar'],r['baseline']['en'],r['text'],r['exact'],r['elapsed_ms']])+'</tr>')
    (args.output/'report.html').write_text('<!doctype html><meta charset="utf-8"><title>Local plate VLM test</title><style>body{background:#101923;color:#eef;font:16px system-ui;padding:24px}table{border-collapse:collapse}td,th{border:1px solid #567;padding:12px;white-space:pre-wrap}img{max-width:260px;max-height:120px}</style><h1>PaddleOCR-VL-1.5: local plate test</h1><p>Offline inference. Original crops, no enhancement or plate-specific prompt. More returned text does not prove more accurate readings. No production changes.</p><pre>'+esc(json.dumps(summary,ensure_ascii=False,indent=2))+'</pre><table><tr><th>Image</th><th>Reference</th><th>Arabic OCR</th><th>English OCR</th><th>VLM</th><th>Exact reference match</th><th>ms</th></tr>'+''.join(cells)+'</table>')
    print(json.dumps(summary,ensure_ascii=False),flush=True)
if __name__=='__main__':main()
