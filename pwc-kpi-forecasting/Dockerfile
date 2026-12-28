# Runs every pipeline step except AutoML itself. The configuration is part of the image, so
# a digest pins the code, the settings and the acceptance gates together.
FROM mcr.microsoft.com/azurelinux/base/python:3.12@sha256:1c2474330800aa8e2d29a823d4efbf55100360284a5823dd5fd74a14c10d6c37

WORKDIR /app
COPY requirements-runtime.lock pyproject.toml ./
RUN python3 -m pip install --no-cache-dir --require-hashes --only-binary :all: -r requirements-runtime.lock
COPY src ./src
COPY config ./config
# Uses the setuptools from the lock file, so nothing unpinned is downloaded.
RUN python3 -m pip install --no-cache-dir --no-deps --no-build-isolation . && rm -rf src build
# Azure ML starts commands in its own folder, so the configuration path is absolute.
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PWC_CONFIG_ROOT=/app/config
CMD ["pwc-kpi-forecast", "--help"]
