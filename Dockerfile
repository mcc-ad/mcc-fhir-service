FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY data ./data
COPY scripts ./scripts

# Build deterministic zero-PHI synthetic OMOP CDM v5.4 database at image build time if absent
RUN if [ ! -f data/mcc_ad_synthetic_omop.db ]; then \
      python scripts/generate_synthetic_omop.py --patients 1200 --seed 42; \
    fi

EXPOSE 8080
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
