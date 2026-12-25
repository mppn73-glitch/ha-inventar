ARG BUILD_FROM=ghcr.io/home-assistant/amd64-base-python:3.12-alpine3.20
FROM ${BUILD_FROM}

RUN apk add --no-cache font-dejavu jpeg zlib libusb tesseract-ocr tesseract-ocr-data-deu zbar poppler-utils

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

COPY app /app
WORKDIR /app

EXPOSE 8099
CMD ["python3", "-u", "/app/main.py"]
