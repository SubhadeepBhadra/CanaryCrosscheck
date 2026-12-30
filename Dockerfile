FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home runner && mkdir /data && chown runner /data
COPY canarycrosscheck ./canarycrosscheck
USER runner
ENV CANARY_DATA=/data PYTHONDONTWRITEBYTECODE=1
EXPOSE 8000
CMD ["sh", "-c", "exec python -m uvicorn canarycrosscheck.api:create_app --factory --host 0.0.0.0 --port \"${PORT:-8000}\" --workers 1"]
