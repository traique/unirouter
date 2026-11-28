FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY main.py docker-entrypoint.sh ./
COPY unirouter ./unirouter
# App chạy bằng user thường (uid 10001). Entrypoint sửa quyền thư mục data đã mount rồi mới hạ quyền.
RUN useradd --create-home --uid 10001 unirouter && mkdir -p /app/data && chown -R unirouter:unirouter /app/data \
    && chmod +x /app/docker-entrypoint.sh
ENV DATA_DIR=/app/data PORT=20128 PYTHONUNBUFFERED=1
VOLUME /app/data
EXPOSE 20128
HEALTHCHECK --interval=60s --timeout=5s --start-period=15s \
  CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:%s/health'%os.environ.get('PORT','20128'),timeout=4)" || exit 1
ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["python", "main.py"]
