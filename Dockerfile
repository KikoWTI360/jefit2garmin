FROM python:3.13-slim

WORKDIR /app
COPY packaging/requirements.txt packaging/
COPY pyproject.toml LICENSE README.md ./
COPY src src
# requirements.txt only sets the versions here; it also lists build tools that aren't needed
RUN pip install --no-cache-dir --constraint packaging/requirements.txt .
COPY docker/scheduler.sh /usr/local/bin/scheduler

# Settings come from the environment; everything that must last is in the volume /app/userdata
ENV PYTHONUNBUFFERED=1 HOME=/tmp
VOLUME /app/userdata
ENTRYPOINT ["jefit2garmin"]
