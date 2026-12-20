# foam-agent: OpenFOAM v2412 + Python app + Claude Code (agent runs on your Claude subscription)
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y curl ca-certificates git python3-venv python3-pip libgl1 libxrender1 libegl1 \
 && curl -s https://dl.openfoam.com/add-debian-repo.sh | bash \
 && apt-get install -y openfoam2412-default && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL https://claude.ai/install.sh | bash
WORKDIR /app
COPY requirements.txt .
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install -q -r requirements.txt
COPY . .
ENV PATH=/opt/venv/bin:/root/.local/bin:$PATH
RUN python make_cases.py
EXPOSE 8501
CMD ["streamlit", "run", "app.py", "--server.port", "8501", "--server.address", "0.0.0.0", "--server.headless", "true"]
