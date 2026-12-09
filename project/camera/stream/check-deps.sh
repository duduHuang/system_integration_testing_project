#!/bin/sh
## @brief Verify Python and GStreamer elements needed for camera streaming.
## @details Only inspects tools and plugins; exits nonzero when the common
## elements are missing or when neither JPEG encoder path is available.
## Reports which encoder paths (nvjpeg hardware, software CPU) can be used.
## Does not open cameras or verify their capture modes or access permissions.
set -eu
for tool in python3 gst-launch-1.0 gst-inspect-1.0; do
    command -v "$tool" >/dev/null 2>&1 || {
        echo "Missing $tool. See README.md for installation." >&2
        exit 1
    }
done
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' || {
    echo 'Python 3.9 or newer is required.' >&2
    exit 1
}
for element in v4l2src queue multipartmux fdsink; do
    gst-inspect-1.0 "$element" >/dev/null 2>&1 || {
        echo "Missing GStreamer element: $element" >&2
        exit 1
    }
done
has() { gst-inspect-1.0 "$1" >/dev/null 2>&1; }
paths=''
if has nvvidconv && has nvjpegenc; then paths="$paths nvjpeg"; fi
if has videoconvert && has jpegenc; then paths="$paths software"; fi
[ -n "$paths" ] || {
    echo 'No JPEG encoder path: need nvvidconv+nvjpegenc or videoconvert+jpegenc.' >&2
    exit 1
}
case "$paths" in
    *nvjpeg*) ;;
    *) echo 'Warning: nvvidconv/nvjpegenc missing (package nvidia-l4t-gstreamer, see README.md); run with --encoder software.' >&2 ;;
esac
echo "Dependencies OK; encoders:$paths"
