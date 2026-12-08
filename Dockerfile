ARG BASE_IMAGE=short-poem-base:latest
FROM ${BASE_IMAGE}

WORKDIR /app

# COPY tường minh — KHÔNG `COPY . .` để chắc chắn .env/keys không bị bake vào image
# (wslc build có thể không đọc .dockerignore như Docker).
COPY pyproject.toml ./
COPY pipeline ./pipeline
COPY presets ./presets
COPY fixtures ./fixtures
COPY tests ./tests
COPY audition.py ./

# Đăng ký editable package offline từ dependencies đã có sẵn trong base image.
RUN pip install --no-deps --no-build-isolation -e .

# Entrypoint linh hoạt: cùng một image chạy CLI, test, hoặc audition.
#   docker run --rm short-poem:latest pipeline.render poem.txt --takes 3
#   docker run --rm short-poem:latest pytest
#   docker run --rm short-poem:latest pipeline.audition
# (với compose: docker compose run --rm app pytest …)
ENTRYPOINT ["python", "-m"]
CMD ["pipeline.render", "--help"]
