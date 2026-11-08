FROM python:3.11-slim

# libreoffice-writer : DOCX -> PDF (preview)
# poppler-utils      : PDF -> PNG (pdftoppm)
# fonts-liberation   : Times New Roman o'rnini bosadi (metrik mos)
# fonts-dejavu       : Kirill/o'zbek harflari uchun zaxira shrift + watermark
# ffmpeg             : Telegram ovozli xabarini (OGG/Opus) WAV ga o'girish (AI ovoz qismi)
RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice-writer \
    libreoffice-core \
    poppler-utils \
    fonts-dejavu \
    fonts-dejavu-core \
    fonts-liberation \
    fontconfig \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && fc-cache -f

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /tmp/.config/libreoffice /tmp/obj && chmod -R 777 /tmp/.config /tmp/obj

ENV HOME=/tmp
ENV PYTHONUNBUFFERED=1

CMD ["python", "bot.py"]
