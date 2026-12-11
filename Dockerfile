# Run PPI Attendance (web admin + Telegram bot) on a NAS / server.  Build:  docker build -t ppi-attendance .
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PPI_HEADLESS=1 PPI_HOME=/data TZ=Asia/Phnom_Penh PORT=8000
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY run_app.py .
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/login')" || exit 1
CMD ["python", "run_app.py"]
