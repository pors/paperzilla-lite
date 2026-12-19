FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /usr/local/bin/uv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/opt/lite/.venv/bin:$PATH" \
    DATA_DIR=/data WORK_DIR=/work UV_NO_CACHE=1
WORKDIR /opt/lite
RUN mkdir /data /work && chown 10001:10001 /data /work && chmod 700 /data /work
COPY pyproject.toml uv.lock ./

FROM base AS converter
RUN uv sync --frozen --no-dev --no-install-project --extra pdf
COPY --chmod=0444 src/paperzilla_lite/converter.py /opt/lite/converter.py
USER 10001:10001
RUN test -r /opt/lite/converter.py
ENTRYPOINT ["python", "/opt/lite/converter.py"]

FROM base AS lite
ENV LITE_MODEL_DIR=/opt/lite/model OMP_NUM_THREADS=2 TOKENIZERS_PARALLELISM=false
RUN uv sync --frozen --no-dev --no-install-project --extra hybrid
COPY src/paperzilla_lite/model_files.py ./model_files.py
RUN python model_files.py
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable --extra hybrid
USER 10001:10001
EXPOSE 8765
ENTRYPOINT ["paperzilla-lite"]
CMD ["serve", "--host", "0.0.0.0"]
