FROM python:3.11-slim

WORKDIR /app

# Install deps first for better layer caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Persist the SQLite database outside the image
VOLUME ["/app/data"]
ENV DB_PATH=/app/data/bounty.db

CMD ["python", "bot.py"]
