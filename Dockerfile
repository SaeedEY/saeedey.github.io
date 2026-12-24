FROM python:3.13-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

FROM base AS preview
COPY preview.py ./
USER 10001:10001
EXPOSE 8000
ENTRYPOINT ["python", "preview.py", "--host", "0.0.0.0"]

FROM base AS bot
RUN apt-get update && apt-get install -y --no-install-recommends chromium fonts-liberation \
    && rm -rf /var/lib/apt/lists/*
RUN python -m pip install --no-cache-dir "requests>=2.32,<3" "cryptography>=44,<52" "playwright>=1.50,<2"
USER 10001:10001
ENTRYPOINT ["python", "telegram-bot.py"]
