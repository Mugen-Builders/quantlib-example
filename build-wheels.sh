#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
WHEELS_DIR="$SCRIPT_DIR/wheels"
mkdir -p "$WHEELS_DIR"

# QuantLib C++ version available in Ubuntu jammy's apt repos for riscv64.
# Using apt avoids building the full 5000-file C++ library under QEMU.
# Only the Python SWIG wrapper (~350k lines) is compiled here.
QL_VERSION=1.25

echo "Building riscv64 wheel for QuantLib ${QL_VERSION} into $WHEELS_DIR ..."
echo "NOTE: Compiling the SWIG C++ wrapper under QEMU emulation."
echo "      Expect 2-4 hours."

docker run --rm \
  --platform linux/riscv64 \
  --cpus="$(sysctl -n hw.logicalcpu)" \
  --memory-swap=-1 \
  -e QL_VERSION="${QL_VERSION}" \
  -v "$WHEELS_DIR:/wheels" \
  cartesi/python:3.10-slim-jammy \
  sh -c '
    set -e
    apt-get update -q
    # libquantlib0-dev provides the pre-compiled QuantLib C++ library + quantlib-config
    apt-get install -y --no-install-recommends \
      build-essential libquantlib0-dev swig curl ca-certificates patchelf
    echo "Downloading QuantLib-SWIG ${QL_VERSION} source..."
    curl -fsSL "https://github.com/lballabio/QuantLib-SWIG/archive/refs/tags/QuantLib-SWIG-v${QL_VERSION}.tar.gz" \
      | tar -xz
    echo "Building Python wheel..."
    # The tarball extracts to QuantLib-SWIG-QuantLib-SWIG-v<version>/Python/
    # quantlib.i (lowercase) lives in SWIG/; run swig from Python/ with -I../SWIG
    cd QuantLib-SWIG-QuantLib-SWIG-*/Python
    swig -python -c++ -modern -I../SWIG -outdir QuantLib -o QuantLib/quantlib_wrap.cpp quantlib.i
    OPT="-O0 -g0" CFLAGS="-O0 -g0" CXXFLAGS="-O0 -g0" pip wheel . --no-deps -w /wheels
    echo "Bundling libQuantLib.so.0 into wheel..."
    cd /wheels
    ORIG_WHL=$(ls QuantLib-*.whl)
    python3 -c "import zipfile; z=zipfile.ZipFile('$ORIG_WHL','r'); z.extractall('whl_unpack'); z.close()"
    cp /usr/lib/libQuantLib.so.0 whl_unpack/QuantLib/
    patchelf --set-rpath "\$ORIGIN" whl_unpack/QuantLib/_QuantLib*.so
    rm "$ORIG_WHL"
    python3 -c "
import zipfile, os
with zipfile.ZipFile('$ORIG_WHL', 'w', zipfile.ZIP_DEFLATED) as z:
    for root, dirs, files in os.walk('whl_unpack'):
        for f in files:
            fp = os.path.join(root, f)
            z.write(fp, os.path.relpath(fp, 'whl_unpack'))
"
    rm -rf whl_unpack
    echo "Done. Wheels:"
    ls /wheels
  '

echo "Wheel build complete. Files in $WHEELS_DIR:"
ls "$WHEELS_DIR"
