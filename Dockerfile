FROM python:3.12-slim

WORKDIR /app

COPY validate_stock.py .
COPY data/ data/
COPY stock-check_report.html sample/stock-check_report.html

# При старте контейнера отчёт генерируется заново из выгрузки
CMD ["sh", "-c", "mkdir -p report && python validate_stock.py data/stock-check.csv -o report/index.html && cd report && python -m http.server 80"]

EXPOSE 80

HEALTHCHECK --interval=10s --timeout=5s --retries=3 --start-period=5s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1/', timeout=3)"
