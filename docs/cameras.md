<div align="center">

# Cameras

[Docs](README.md) · [Printers](printers.md) · **Cameras** · [Monitoring](monitoring.md) · [Notifications](notifications.md) · [Training frames](feedback.md) · [Hardware](hardware.md) · [Deployment](deployment.md) · [API & MCP](api.md) · [Plugins](plugins.md) · [Writing plugins](plugin-development.md) · [Architecture](architecture.md) · [Troubleshooting](troubleshooting.md)

</div>

If your printer has a built-in camera, check Printer cams first. PrintGuard may have already added it.

- [Camera sources](#camera-sources)
- [Printer cameras](#printer-cameras)
- [Stream URLs](#stream-urls)
- [Cameras plugged into the hub](#cameras-plugged-into-the-hub)
- [This browser](#this-browser)
- [After a camera is added](#after-a-camera-is-added)

## Camera sources

Open Cameras and click + Add for a stream, USB webcam or browser camera.

| Source | What it is | Keeps watching when all browsers are closed |
|---|---|---|
| **Printer cameras** | A webcam exposed by a registered printer | Yes |
| **Stream URL** | An RTSP, RTMP, HTTP/MJPEG or WHEP feed | Yes |
| **This machine** | A USB camera plugged straight into the hub machine | Yes |
| **This browser** | The camera on the phone or laptop currently viewing the dashboard | Only while that tab stays open |

You can use the same camera on several monitors. Add it once. PrintGuard checks for duplicate devices and URLs, including cameras you've already added by hand.

Changing the case, credentials, default port, trailing slash or query order won't create a second camera. PrintGuard recognises equivalent addresses such as `127.1` and `127.0.0.1`. A USB camera you added by hand keeps its Remove button if you later list it in Compose.

## Printer cameras

PrintGuard checks for webcams when it first connects to each printer. If you plug one in later, click Refresh on the Printer cams tab. This leaves working streams and cameras without a monitor alone.

If a webcam won't open, PrintGuard skips it and shows a warning. Click Refresh once it's reachable. OctoPrint and Moonraker can return an empty list on error, so you may see no cameras and no warning. Check [how PrintGuard finds the webcam address](printers.md#where-a-printers-webcam-is-read-from).

A printer camera stays in the list until you remove its printer. You can't remove it separately. See [which printers provide a webcam](printers.md#supported-print-services).

## Stream URLs

Paste the camera's stream URL. PrintGuard uses MediaMTX for RTSP, RTMP and WHEP. It reads MJPEG directly and converts it to H.264 for the dashboard. If that conversion fails, detection can still use the original frames.

| Scheme | Typical source |
|---|---|
| `rtsp://`, `rtsps://` | IP cameras and most NVRs |
| `rtmp://` | Cameras and encoders serving RTMP |
| `http://`, `https://` | MJPEG feeds like `http://<host>/webcam/?action=stream` from mjpg-streamer or Crowsnest. Any URL whose path ends in `/whep` is pulled as WHEP |
| `whep://`, `wheps://` | WebRTC sources with a WHEP endpoint, such as go2rtc at `whep://<host>:1984/api/webrtc?src=<stream>` |

Cameras that use custom WebRTC signalling (like camera-streamer or stock Creality feeds) don't expose a WHEP endpoint. Use their MJPEG URL instead, or put [go2rtc](https://github.com/AlexxIT/go2rtc) in front of them.

The hub needs to reach the camera. In Docker, `localhost` means the container itself. See [networking caveats](printers.md#networking-caveats) for cameras on the host.

### Cameras that push video to PrintGuard

1. Send RTSP to port `8554` or RTMP to `1935` on the hub. In Docker, [publish the port](deployment.md#what-listens-where) you're using. The default Compose file only publishes `8554` for video.
2. Add the stream by URL, for example `rtsp://localhost:8554/<path>`. Use `localhost` on a Docker bridge network so the container recognises its own stream.

Pushed streams don't appear in the picker. You can also use [`POST /cameras/discover`](api.md#rest-api) to list paths you haven't added yet.

### If the camera won't connect

PrintGuard waits up to 25 seconds for the first frame before saving a stream. If you see `no frames from camera`, check the reason beside it. PrintGuard removes credentials from the message. `no decoder for this stream` usually means the URL returned a web page or image.

If MediaMTX rejects the address, you'll see `PrintGuard can't use that address` and the reason. Saved cameras retry automatically when offline. If the URL changes, remove the camera and add it again.

## Cameras plugged into the hub

In the desktop app, choose This machine. Windows numbers identical cameras `(1)` and `(2)`. A camera saved by name in 2.5.0 counts as the first. On macOS you can only use the first camera of each model because PrintGuard opens it by name.

In Docker, pass the webcam through to the container. PrintGuard adds it automatically. Run `ls /dev/v4l/by-id/` on the host and use the device's stable path in your Compose file.

```yaml
    devices:
      - /dev/v4l/by-id/usb-046d_HD_Pro_Webcam_C920_A1B2C3-video-index0:/dev/nozzle-cam
```

You can rename the camera on the Cameras page. To add another, add its `devices:` entry and run `docker compose up -d`.

- To remove a camera, delete its entry and recreate the container with `docker compose up -d`. You can then click Remove in PrintGuard.
- If a listed webcam is unplugged, Docker may refuse to start. If it starts, PrintGuard marks the camera offline and keeps its name, crop and settings. Plug it back in and restart the container.

If you'd rather add passed-in cameras manually instead of auto-registering them, set `PRINTGUARD_CAMERAS=off` in your environment. Any cameras that were auto-registered previously are cleared on the next start (unless their device was missing at the time).

## This browser

Open the dashboard on a spare phone or laptop, add a camera and choose This browser. Leave the tab open. It streams video to the hub and reconnects if the hub restarts. In the desktop app, use This machine instead.

If the browser only records VP8, detection still works. The dashboard needs H.264 for live video. Try Chrome, Edge or Safari if the preview is blank.

> [!IMPORTANT]
> Browsers only allow camera access on secure origins, so this requires serving your hub over HTTPS or opening it on `localhost`. [Deployment](deployment.md) covers HTTPS with Tailscale or a Cloudflare Tunnel.

## After a camera is added

Name the camera, [crop the picture](monitoring.md#tuning-the-camera) around your print bed and link it to a monitor.

![A camera open on the Cameras page, with its name, brightness, contrast, sharpness, detection rate and rotation](assets/camera-editor.png)

PrintGuard stops decoding video after about 10 seconds if nobody's viewing the feed and no monitor is watching it. Opening the feed or starting detection wakes it up. A [build plate photo](feedback.md#build-plate-photos) can also wake the camera briefly.
