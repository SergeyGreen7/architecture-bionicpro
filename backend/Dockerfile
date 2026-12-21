FROM python:3.13-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py oidc.py profiles.py reports.py report_storage.py sessions.py ./

RUN mkdir -p /app/data && chown 10001:0 /app/data && chmod 0775 /app/data

USER 10001
EXPOSE 8001
CMD ["gunicorn", "--bind", "0.0.0.0:8001", "--workers", "1", "--threads", "4", "--no-control-socket", "app:create_app()"]
