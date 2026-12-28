# spamcam

A changing illustration of the view west from Mount Hamilton, looking across the Santa Clara Valley to San Francisco Bay.

[Open the wall display](https://emilyliepold.com/spamcam/) · [Latest 4K illustration](https://emilyliepold.com/spamcam/latest.jpg)

[![Illustrated view of the hills and valley from Mount Hamilton](https://emilyliepold.com/spamcam/latest.jpg)](https://emilyliepold.com/spamcam/)

## How it works

Every ten minutes, a scheduled job fetches one frame from [HamCam 1](https://mthamilton.ucolick.org/hamcam/hamcam1.html). Python and Pillow draw the landscape at 5184 × 2916 and downsample it to 3840 × 2160 (4K UHD) for smooth edges.

The ridgelines, roads and cottages have fixed shapes. A thumbnail of the current frame sets the daylight, sky color, haze and valley glow. Local brightness patterns guide the contours of the clouds and the shadow across the meadow. Fixed random seeds keep individual trees and brush marks in place.

The renderer uses the source timestamp and [PyEphem](https://rhodesmill.org/pyephem/quick) to calculate the Sun and Moon offline. It uses the [Shane dome coordinates](https://www.ucolick.org/~plynam/SHANEAO/DOCS/LCH_2_LGS_Registration_Form_V8--UCOLick_2025-01-13.pdf#page=18) as an approximation for the summit. Angles use degrees above the geometric horizon and azimuth clockwise from north. Sine and cosine pairs describe local solar time, lunar elongation and the Sun’s annual ecliptic longitude.

A low western Sun concentrates existing warmth near the horizon. A bright Moon above the horizon can add a cool wash to visible terrain. After dark, measured valley brightness guides individual city lights independently of the diffuse glow. The seasonal grass tint is a small artistic adjustment toward green in spring and gold in autumn. The camera still sets the weather. The annual tint has not been calibrated across seasons.

The estimates can confuse glare, fog and a wet lens. The illustration depends on the camera staying in its current position. It uses no stored photographs or calibration dataset.

## Display it

Open the wall display in a browser. The artwork fills the screen without overlays. It stays anchored at the bottom so the cottages remain in view on wide displays. On screens with a different aspect ratio, the browser crops the sides or the sky. The page checks a small status file every minute and keeps the current picture visible until the next one loads.

To embed just the image on another page, use

```html
<img src="https://emilyliepold.com/spamcam/latest.jpg"
     alt="Illustrated view west from Mount Hamilton" width="3840" height="2160"
     style="width:100%; height:auto">
```

A plain image refreshes on page load. For an always-on screen, use the wall display.

## Run locally

Use Python 3.13 and the pinned dependencies in [requirements.txt](requirements.txt). From the project directory, run

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python refresh.py
.venv/bin/python -m http.server 8099 --bind 127.0.0.1 --directory public
```

Open [the local preview](http://127.0.0.1:8099/). For repeated updates, run `.venv/bin/python refresh.py --watch 600` in a second terminal. Serve only `public/` if hosting the display on a local network.

To render a saved HamCam 1 frame and print the drawing parameters locally, or to run the offline tests, use

```sh
.venv/bin/python spamcam.py Cam1.ts.JPG illustration.jpg
.venv/bin/python -m unittest -v
```

For an offline frame with a known source time, supply an ISO 8601 timestamp with a UTC offset. For example, for a frame taken at 6 p.m. Pacific standard time, run

```sh
.venv/bin/python spamcam.py Cam1.ts.JPG timed.jpg --captured-at 2026-01-15T18:00:00-08:00
```

Omitting the timestamp preserves the image-only rendering. The renderer never substitutes the computer clock or the file modification time for the observation time.

## Publishing

The [workflow](.github/workflows/pages.yml) deploys to this repository’s own GitHub Pages site on pushes to `main`, on manual runs and at minutes 03, 13, 23, 33, 43 and 53 of each hour. Choose **GitHub Actions** as the Pages source. Forks skip deployment by default.

The job stages exactly three files. `index.html` is the viewer, `latest.jpg` is the drawing and `status.json` contains only the status and UTC timestamps. The source time comes from the camera server’s `Last-Modified` header. The camera JPEG stays in memory. Refreshes create no Git commits. For timeouts, broken connections and selected temporary HTTP errors, the refresh retries at most twice, waiting 2 seconds and then 4 seconds. Rate limits and responses with a Retry-After header wait for the next scheduled refresh. A failed refresh stops before deployment so the last successful site stays up.

GitHub may [delay or skip scheduled runs](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule) and disables schedules after 60 days without activity in a public repository.

## Credit

Independent project. Camera imagery [© UC Regents/Lick Observatory](https://publications.ucolick.org/photo/permissions.html). Visit [Lick Observatory’s webcams](https://mthamilton.ucolick.org/hamcam/) for the original views and image-use contact.
