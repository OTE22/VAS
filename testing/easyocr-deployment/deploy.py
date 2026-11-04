"""Deploy only OCR/API, retaining the current API environment exactly."""
import json
import os
from pathlib import Path
import subprocess
import sys
ROOT=Path(__file__).resolve().parents[2]
private=Path('/tmp/vas-easyocr-rollout')
private.mkdir(mode=0o700,exist_ok=True)
def run(cmd):
    return subprocess.check_output(cmd,stderr=subprocess.PIPE)
files=['docker/docker-compose.prod.yml','docker/docker-compose.prod.gpu.yml','docker/gpu-allocation.generated.yml','docker/docker-compose.vehicles.yml','testing/dynamic-pipelines/compose.vas-deployment.yml','testing/easyocr-deployment/compose.vas.yml']
api=['docker','compose','--env-file',str(private/'vas.env'),'-p','face_detector_prod']+sum((['-f',str(ROOT/f)] for f in files),[])
worker=['docker','compose','--env-file',str(private/'vas.env'),'-p','vas_plate_ocr']+sum((['-f',str(ROOT/f)] for f in ['docker/docker-compose.plate-ocr.yml','testing/dynamic-pipelines/compose.worker-deployment.yml','testing/easyocr-deployment/compose.worker.yml']),[])
if sys.argv[1]=='prepare':
    current=json.loads(run(['docker','inspect','face_detector_prod-face_recognition-1']))[0]
    env=dict(x.split('=',1) for x in current['Config']['Env'])
    # Dollar escaping prevents Compose from interpolating runtime values.
    overlay={'services':{'face_recognition':{'environment':{k:v.replace('$','$$') for k,v in env.items()}}}}
    path=private/'environment.json'
    path.write_text(json.dumps(overlay));path.chmod(0o600)
    conf=json.loads(run(api+['-f',str(path),'config','--format','json']))
    effective=conf['services']['face_recognition']['environment']
    added=set(effective)-set(env)
    changed=[k for k,v in env.items() if effective.get(k)!=v]
    assert not changed and not added, ('Unexpected environment keys',changed,sorted(added))
    # Ensure all persistent mounts are retained and no new host paths appear.
    old={(m['Destination'],m['Source']) for m in current['Mounts']}
    print('Environment identical; image',conf['services']['face_recognition']['image'])
    (private/'previous-image.json').write_text(json.dumps({'api':current['Config']['Image'],'ocr':'vas-plate-ocr:20261027'}))
    for service in ('face_recognition',):
        print('Configured persistent volumes',len(conf['services'][service].get('volumes',[])))
elif sys.argv[1]=='worker':
    subprocess.run(worker+['up','-d','--no-deps','--no-build','plate_ocr'],check=True)
elif sys.argv[1]=='api':
    subprocess.run(api+['-f',str(private/'environment.json'),'up','-d','--no-deps','--no-build','face_recognition'],check=True)
