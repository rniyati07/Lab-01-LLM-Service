
# Lightweight Python base image
FROM python:3.11-slim

# Application environment configuration
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Set working directory
WORKDIR /app

# Install pinned production dependencies
COPY requirements.txt .

RUN python -m pip install --no-cache-dir -r requirements.txt

# Create a non-root application user
RUN useradd --create-home --uid 10001 appuser

# Copy application source code
COPY app/ ./app/
COPY main.py .

# M2 - Prebuilt RAG index
COPY data/parsed/chunks.json ./data/parsed/
COPY data/parsed/vectors.npy ./data/parsed/
COPY data/parsed/manifest.json ./data/parsed/

# Run the application as a non-root user
USER appuser

# Application port
EXPOSE 8000

# Start the FastAPI application
CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
