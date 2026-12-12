
FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y \
    fonts-noto-core \
    fonts-noto-extra \
    fontconfig \
    && rm -rf /var/lib/apt/lists/*

ENV FONT_PATH=/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY main.py .

CMD ["python", "-u", "main.py"]
