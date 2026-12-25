FROM python:3.11-slim
WORKDIR /app
COPY . .
RUN pip install --no-cache-dir -r service_v2/requirements.txt
ENV PYTHONUNBUFFERED=1
CMD ["python", "-m", "service_v2"]
