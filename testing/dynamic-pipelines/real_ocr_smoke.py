from pathlib import Path
import json
import worker
client=worker.app.test_client()
headers={'Authorization':'Bearer '+worker.TOKEN,'Content-Type':'image/jpeg'}
rows=[]
for name, expected in [('control_demo','G576062'),('control_text','B123456'),('control_blank',None)]:
 r=client.post('/plate?profile=en',data=Path('/samples/'+name+'.jpg').read_bytes(),headers=headers)
 assert r.status_code==200,(r.status_code,r.json)
 d=r.get_json();assert d['embedding'] is None and d['embedding_version'] is None
 text=''.join(c for line in d['plates'][0]['ocr']['lines'] for c in line['text'].upper() if c.isalnum())
 assert text==(expected or ''),(name,text,expected)
 rows.append({'sample':name,'text':text,'embedding':d['embedding'],'status':r.status_code})
print(json.dumps({'real_direct_plate_ocr':rows}))
