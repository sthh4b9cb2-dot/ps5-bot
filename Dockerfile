FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY ps5_bot ./ps5_bot
COPY config.yaml .
COPY empleo_bot ./empleo_bot
COPY empleo.yaml .
ENV PS5_BOT_STATE=/data/state.json PYTHONUNBUFFERED=1
VOLUME ["/data"]
CMD ["python", "-m", "ps5_bot", "--loop"]
