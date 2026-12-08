FROM python:3.12-slim-bookworm AS media
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*

FROM media AS toolchain
RUN apt-get update && apt-get install -y --no-install-recommends g++ make cmake libeigen3-dev nlohmann-json3-dev nodejs && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements*.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt

FROM toolchain AS test
COPY . .
RUN cmake -S . -B /build && cmake --build /build -j 2
ENV PAN_CORE=/build/pan_core
CMD ["python", "-m", "pytest", "-q"]

FROM media AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PAN_CORE=/usr/local/bin/pan_core DATA_DIR=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=test /build/pan_core /usr/local/bin/pan_core
COPY app ./app
COPY static ./static
ARG APP_REVISION=local
ENV APP_REVISION=$APP_REVISION
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
