# Open WebUI in front of TabbyAPI

We run Open WebUI as a rootless Podman container on the same machine with host networking so it reaches TabbyAPI on `127.0.0.1`. Replace `<tabby-api-key>` with the `api_key` from `tabbyAPI/api_tokens.yml` (if you run TabbyAPI via `container/run.sh`, auth is off, so any placeholder string such as `none` works).

```bash
podman run -d --name open-webui --network host --restart unless-stopped \
  -v open-webui:/app/backend/data \
  -e HOST=127.0.0.1 -e PORT=3080 \
  -e OPENAI_API_BASE_URL=http://127.0.0.1:8096/v1 \
  -e OPENAI_API_KEY=<tabby-api-key> \
  -e ENABLE_OLLAMA_API=false \
  -e WEBUI_NAME="EXL3 on 9070 XT" \
  ghcr.io/open-webui/open-webui:main
```

Open `http://127.0.0.1:3080` and create the admin account.

To reach Open WebUI from other devices on a tailnet, set `HOST` to the machine's Tailscale IP (`tailscale ip -4`). If you also bind TabbyAPI to that IP (`network.host` in `tabbyAPI/config.yml` or `serve/config.inkling.yml`), update `OPENAI_API_BASE_URL` to match because TabbyAPI will stop listening on `127.0.0.1`.

`--restart unless-stopped` only restarts the container while Podman is running. Neither TabbyAPI nor Open WebUI starts on boot in our setup. Use a systemd user unit or `podman generate systemd` if you want autostart.

## Suggested chat settings (Qwen3.8-27B)

For hard reasoning questions on Qwen3.8-27B, set `reasoning_effort` to `medium` and use the anti-spiral system prompt from [`notes/measurements.md`](../notes/measurements.md#recommended-request-settings) (per chat or in the model's advanced parameters). On GPQA Diamond, that eliminated every thinking spiral that hit the 30k token cap and ran faster at equal or better accuracy.

For the hardest questions, `xhigh` with the same prompt and a larger `max_tokens` (60k) answered more right (28 versus 9 to 12 on the 48 GPQA Diamond questions `medium` missed), at about 5x the thinking time. Neither setting is our Open WebUI default yet.
