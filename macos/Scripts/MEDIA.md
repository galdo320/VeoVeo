# VeoVeo multimedia sources for macOS

The local VeoVeo preview includes dynamically linked FFmpeg tools and libraries under LGPL 2.1 or later. They use Opus for audio. The program calls the tools as separate processes. This companion archive contains the original sources for FFmpeg 8.1.4, Opus 1.6.1, NASM 2.16.03 and pkgconf 2.5.1. Each source distribution includes its license.

The build script includes the configuration and linking options. It applies the included VeoVeo patch, `ffmpeg-8.1.4-rtsp.patch`, to let the recorder close a stalled stream and finish writing buffered frames. Keep the patch next to the script.

To rebuild on an Apple silicon Mac with Xcode, open Terminal in the extracted `Media` folder. Run the following in a new working directory with no spaces in its path.

```sh
bash build-media.sh downloads build
```

The universal command-line tools and dynamic libraries are under `build/universal`. For the app layout the libraries go under `Contents/Frameworks`. The two executables go under `Contents/MacOS`. Their library search path changes from `@loader_path` to `@executable_path/../Frameworks`. Each shared library uses `@rpath/` plus its filename as its ID and `@loader_path/` for sibling libraries. Sign modified libraries and executables, then the outer copy of the app, before testing your build. The app uses the system frameworks for VideoToolbox and AudioToolbox.

See [FFmpeg licensing](https://ffmpeg.org/legal.html) and the bundled `COPYING.LGPLv2.1` for details. These tools are provided without warranty.
