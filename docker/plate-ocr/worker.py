"""Authenticated GPU plate OCR with one Arabic/Latin recognition model."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass
from io import BytesIO
import logging
import time
import warnings
import hmac
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from PIL import Image

MODEL = 'arabic_PP-OCRv5_mobile_rec'
DETECTOR = 'PP-OCRv5_mobile_det'
MODEL_ROOT = '/opt/plate-ocr/models'
MAX_BYTES = 2 * 1024 * 1024
MAX_PIXELS = 1280 * 720
MAX_SIDE = 1280
QUEUE_SIZE = 4
QUEUE_WAIT_SECONDS = 10
MIN_JOB_INTERVAL = .25
log = logging.getLogger('plate_ocr')


def decode_crop(payload):
    """Inspect dimensions before allocating pixels; OCR accepts plate crops only."""
    if not payload or len(payload) > MAX_BYTES:
        raise ValueError('Provide a JPEG/PNG plate crop of at most 2 MB.')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(BytesIO(payload)) as source:
                width, height = source.size
                if source.format not in ('JPEG', 'PNG'):
                    raise ValueError('Only JPEG and PNG are supported.')
                if max(width, height) > MAX_SIDE or width * height > MAX_PIXELS:
                    raise ValueError('Plate crop exceeds the 1280-side / 921600-pixel limit.')
                if min(width, height) < 8:
                    raise ValueError('Plate crop is too small.')
                return source.convert('RGB')
    except (OSError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ValueError('Invalid or oversized plate crop.') from exc


class OCRRuntime:
    def __init__(self):
        import cv2, paddle, numpy as np
        from paddleocr import TextDetection, TextRecognition
        cv2.setNumThreads(1)
        if not paddle.is_compiled_with_cuda() or paddle.device.cuda.device_count() != 1:
            raise RuntimeError('Exactly one visible CUDA GPU required')
        paddle.set_device('gpu:0')
        self.paddle = paddle
        common = dict(device='gpu:0', cpu_threads=2, enable_hpi=False, use_tensorrt=False)
        self.detector = TextDetection(model_name=DETECTOR, model_dir=f'{MODEL_ROOT}/{DETECTOR}', limit_side_len=640, limit_type='max', **common)
        self.reader = TextRecognition(model_name=MODEL, model_dir=f'{MODEL_ROOT}/{MODEL}', **common)
        blank = np.full((64,320,3),255,np.uint8)
        list(self.detector.predict(blank,batch_size=1))
        list(self.reader.predict(blank,batch_size=1))
        paddle.device.synchronize()
        self.gpu_name = paddle.device.cuda.get_device_name(0)

    def infer(self, image, profile):
        import cv2, numpy as np
        start = time.monotonic()
        frame = np.asarray(image)[:,:,::-1].copy()
        boxes = list(self.detector.predict(frame,batch_size=1))[0]['dt_polys']
        if len(boxes)>12: raise ValueError('Too many text regions')
        regions=[]
        for points in sorted(boxes,key=lambda p:(float(p[:,1].mean()),float(p[:,0].mean()))):
            points=np.asarray(points,dtype=np.float32)
            if points.shape!=(4,2): continue
            w=int(max(np.linalg.norm(points[0]-points[1]),np.linalg.norm(points[2]-points[3])))
            h=int(max(np.linalg.norm(points[0]-points[3]),np.linalg.norm(points[1]-points[2])))
            if min(w,h)<2: continue
            w,h=min(w,MAX_SIDE),min(h,MAX_SIDE)
            target=np.array([[0,0],[w-1,0],[w-1,h-1],[0,h-1]],np.float32)
            regions.append((cv2.warpPerspective(frame,cv2.getPerspectiveTransform(points,target),(w,h)),points.tolist()))
        method='detected_text' if regions else 'whole_crop_fallback'
        if not regions: regions=[(frame,[[0,0],[image.width-1,0],[image.width-1,image.height-1],[0,image.height-1]])]
        lines = []
        for crop, polygon in regions:
            result = list(self.reader.predict(crop, batch_size=1))[0]
            lines.append({'text': str(result['rec_text']), 'score': float(result['rec_score']),
                          'polygon': polygon})
        raw_text = '\n'.join(line['text'] for line in lines)
        self.paddle.device.synchronize()
        return {'engine': 'paddleocr', 'model': MODEL, 'mode': 'single_raw',
                'profile': 'multilingual', 'reader_count': 1, 'lines': lines,
                'raw_text': raw_text, 'reading_status': 'text' if raw_text.strip() else 'no_text',
                'review_required': True, 'method': method, 'device': 'gpu:0',
                'inference_ms': round((time.monotonic()-start)*1000, 2)}



@dataclass
class Job:
    image: Image.Image
    profile: str
    future: asyncio.Future
    enqueued: float


class Controller:
    def __init__(self, runtime):
        self.runtime = runtime
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='plate-gpu')
        self.queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        self.ready = False
        self.completed = 0
        self.failed = 0
        self.busy_since = None
        self.last_started = 0.0

    async def initialize(self):
        self.runtime = await asyncio.get_running_loop().run_in_executor(self.pool, self.runtime)
        self.ready = True

    async def consume(self):
        loop = asyncio.get_running_loop()
        while True:
            job = await self.queue.get()
            try:
                await asyncio.sleep(max(0, MIN_JOB_INTERVAL - (time.monotonic()-self.last_started)))
                if job.future.cancelled():
                    continue
                if not self.ready:
                    job.future.set_exception(HTTPException(503, 'OCR unavailable.'))
                    continue
                if time.monotonic()-job.enqueued > QUEUE_WAIT_SECONDS:
                    job.future.set_exception(HTTPException(503, 'OCR job expired before processing.'))
                    continue
                self.busy_since = self.last_started = time.monotonic()
                result = await loop.run_in_executor(self.pool, self.runtime.infer, job.image, job.profile)
                self.completed += 1
                if not job.future.done():
                    job.future.set_result(result)
            except ValueError as exc:
                if not job.future.done():
                    job.future.set_exception(HTTPException(422, str(exc)))
            except Exception:
                self.failed += 1
                self.ready = False
                log.exception('GPU OCR failed; worker requires inspection/restart')
                if not job.future.done():
                    job.future.set_exception(HTTPException(503, 'OCR unavailable.'))
            finally:
                self.busy_since = None
                job.image.close()
                self.queue.task_done()


@asynccontextmanager
async def lifespan(app):
    controller = Controller(OCRRuntime)
    app.state.controller = controller
    await controller.initialize()
    task = asyncio.create_task(controller.consume())
    try:
        yield
    finally:
        controller.ready = False
        await controller.queue.join()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        controller.pool.shutdown(wait=True)


app = FastAPI(title='VAS PaddleOCR GPU plate reader', lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware('http')
async def authenticate_worker(request, call_next):
    if request.url.path != '/health/ready':
        from fastapi.responses import JSONResponse
        try:
            token = Path(os.environ['VEHICLE_WORKER_TOKEN_FILE']).read_text().strip()
        except (KeyError, OSError):
            return JSONResponse({'detail': 'Worker authentication unavailable'}, status_code=503)
        if len(token) < 32 or not hmac.compare_digest(request.headers.get('Authorization', ''), 'Bearer ' + token):
            return JSONResponse({'detail': 'Worker authentication required'}, status_code=401)
    return await call_next(request)


@app.get('/health/ready')
async def health():
    c = app.state.controller
    if not c.ready or (c.busy_since and time.monotonic()-c.busy_since > 30):
        raise HTTPException(503, 'OCR is unavailable or stalled.')
    return {'status': 'ready', 'engine': 'paddleocr', 'device': 'gpu:0',
            'gpu': c.runtime.gpu_name, 'model': MODEL, 'reader_count': 1,
            'mode': 'single_raw', 'detector': DETECTOR, 'queue_depth': c.queue.qsize(),
            'queue_limit': QUEUE_SIZE, 'completed': c.completed, 'failed': c.failed}


@app.post('/recognize')
async def recognize(request: Request):
    c = app.state.controller
    if not c.ready:
        raise HTTPException(503, 'OCR unavailable.')
    if c.queue.full():
        raise HTTPException(429, 'OCR queue is full; retry later.', headers={'Retry-After': '2'})
    payload = bytearray()
    async for chunk in request.stream():
        payload.extend(chunk)
        if len(payload) > MAX_BYTES:
            raise HTTPException(413, 'Plate crop exceeds 2 MB.')
    try:
        image = decode_crop(payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    future = asyncio.get_running_loop().create_future()
    try:
        c.queue.put_nowait(Job(image, 'multilingual', future, time.monotonic()))
    except asyncio.QueueFull:
        image.close()
        raise HTTPException(429, 'OCR queue is full; retry later.', headers={'Retry-After': '2'})
    try:
        return await asyncio.wait_for(future, timeout=30)
    except asyncio.TimeoutError:
        # An active GPU call cannot be cancelled. The single consumer keeps its
        # slot until it finishes; queued cancelled jobs are discarded safely.
        raise HTTPException(504, 'OCR timed out.')
