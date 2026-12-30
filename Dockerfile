# Optional reproducible local/container execution (Streamlit Community Cloud
# deployment does NOT use this file). Build: docker build -t meetmind-ai .
# Run: docker run -p 8501:8501 --env-file .env meetmind-ai
FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

EXPOSE 8501
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/healthz')" || exit 1
CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0", "--server.headless=true"]
