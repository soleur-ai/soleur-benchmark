# Étapes : base -> test (pytest, lancé dans un conteneur) -> runtime (l'application, par défaut).
FROM python:3.12-slim AS base
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY app ./app
COPY config ./config
COPY prompts ./prompts

FROM base AS test
RUN pip install pytest==8.3.4
COPY tests ./tests
COPY scripts/clean_test_campaigns.py ./scripts/
CMD ["python", "-m", "pytest", "-q"]

FROM base AS runtime
# INSTALL_OPENCODE=1 ajoute Node + OpenCode (harnais testé par l'équipe).
# Les paquets des autres harnais (Mistral Vibe, Codex CLI) sont à ajouter ici après validation.
ARG INSTALL_OPENCODE=0
RUN if [ "$INSTALL_OPENCODE" = "1" ]; then \
      apt-get update && apt-get install -y --no-install-recommends nodejs npm ca-certificates \
      && npm install -g opencode-ai \
      && rm -rf /var/lib/apt/lists/*; \
    fi
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
