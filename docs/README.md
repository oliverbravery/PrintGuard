<div align="center">

# PrintGuard documentation

**Docs** · [Printers](printers.md) · [Cameras](cameras.md) · [Monitoring](monitoring.md) · [Notifications](notifications.md) · [Training frames](feedback.md) · [Hardware](hardware.md) · [Deployment](deployment.md) · [API & MCP](api.md) · [Plugins](plugins.md) · [Writing plugins](plugin-development.md) · [Architecture](architecture.md) · [Troubleshooting](troubleshooting.md)

</div>

[Install PrintGuard](../README.md#quick-start), then [add a camera](cameras.md) and [set up a monitor](monitoring.md). You can link a printer later if you want PrintGuard to pause or cancel failed prints.

| Page | Read this if you want to |
|---|---|
| [Printers](printers.md) | Connect OctoPrint, Klipper, Creality, Elegoo, FlashForge, Prusa, Bambu Lab or Ultimaker, send prints or control temperatures |
| [Cameras](cameras.md) | Add a printer webcam, stream URL, USB webcam or your phone/laptop camera |
| [Monitoring](monitoring.md) | Decide when a score should trigger an alert and check what caused a false alarm |
| [Notifications](notifications.md) | Get a snapshot on your phone, check alerts with a second model or adjust the delay for camera warnings |
| [Training frames](feedback.md) | Share labelled frames after a print to help train future models, and see exactly what's sent |
| [Hardware](hardware.md) | Pick between the Standard, Light and Legacy models, choose an image tag or enable GPU/NPU acceleration |
| [Deployment](deployment.md) | Access your hub safely from outside your home network, harden it or back up its data |
| [API & MCP](api.md) | Connect Home Assistant over MQTT, or control PrintGuard from a script or AI agent with scoped tokens |
| [Plugins](plugins.md) | Install a plugin and check what it can access |
| [Writing plugins](plugin-development.md) | Build your own plugin and submit it to the catalogue |
| [Architecture](architecture.md) | See how the engine, hub and dashboard fit together before changing the code |
| [Troubleshooting](troubleshooting.md) | Fix a dead feed, a failing printer connection or a port conflict |
| [Contributing](../CONTRIBUTING.md) | Set up a local dev environment, run tests or add a new printer or alert channel |

## The hub and the dashboard

The hub is the server that watches your prints. It runs in Docker or in the desktop app. The dashboard is the page you open in your browser to see the cameras and change settings.

A monitor tells PrintGuard which camera to watch and what to do if it spots a failure. Each monitor has its own settings.

If you use Docker Compose, put the options from the `docker run` examples in [docker-compose.yaml](../docker-compose.yaml).
