FROM python:3.11-slim@sha256:d53230baf257e695b3d3096b8bfe47bb24ebde171eb74b9d3c5164cf017849cf
RUN groupadd -g 10001 lab && useradd -u 10001 -g lab -M lab && mkdir /state && chown lab:lab /state
WORKDIR /app
COPY app.py /app/app.py
COPY session_store.py /app/session_store.py
COPY s1_server.py /app/s1_server.py
USER 10001:10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
CMD ["python", "/app/app.py"]
