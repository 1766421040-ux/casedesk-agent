FROM python:3.12-slim
WORKDIR /app
COPY requirements-lock.txt .
RUN pip install --no-cache-dir -r requirements-lock.txt && useradd --create-home appuser
COPY app ./app
COPY assist ./assist
COPY workbench ./workbench
COPY review_queue/__init__.py review_queue/sampling.py review_queue/triage.py ./review_queue/
COPY relay/__init__.py relay/core.py ./relay/
RUN mkdir -p /app/data && chown -R appuser:appuser /app
USER appuser
ENV CASEDESK_DATABASE_PATH=/app/data/casedesk.sqlite3
EXPOSE 8000
CMD ["uvicorn", "workbench:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
