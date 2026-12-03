#!/bin/sh
# build.py → PDF 인쇄 → final/에 한글 이름으로 복사
set -e
cd "$(dirname "$0")"
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
python3 build.py
"$CHROME" --headless=new --disable-gpu --no-pdf-header-footer \
  --print-to-pdf="out/channels-meeting.pdf" "file://$PWD/out/channels-meeting.html" 2>/dev/null
cp out/channels-meeting.pdf "../../final/경쟁사-채널-조사와-봇-적용-방안.pdf"
ls -la out/channels-meeting.pdf "../../final/경쟁사-채널-조사와-봇-적용-방안.pdf"
