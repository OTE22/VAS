"""Isolated OCR pilot. Loopback only; no production queue, DB or camera access."""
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

MODELS = {key: 'easyocr-arabic_g1-en' for key in ('ar', 'en', 'latin', 'ar_en')}
DETECTOR = 'CRAFT'
MODEL_ROOT = '/opt/plate-ocr/models'
PILOT_CAMERA = 'IT-DIRECT-CAM-1'  # Compatibility default; no camera restriction.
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
        import cv2
        import torch
        import easyocr
        import numpy as np
        import hashlib
        import json
        for item in json.loads(Path(MODEL_ROOT, 'manifest.json').read_text()):
            path = Path(MODEL_ROOT, item['file'])
            assert hashlib.sha256(path.read_bytes()).hexdigest() == item['sha256']
        cv2.setNumThreads(1)
        torch.set_num_threads(2)
        if not torch.cuda.is_available() or torch.cuda.device_count() != 1:
            raise RuntimeError('Exactly one visible CUDA GPU is required.')
        torch.cuda.set_per_process_memory_fraction(.25)
        self.torch = torch
        self.reader = easyocr.Reader(['ar', 'en'], gpu=True,
            model_storage_directory=MODEL_ROOT, user_network_directory='/tmp/easyocr-user',
            download_enabled=False, verbose=False)
        self.reader.readtext(np.full((64, 320, 3), 255, dtype=np.uint8))
        torch.cuda.synchronize()
        self.gpu_name = torch.cuda.get_device_name(0)

    def infer(self, image, profile):
        import numpy as np
        started = time.monotonic()
        predictions = self.reader.readtext(np.asarray(image), detail=1,
            paragraph=False, batch_size=1, workers=0)
        if len(predictions) > 12:
            raise ValueError('Too many text regions; supply a tightly cropped plate image.')
        lines = [{'text': str(text), 'score': float(score),
                  'polygon': np.asarray(box).tolist()} for box, text, score in predictions]
        self.torch.cuda.synchronize()
        return {'profile': profile, 'effective_languages': ['ar', 'en'],
                'model': MODELS[profile], 'device': 'gpu:0', 'lines': lines,
                'review_required': True,
                'inference_ms': round((time.monotonic()-started)*1000, 2)}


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


app = FastAPI(title='VAS EasyOCR Arabic + English', lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware('http')
async def authenticate_worker(request, call_next):
    token_file = os.environ.get('VEHICLE_WORKER_TOKEN_FILE')
    if token_file and request.url.path != '/health/ready':
        from fastapi.responses import JSONResponse
        token = Path(token_file).read_text().strip()
        if len(token) < 32 or not hmac.compare_digest(request.headers.get('Authorization', ''), 'Bearer ' + token):
            return JSONResponse({'detail': 'Worker authentication required'}, status_code=401)
    return await call_next(request)


@app.get('/health/ready')
async def health():
    c = app.state.controller
    if not c.ready or (c.busy_since and time.monotonic()-c.busy_since > 30):
        raise HTTPException(503, 'OCR is unavailable or stalled.')
    return {'status': 'ready', 'device': 'gpu:0', 'gpu': c.runtime.gpu_name,
            'engine': 'easyocr-1.7.2', 'effective_languages': ['ar', 'en'],
            'models': MODELS, 'detector': DETECTOR, 'queue_depth': c.queue.qsize(),
            'queue_limit': QUEUE_SIZE, 'completed': c.completed, 'failed': c.failed}


@app.post('/recognize')
async def recognize(request: Request, profile: str = 'ar', camera: str = PILOT_CAMERA):
    if profile not in MODELS:
        raise HTTPException(422, 'Select ar_en (Arabic + English); ar, en and latin are compatibility aliases.')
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
        c.queue.put_nowait(Job(image, profile, future, time.monotonic()))
    except asyncio.QueueFull:
        image.close()
        raise HTTPException(429, 'OCR queue is full; retry later.', headers={'Retry-After': '2'})
    try:
        return await asyncio.wait_for(future, timeout=30)
    except asyncio.TimeoutError:
        # An active GPU call cannot be cancelled. The single consumer keeps its
        # slot until it finishes; queued cancelled jobs are discarded safely.
        raise HTTPException(504, 'OCR timed out.')
