# SpaceRTL reference image (SC-009). Multi-stage: build tools in stage 1, slim runtime in stage 2.
# Build:  docker build -f docker/Dockerfile -t ghcr.io/<org>/spacertl:1.0.0 .
# Run:    docker run --rm ghcr.io/<org>/spacertl:1.0.0 demo

FROM mambaorg/micromamba:1.5-jammy AS tools
# Stock CLI yosys, Icarus Verilog and Verilator from conda-forge (no C++ plugins, no pyosys).
RUN micromamba install -y -n base -c conda-forge \
        yosys iverilog verilator python=3.13 pip \
    && micromamba clean --all --yes

FROM python:3.13-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --from=tools /opt/conda /opt/conda
ENV PATH=/opt/conda/bin:$PATH
WORKDIR /app
COPY pyproject.toml README.md ./
COPY rtl ./rtl
COPY spacertl ./spacertl
COPY tests ./tests
RUN pip install --no-cache-dir -e .
ENTRYPOINT ["spacertl"]
CMD ["demo"]
