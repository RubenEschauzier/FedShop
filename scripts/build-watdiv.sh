#!/usr/bin/env bash
# Build the WatDiv generator, with a patch that makes its output reproducible.
set -euo pipefail

patch="$(cd "$(dirname "$0")" && pwd)/watdiv-seed.patch"
cd "$(dirname "$0")/../generators/watdiv"
# Skip the patch if it is already applied
if ! git apply --reverse --check "$patch" 2>/dev/null; then
    git apply "$patch"
fi
# Boost 1.83 and later need the extra include
make rebuild CFLAGS="-std=c++17 -Wall -include boost/filesystem/fstream.hpp"
ls -l bin/Release/watdiv
