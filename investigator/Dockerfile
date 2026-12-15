# The investigator image.
# Built from the repository root, because the lock file shared by all Python
# projects lives there:  docker build -f investigator/Dockerfile .

FROM python:3.12.15-slim-bookworm

# The uv binary, copied out of its official image
COPY --from=ghcr.io/astral-sh/uv:0.12.24 /uv /usr/local/bin/uv

# The same settings as the services' images (services/orders/Dockerfile)
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /repo

# Dependencies first: uv needs every workspace member's pyproject.toml to
# read the shared lock file, but installs only the investigator's packages
COPY pyproject.toml uv.lock .python-version ./
COPY services/gateway/pyproject.toml services/gateway/
COPY services/orders/pyproject.toml services/orders/
COPY services/mock-bank/pyproject.toml services/mock-bank/
COPY investigator/pyproject.toml investigator/
RUN uv sync --frozen --no-dev --package investigator

# The code last. No tests, and nothing from faults/: the ground truth stays
# out of the investigator's reach (D75)
COPY investigator/app investigator/app

# Run as an ordinary user, not root; /data holds its SQLite file
RUN useradd --system --no-create-home app && mkdir /data && chown app /data
USER app

WORKDIR /repo/investigator
EXPOSE 8100
CMD ["uvicorn", "--factory", "app.api:create", "--host", "0.0.0.0", "--port", "8100"]
