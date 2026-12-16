FROM python:3.12-slim

LABEL maintainer="RAHUL-DevelopeRR"
LABEL description="Astra Player - Headless AI subtitle generation mode"

# -- System dependencies --
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libsndfile1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# -- Python dependencies (cached layer) --
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# -- Application code --
COPY . .
RUN pip install --no-deps .

# -- Default: run headless batch subtitle generator --
ENTRYPOINT ["python", "-m", "astra_player.batch"]
