"""Run only inside the isolated vehicle worker test container with fake credentials.

Uses real GPU model loading/warmup, then stubs the OCR HTTP boundary to verify
routing. No camera, database, production token or live OCR access.
"""
import base64
from io import BytesIO
import json
from PIL import Image
import worker

assert worker.TOKEN == 'offline-dynamic-pipeline-test-token-00000000'
client=worker.app.test_client()
image=Image.new('RGB',(200,60),'white');buf=BytesIO();image.save(buf,'PNG');data=buf.getvalue()
headers={'Authorization':'Bearer '+worker.TOKEN,'Content-Type':'image/png'}
assert client.post('/plate',data=data).status_code==401
assert client.post('/plate?profile=invalid',data=data,headers=headers).status_code==422
assert client.post('/plate',data=b'invalid',headers=headers).status_code==422
calls=[]
def ocr(request,timeout):
    calls.append(request)
    assert request.full_url=='http://offline.invalid/recognize?profile=en'
    assert Image.open(BytesIO(request.data)).size==(200,60)
    return BytesIO(json.dumps({'lines':[{'text':'B 123456','score':.99}]}).encode())
worker.urllib.request.urlopen=ocr
# A direct plate must not invoke either detector after initialization.
def forbidden(*a,**k):raise AssertionError('Direct plate incorrectly invoked a model')
worker.plates.predict=forbidden
worker.descriptor=forbidden
response=client.post('/plate',data=data,headers=headers)
assert response.status_code==200,response.json
assert response.json['embedding'] is None and response.json['embedding_version'] is None
assert response.json['plates'][0]['ocr']['lines'][0]['text']=='B 123456'
assert len(calls)==1
assert Image.open(BytesIO(base64.b64decode(response.json['plates'][0]['crop_b64']))).size==(200,60)
worker.lock.acquire()
try: assert client.post('/plate',data=data,headers=headers).status_code==429
finally:worker.lock.release()
def unavailable(*a,**k):raise worker.urllib.error.URLError('offline')
worker.urllib.request.urlopen=unavailable
assert client.post('/plate',data=data,headers=headers).status_code==503
assert client.get('/health/ready').status_code==200
print('PASS direct plate route: authentication, input validation, OCR-only routing, no vehicle descriptor, crop retention, busy retry and recoverable OCR outage.')
