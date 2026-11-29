# Foosball Challenge - Hugging Face Docker Space
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Hugging Face runs Spaces as user 1000; the app writes data.json, faces/ and prev_data/ here
RUN useradd -m -u 1000 user && mkdir -p /app && chown user:user /app
WORKDIR /app

# Dependencies first so rebuilds are cached when only code changes
COPY --chown=user:user requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=user:user . /app
USER user

# Download the face models at build time (fails the build if the download fails)
RUN python -c "import face_engine as f; [f._model_path(k) for k in f.MODEL_FILES]"

EXPOSE 7860

# ONE worker + threads: login sessions and the data lock live inside a single process.
# Several workers would randomly log users out and could corrupt data.json.
CMD ["gunicorn", "-w", "1", "--threads", "4", "--timeout", "120", "-b", "0.0.0.0:7860", "app:app"]
