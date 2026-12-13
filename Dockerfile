FROM python:3.11-slim

WORKDIR /app

# Uygulama dosyalari (harici paket gerektirmez)
COPY server.py qr_svg.py mdns.py ./
COPY public ./public

ENV PYTHONUNBUFFERED=1
ENV AGDROP_PUBLIC=1
ENV PORT=7860
ENV AGDROP_MAX_FILE_MB=250

EXPOSE 7860

CMD ["python3", "server.py"]
