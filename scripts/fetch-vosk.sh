#!/usr/bin/env bash
# Download the voice-control assets into stitches/static/vosk/ (git-ignored):
#   - vosk-browser 0.0.8: Vosk speech recognition compiled to WebAssembly (Apache-2.0)
#   - vosk-model-small-en-us-0.15: a 40 MB English model (Apache-2.0)
# Both downloads are checked against pinned checksums before anything is installed.
set -euo pipefail

LIB_URL="https://registry.npmjs.org/vosk-browser/-/vosk-browser-0.0.8.tgz"
# sha512 as published in the npm registry for this exact tarball
LIB_SHA512_B64="df9MuChirUGKxP/+4k8tBV6hJOic8IRdJXv64+ET0Ue5CddOzLZINiHOWCka765gBzHJWNtQKgaYakS0FXZIJA=="

MODEL_URL="https://ccoreilly.github.io/vosk-browser/models/vosk-model-small-en-us-0.15.tar.gz"
# pinned on first download (the vosk-browser project's own repack of the official model)
MODEL_SHA256="f0b24bb92a48ca575b6a96500d6b543f0f079c573dfe85bbe16001fc0404e1d8"

dest="$(cd "$(dirname "$0")/.." && pwd)/stitches/static/vosk"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$dest"

echo "Downloading vosk-browser..."
curl -fsSL -o "$tmp/lib.tgz" "$LIB_URL"
got="$(openssl dgst -sha512 -binary "$tmp/lib.tgz" | base64 -w0)"
[ "$got" = "$LIB_SHA512_B64" ] || { echo "vosk-browser checksum mismatch, refusing to install" >&2; exit 1; }
# extract exactly one named member, nothing else
tar -xzf "$tmp/lib.tgz" -C "$tmp" package/dist/vosk.js
install -m 644 "$tmp/package/dist/vosk.js" "$dest/vosk.js"

model_file="$dest/vosk-model-small-en-us-0.15.tar.gz"
if [ -f "$model_file" ] && [ "$(sha256sum "$model_file" | cut -d' ' -f1)" = "$MODEL_SHA256" ]; then
  echo "Model already present and verified."
else
  echo "Downloading speech model (40 MB)..."
  curl -fsSL -o "$tmp/model.tar.gz" "$MODEL_URL"
  [ "$(sha256sum "$tmp/model.tar.gz" | cut -d' ' -f1)" = "$MODEL_SHA256" ] \
    || { echo "model checksum mismatch, refusing to install" >&2; exit 1; }
  install -m 644 "$tmp/model.tar.gz" "$model_file"
fi

cat > "$dest/NOTICE.txt" <<EOF
vosk.js            vosk-browser 0.0.8, Apache-2.0, https://github.com/ccoreilly/vosk-browser
vosk-model-*.tar.gz  Vosk small English model 0.15, Apache-2.0, https://alphacephei.com/vosk/models
Fetched by scripts/fetch-vosk.sh; not part of this repository.
EOF
echo "Done: $dest"
