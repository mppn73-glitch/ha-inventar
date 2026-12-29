ARG BUILD_FROM=ghcr.io/home-assistant/amd64-base-python:3.12-alpine3.20
FROM ${BUILD_FROM}

RUN apk add --no-cache zbar
COPY server.py lage.py auth.py kiosk.py wastl.py online.py schank.py /app/
COPY www /app/www
WORKDIR /app

EXPOSE 8099
CMD ["python3", "-u", "/app/server.py"]
