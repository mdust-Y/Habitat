FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOST=0.0.0.0 \
    PORT=8080

WORKDIR /app
RUN useradd --create-home --uid 10001 --user-group appuser
COPY --chown=appuser:appuser . .
RUN python -m compileall -q app.py hotel_finder

USER appuser
EXPOSE 8080
CMD ["python", "app.py"]
