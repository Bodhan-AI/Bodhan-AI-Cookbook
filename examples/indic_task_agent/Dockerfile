FROM python:3.12-slim

# ffmpeg/ffprobe for audio and video handling. (imageio-ffmpeg also bundles an
# ffmpeg binary, so pip-only installs work too; the system one adds ffprobe.)
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml requirements.txt README.md ./
COPY src ./src
RUN pip install --no-cache-dir -r requirements.txt

# Results are cached here so reruns never repeat paid calls; mount it as a volume to keep it.
ENV BODHAN_CACHE_DIR=/cache
VOLUME ["/cache"]

# Agent:  docker run --env-file .env -v $PWD/in:/in -v $PWD/out:/out indic-task-agent --task "..." --files /in --out /out
# Server: docker run -i --env-file .env --entrypoint python indic-task-agent -m bodhan_mcp
ENTRYPOINT ["python", "-m", "bodhan_agent"]
