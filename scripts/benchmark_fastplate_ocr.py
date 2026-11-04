"""Offline CCT-XS CPU replay on original camera crops and recreated controls."""
import argparse,base64,hashlib,html,json,statistics,time,unicodedata
from pathlib import Path

def key(text):
 return ''.join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in unicodedata.normalize('NFKC',text).upper() if not c.isspace())

def main():
 from fast_plate_ocr import LicensePlateRecognizer
 import onnxruntime as ort
 from PIL import Image,ImageDraw,ImageFont
 ap=argparse.ArgumentParser()
 for x in ('model','config','input','baseline','output'):ap.add_argument('--'+x,type=Path,required=True)
 args=ap.parse_args();args.output.mkdir(parents=True,exist_ok=True)
 options=ort.SessionOptions();options.intra_op_num_threads=2;options.inter_op_num_threads=1
 model=LicensePlateRecognizer(onnx_model_path=args.model,plate_config_path=args.config,device='cpu',sess_options=options)
 baseline=json.loads(args.baseline.read_text());manifest={r['id']:r for r in json.loads((args.input/'manifest.json').read_text())}
 rows=[]
 for item in baseline:
  name=item['id'];ref=item['reference']
  if item['kind']=='synthetic_control':
   im=Image.new('RGB',(560,120),'white');ImageDraw.Draw(im).text((24,22),ref,fill='black',font=ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',52))
  else:
   p=args.input/(name+'.jpg');assert hashlib.sha256(p.read_bytes()).hexdigest()==manifest[name]['sha256'];im=Image.open(p).convert('RGB')
  path=args.output/(name+'.png');im.save(path)
  start=time.perf_counter();prediction=model.run(str(path))[0];elapsed=(time.perf_counter()-start)*1000
  text=prediction.plate
  row={'id':name,'kind':item['kind'],'reference':ref,'text':text,'exact':key(text)==key(ref) if ref is not None else None,'elapsed_ms':round(elapsed,2),'baseline':{p:'\n'.join(l['text'] for l in o['lines']) for p,o in item['outputs'].items()}}
  rows.append(row);print(json.dumps(row,ensure_ascii=False),flush=True)
 labeled=[r for r in rows if r['kind']=='saved_camera' and r['reference'] is not None]
 summary={'model':'cct-xs-v2-global-model','provider':'CPUExecutionProvider','threads':2,'samples':len(rows),'camera_reference_count':len(labeled),'camera_reference_exact':sum(r['exact'] for r in labeled),'median_ms':round(statistics.median(r['elapsed_ms'] for r in rows),2),'model_bytes':args.model.stat().st_size,'model_sha256':hashlib.file_digest(open(args.model,'rb'),'sha256').hexdigest(),'blank_nonempty':sum(bool(r['text']) for r in rows if r['kind']=='negative_control' or r['id']=='blank'),'synthetic_controls':[r for r in rows if r['kind']=='synthetic_control'],'note':'Only three camera references. Synthetic foreign formats are not field validation. Whitespace and decimal digit forms normalized; punctuation/accents preserved. No confidence filtering or automatic confirmation.'}
 (args.output/'results.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2));(args.output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
 esc=lambda v:html.escape(str(v if v is not None else 'Unlabeled'))
 cells=[]
 for r in rows:
  image=base64.b64encode((args.output/(r['id']+'.png')).read_bytes()).decode()
  cells.append('<tr><td><img src="data:image/png;base64,'+image+'"><br>'+esc(r['id'])+'</td>'+''.join('<td dir="auto">'+esc(t)+'</td>' for t in [r['reference'],r['baseline']['ar'],r['baseline']['en'],r['text'],r['exact']])+'</tr>')
 (args.output/'report.html').write_text('<!doctype html><meta charset="utf-8"><title>FastPlateOCR local test</title><style>body{background:#101923;color:#eef;font:16px system-ui;padding:24px}td,th{border:1px solid #567;padding:12px;white-space:pre-wrap}table{border-collapse:collapse}img{max-width:260px;max-height:110px}</style><h1>FastPlateOCR CCT-XS: local CPU test</h1><p>Offline original-crop comparison; no production changes. Raw predictions, not confirmed plate identities.</p><pre>'+esc(json.dumps(summary,ensure_ascii=False,indent=2))+'</pre><table><tr><th>Image</th><th>Reference</th><th>Arabic OCR</th><th>English OCR</th><th>CCT-XS</th><th>Exact</th></tr>'+''.join(cells)+'</table>')
 print(json.dumps({k:v for k,v in summary.items() if k!='synthetic_controls'}),flush=True)
if __name__=='__main__':main()
