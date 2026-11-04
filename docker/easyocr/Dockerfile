FROM vas-vehicle-vision:dynamic-20261030
USER root
WORKDIR /opt/plate-ocr
COPY deps/ /opt/easyocr-deps/
COPY models/ ./models/
COPY worker.py ./worker.py
ENV PYTHONPATH=/opt/easyocr-deps PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp/ocr-home
USER 1000:1000
ENTRYPOINT []
CMD ["python", "-m", "uvicorn", "worker:app", "--host", "0.0.0.0", "--port", "8091", "--workers", "1", "--limit-concurrency", "8", "--no-access-log"]
