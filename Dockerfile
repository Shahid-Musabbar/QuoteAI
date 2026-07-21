FROM python:3.11-slim

WORKDIR /app

# System deps: none currently required by requirements.txt (kept minimal).

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# COPY agents.py main.py ./
COPY . .

EXPOSE 8000

# OPENAI_API_KEY (and any other secrets) must be supplied at runtime,
# e.g. `docker run --env-file .env ...` — never baked into the image.
# CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
CMD uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}