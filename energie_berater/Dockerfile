ARG BUILD_FROM=ghcr.io/home-assistant/amd64-base-python:3.12-alpine3.20
FROM ${BUILD_FROM}

RUN apk add --no-cache tzdata
COPY server.py rechnen.py melder.py netznoe.py zwischenzertifikat.pem /app/
COPY www /app/www
WORKDIR /app

EXPOSE 8099
CMD ["python3", "-u", "/app/server.py"]
