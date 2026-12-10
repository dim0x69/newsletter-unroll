#!/bin/bash
# Fetch every URL in $1 (skipping comments) into $2/NN.out with browser-like headers.
# Prints: NN http_code bytes_downloaded url
set -u
mkdir -p "$2"; i=0
grep -v '^\s*\(#\|$\)' "$1" | while read -r url; do
  i=$((i+1)); n=$(printf %02d $i)
  res=$(curl -sS -L --max-time 25 --http2 --compressed -o "$2/$n.out" -w '%{http_code} %{size_download}' \
    -H 'User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36' \
    -H 'Accept: text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8' \
    -H 'Accept-Language: en-US,en;q=0.9' \
    -H 'sec-ch-ua: "Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"' \
    -H 'sec-ch-ua-mobile: ?0' -H 'sec-ch-ua-platform: "Windows"' \
    -H 'Sec-Fetch-Dest: document' -H 'Sec-Fetch-Mode: navigate' -H 'Sec-Fetch-Site: none' -H 'Sec-Fetch-User: ?1' \
    -H 'Upgrade-Insecure-Requests: 1' "$url" 2>&1)
  echo "$n $res $url"
done
