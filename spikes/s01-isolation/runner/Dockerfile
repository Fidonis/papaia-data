# Runner prototype of the M0 spikes: fixed package set from a hashed lock file,
# no package installer in the final image (spec 13.5), unprivileged user.
FROM python@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b AS build
COPY requirements.lock /tmp/requirements.lock
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir --require-hashes --only-binary=:all: -r /tmp/requirements.lock

FROM python@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b AS runner
COPY --from=build /opt/venv /opt/venv
# Remove every installer: pip of the base image, pip of the venv, ensurepip.
RUN rm -rf /usr/local/lib/python3.12/site-packages/pip /usr/local/lib/python3.12/site-packages/pip-* \
        /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.12 /usr/local/lib/python3.12/ensurepip \
        /opt/venv/lib/python3.12/site-packages/pip /opt/venv/lib/python3.12/site-packages/pip-* \
        /opt/venv/bin/pip /opt/venv/bin/pip3 /opt/venv/bin/pip3.12 \
    # setuid and setgid bits are harmless under no-new-privileges; remove them anyway.
    && find / -xdev -perm /6000 -type f -exec chmod ug-s {} +
# The base image carries the fingerprint of its release key; the runner needs none of its build variables.
ENV GPG_KEY= \
    PYTHON_SHA256= \
    PATH=/opt/venv/bin:/usr/local/bin:/usr/bin:/bin \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
USER 65534:65534
WORKDIR /work
ENTRYPOINT ["python"]

# Self-test image (S1 threshold "test suites of the core libraries green"):
# the runner plus pytest from its own hashed lock file. Never shipped.
FROM python@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b AS selftest-build
COPY requirements-test.lock /tmp/requirements-test.lock
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir --require-hashes --only-binary=:all: -r /tmp/requirements-test.lock

FROM python@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b AS selftest
COPY --from=selftest-build /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:/usr/local/bin:/usr/bin:/bin \
    PYTHONDONTWRITEBYTECODE=1
USER 65534:65534
WORKDIR /tmp
ENTRYPOINT ["python", "-m", "pytest"]
