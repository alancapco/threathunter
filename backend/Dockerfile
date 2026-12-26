FROM python:3.11-slim

WORKDIR /app

# Install dependencies
COPY backend/requirements.txt backend/requirements.lock ./
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY backend/app ./app
COPY backend/main.py ./

# Copy frontend static files
COPY frontend/dist ./frontend/dist

# Expose API port
EXPOSE 8088

# Run API server (bind to all interfaces for container networking)
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8088"]
