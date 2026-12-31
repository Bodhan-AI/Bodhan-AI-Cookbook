# Bodhan tool server + task agent.  Build:  docker build -t bodhan-tool-agent .
FROM python:3.11-slim

# ffmpeg/ffprobe are required for audio chunking and merging.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml requirements.txt README.md ./
COPY src ./src
RUN pip install --no-cache-dir -r requirements.txt
COPY tests ./tests

# Default: the MCP server over stdio.  Override the module to run the agent:
#   docker run -i --rm --env-file .env bodhan-tool-agent                      # MCP server (stdio)
#   docker run --rm --env-file .env -v "$PWD/inputs:/data/in" -v "$PWD/out:/data/out" \
#       bodhan-tool-agent bodhan_agent --task "..." --files /data/in --out /data/out
ENTRYPOINT ["python", "-m"]
CMD ["bodhan_mcp"]