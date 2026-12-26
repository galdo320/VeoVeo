#!/bin/bash
# Only the build host needs a test encoder. No user's camera frames or
# microphone audio go into the test pattern. A quiet calibration signal lets
# the trial check decoded PCM as well as packet counts. The player stays muted.
set -euo pipefail
mkdir -p "$1"
i=0
for fx in null hflip vflip hflip,vflip; do
  ffmpeg -loglevel error -nostdin -f lavfi -i testsrc2=size=2688x1520:rate=20 \
    -f lavfi -i "sine=frequency=$((600+i*75)):sample_rate=48000,volume=0.08" \
    -t 8 -vf "$fx" -threads:v 1 -bitexact \
    -c:v libx264 -profile:v high -level 5.0 -preset veryfast -pix_fmt yuv420p \
    -b:v 2600k -maxrate 3000k -bufsize 3000k -g 40 -bf 0 -sc_threshold 0 \
    -c:a aac -b:a 64k -movflags +faststart -map_metadata -1 -y "$1/$i.mp4"
  i=$((i+1))
done
