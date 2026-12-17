#!/bin/sh
# Download a male English Piper voice ("Ryan", high quality) for the video narration.
# The voice is licensed CC BY-NC-SA 4.0 (non-commercial); it is not part of this repo.
set -eu
dest="${SHEALTH_HOME:-$(dirname "$0")/../data}/voices"
mkdir -p "$dest"
curl -fL https://github.com/rhasspy/piper/releases/download/v0.0.2/voice-en-us-ryan-high.tar.gz | tar xz -C "$dest"
echo "Voice saved in $dest"
