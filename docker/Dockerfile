FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
ENV TZ=Etc/UTC

# Core HDL toolchain + general dev tools.
RUN apt-get update && apt-get install -y --no-install-recommends \
        yosys \
        iverilog \
        verilator \
        gtkwave \
        build-essential \
        git \
        make \
        cmake \
        python3 \
        python3-pip \
        python3-venv \
        vim \
        nano \
        less \
        curl \
        ca-certificates \
        bash-completion \
    && rm -rf /var/lib/apt/lists/*

# Replace Ubuntu 24.04's default 'ubuntu' user (UID 1000) with 'dev'.
RUN userdel -r ubuntu 2>/dev/null || true \
    && useradd -m -s /bin/bash -u 1000 dev \
    && echo 'cd /share' >> /home/dev/.bashrc \
    && echo 'export PS1="\[\e[32m\]yosys-dev\[\e[0m\]:\w$ "' >> /home/dev/.bashrc

# prjbureau (ATF15xx open-source tooling) is a repo, not a pip package.
# Clone it to /opt/prjbureau; only Python dep is `bitarray`, in a venv.
RUN git clone --depth 1 https://github.com/whitequark/prjbureau.git /opt/prjbureau \
    && python3 -m venv /opt/prjbureau-venv \
    && /opt/prjbureau-venv/bin/pip install --no-cache-dir bitarray

# z3 for the open-source `atf-fit` CPLD fitter (synth/atf-fit/fit.py). fit.py is
# invoked as plain `python3` (see synth/atf-fit/README.md), which PATH (below)
# resolves to the prjbureau venv — so z3 must live in that venv, alongside
# prjbureau's own bitarray. Adding it here does not affect `pb`/prjbureau.
#
# PINNED on purpose. z3 chooses the fitter's macrocell placement, so an
# unannounced solver upgrade could change the bitstream a design assembles to.
RUN /opt/prjbureau-venv/bin/pip install --no-cache-dir z3-solver==5.0.0.0

# Fail the BUILD if the toolchain is not actually usable, rather than letting a
# missing dependency surface later in the middle of someone's `make`.
RUN set -e; \
    yosys -V; iverilog -V >/dev/null; \
    /opt/prjbureau-venv/bin/python3 -c "import bitarray, z3; \
        print('bitarray', bitarray.__version__, '/ z3', z3.get_version_string())"

# Convenience wrapper:
#   pb <script> <args>           -> run a prjbureau util (e.g. `pb fusecli ...`)
RUN printf '#!/bin/bash\nif [ $# -lt 1 ]; then echo "usage: pb <util> [args...]   (e.g. pb fuseconv in.jed out.svf)"; exit 1; fi\nscript="$1"; shift\nPYTHONPATH=/opt/prjbureau exec /opt/prjbureau-venv/bin/python3 -m util."$script" "$@"\n' \
        > /usr/local/bin/pb \
 && chmod +x /usr/local/bin/pb

ENV PYTHONPATH=/opt/prjbureau \
    PATH="/opt/prjbureau-venv/bin:${PATH}"

WORKDIR /share
USER dev

CMD ["sleep", "infinity"]
