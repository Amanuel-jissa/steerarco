# syntax=docker/dockerfile:1@sha256:4edf897a3ffa55b89f906fc8cc78afdb3f1834cc9c7083565e611a8a7d5fe99e
FROM node:24.11.1-bookworm-slim@sha256:48abc13a19400ca3985071e287bd405a1d99306770eb81d61202fb6b65cf0b57 AS client
WORKDIR /app/client
COPY client/package.json client/package-lock.json ./
RUN --mount=type=secret,id=proxy_ca,required=true \
    NODE_EXTRA_CA_CERTS=/run/secrets/proxy_ca npm ci --strict-ssl=true
COPY client/ ./
COPY contracts/ /app/contracts/
RUN npm run build

FROM python:3.12.12-slim-bookworm@sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c
ARG STEERARCO_SOURCE_COMMIT=working-tree
LABEL org.opencontainers.image.revision=$STEERARCO_SOURCE_COMMIT
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/backend
WORKDIR /app
COPY requirements.lock ./
RUN --mount=type=secret,id=proxy_ca,required=true \
    PIP_CERT=/run/secrets/proxy_ca pip install --no-cache-dir --require-hashes -r requirements.lock
COPY backend/ backend/
COPY contracts/ contracts/
COPY examples/ examples/
COPY db/ db/
COPY scripts/ scripts/
COPY --from=client /app/client/dist/ client/dist/
RUN chmod -R a+rX /app && mkdir -p /data /fixtures && chown -R 10001:10001 /data /fixtures
USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "steerarco.api"]
