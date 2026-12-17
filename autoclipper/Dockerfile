# AutoClipper web app: python -m autoclipper web, listening on $PORT (default 8000).
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    HOST=0.0.0.0 PORT=8000 DATA_DIR=/data \
    HF_HOME=/opt/models PATH=/opt/venv/bin:$PATH

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv ffmpeg fonts-dejavu-core ca-certificates libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/* \
 && python3 -m venv /opt/venv

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

# Bake the speech model and face model into the image so the first project starts quickly.
ARG WHISPER_MODEL=small
RUN python -c "from faster_whisper import WhisperModel; WhisperModel('${WHISPER_MODEL}', device='cpu', compute_type='int8')" \
 || echo "WARNING: Whisper model not downloaded at build time; it will download on first use."
RUN mkdir -p /root/.cache/autoclipper && python -c "import urllib.request as u; u.urlretrieve('https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx', '/root/.cache/autoclipper/face_detection_yunet_2023mar.onnx')" \
 || echo "WARNING: face model not downloaded at build time."

COPY autoclipper ./autoclipper
RUN mkdir -p /data
EXPOSE 8000
HEALTHCHECK CMD python -c "import os,urllib.request as u; u.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT','8000'))" || exit 1
CMD ["python", "-m", "autoclipper", "web"]
