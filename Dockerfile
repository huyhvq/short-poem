FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# ffmpeg/ffprobe là dependency hệ thống (spec §Runtime và architecture).
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Cài dependency trước để tận dụng layer cache.
COPY pyproject.toml ./
COPY pipeline ./pipeline
RUN pip install -e ".[dev]"

# COPY tường minh — KHÔNG `COPY . .` để chắc chắn .env/keys không bị bake vào image
# (wslc build có thể không đọc .dockerignore như Docker).
COPY presets ./presets
COPY fixtures ./fixtures
COPY tests ./tests
COPY audition.py ./

# Entrypoint linh hoạt: cùng một image chạy CLI, test, hoặc audition.
#   docker run --rm short-poem:latest pipeline.render poem.txt --takes 3
#   docker run --rm short-poem:latest pytest
#   docker run --rm short-poem:latest pipeline.audition
# (với compose: docker compose run --rm app pytest …)
ENTRYPOINT ["python", "-m"]
CMD ["pipeline.render", "--help"]
