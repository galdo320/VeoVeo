# Working on VeoVeo

Use a clean checkout and disposable data. Keep your working recorder, recordings and configuration outside the source tree. The application runs in Linux containers. Development tests use POSIX, Python 3.12, OpenSSL, FFmpeg with libx264 and libopus, FFprobe and NumPy. The distribution tests also use PyYAML.

~~~sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install numpy==2.2.6 PyYAML
python3 -B -m unittest discover -s testlab -q
python3 -B -m testlab.rtsp_smoke
VEO_CHANNEL=preview python3 -B -m testlab.update_lab
VEO_CHANNEL=preview python3 -B -m testlab.update_lab --fail-worker
python3 -B tools/release.py
~~~

The last command writes platform ZIPs, a standalone Synology setup assistant and the offline demo under `outputs/`. No publisher key is required to build a first-install kit. [Update packaging](docs/UPDATES.md) is separate.

## Browser checks

Run the JavaScript tests with Node.js and the standalone appearance test with Playwright Chromium. The theme test uses a temporary HLS stream and checks rendered colors, synchronized controls, simulated browser overrides and uninterrupted playback on both engines. The touch test uses Playwright WebKit and the offline demo from the build above.

~~~sh
node --test testlab/*.test.js
python3 -B -m testlab.browser_appearance
python3 -B -m testlab.browser_theme
VEOVEO_TEST_WEBKIT=1 python3 -B -m testlab.browser_theme
python3 -B -m testlab.browser_touch
~~~

Install Playwright, WebKit and Chrome for the browser tests. Point `VEO_TEST_MEDIAMTX` at a local MediaMTX executable compatible with the included configuration. Run the commands below with Chrome, then repeat with `VEOVEO_TEST_WEBKIT=1` in the environment.

~~~sh
python3 -B -m testlab.browser_first_run
python3 -B -m testlab.browser_synology
python3 -B -m testlab.browser_updates
python3 -B -m testlab.browser_setup
python3 -B -m testlab.browser_mobile07
python3 -B -m testlab.browser_management
python3 -B -m testlab.browser_clock
python3 -B -m testlab.browser_setup_backdrop
python3 -B -m testlab.browser_order
python3 -B -m testlab.browser_wall
python3 -B -m testlab.browser_event_groups
python3 -B -m testlab.browser_layouts
python3 -B -m testlab.browser_controls
python3 -B -m testlab.browser_realtime
python3 -B -m testlab.browser_rtc_grid
~~~

## Reports and changes

Describe the host OS, browser, camera model, stream codec and steps to reproduce. Use fictitious camera names and remove credentials, camera addresses, screenshots of private footage, setup codes and identifying logs. Use isolated sample data for tests. Avoid breaking existing recordings or changing retention during unrelated upgrades.

Keep user-facing English and Spanish labels in sync. Add regression coverage for fixes and document platform limits. The project roadmap is in [ROADMAP.md](ROADMAP.md).
