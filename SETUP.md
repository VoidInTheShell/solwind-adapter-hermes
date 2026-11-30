# Enable WeChat (OneBot) in an existing Hermes deployment

This is a separate platform, `wechat_onebot`, displayed as **WeChat (OneBot)**.
The solwind peer must report `platform=wechat`. Existing QQ and `weixin`
configurations can coexist with it.

1. Install from SolWind with `hermes plugins install VoidInTheShell/solwind#adapters/hermes/wechat_onebot`. Run `hermes plugins list` and enable the installed key if needed. The source-deployment paths below must be replaced with the installed user plugin directory.

2. Prepare the pinned client dependency **in the interpreter that runs Hermes**.
   Hermes currently warns that direct Git URL dependencies are not installed by
   its normal plugin PM sync. Do not assume enabling the plugin installs it.
   The plugin declares its pin in both `plugin.yaml` and `requirements.txt`.
   A PM-only development/source-deployment recipe is below (run at checkout root;
   `HERMES_PYTHON` must point to that deployment's existing interpreter):

   ```sh
   "$HERMES_PYTHON" -m pm.build_env \
     --out plugins/platforms/wechat_onebot/.client-runtime \
     --requirements plugins/platforms/wechat_onebot/requirements.txt
   "$HERMES_PYTHON" -c 'import site; from pathlib import Path; root=Path("plugins/platforms/wechat_onebot/.client-runtime"); paths=list(root.glob("lib/python*/site-packages"))+list(root.glob("Lib/site-packages")); assert len(paths)==1; Path(site.getsitepackages()[0],"wechat-onebot-client.pth").write_text(str(paths[0].resolve())+"\n")'
   "$HERMES_PYTHON" -c 'import wechat_onebot_client; print(wechat_onebot_client.__file__)'
   ```

   This adds the plugin-owned dependency environment to Hermes' interpreter search
   path, without copying the library. Recreate that path file after replacing the
   Hermes environment. Container deployments must include both directories in the
   image/mounts with the same absolute paths; this recipe is not a packaged-image
   installer. The library requires Python >=3.11, websockets >=15,<17 and httpx
   >=0.27,<1. No live deployment installation was performed for this change.

3. Put the endpoint's secret in the owning Hermes profile's `.env`:

   ```dotenv
   WECHAT_ONEBOT_ACCESS_TOKEN=replace-with-endpoint-token
   ```

   Add this platform to that profile's `config.yaml`:

   ```yaml
   platforms:
     wechat_onebot:
       enabled: true
       mode: reverse
       host: 0.0.0.0
       port: 8644
       path: /wechat/ws
       require_mention: true
       allowed_groups: ["example@chatroom"]
       allowed_users: ["wxid_operator"]
       allow_admin_from: ["wxid_operator"]
       group_allow_admin_from: ["wxid_operator"]
       max_media_bytes: 33554432
   ```

   All user/admin/room lists contain **native strings**, never mapped numbers.
   `allowed_groups: []` imposes no additional room filter. `allowed_users` is
   handled by Hermes' existing authorization layer, including its default-deny /
   pairing behavior when no user list is set. Admin lists control slash-command
   permissions separately from intake authorization. DM and group admin lists
   are independent. `WECHAT_ONEBOT_ALLOWED_USERS` is the optional comma-separated
   environment equivalent; `WECHAT_ONEBOT_ALLOW_ALL_USERS` uses Hermes' standard
   allow-all behavior. Keep policy in YAML for profile-scoped configuration.

4. In solwind, create a dedicated **wsClient** endpoint. Set its URL to
   `ws://<Hermes-host>:8644/wechat/ws`, use the same access token and Universal
   API/event role. The host must be reachable from solwind (container service
   names work only on a shared network). Hermes is the listener in this mode.
   The default bind is loopback; the example deliberately binds all interfaces.

   Alternatively create a solwind **wsServer** endpoint, then configure Hermes:

   ```yaml
   platforms:
     wechat_onebot:
       enabled: true
       mode: forward
       url: ws://solwind-host:PORT/ENDPOINT_PATH
       require_mention: true
       allowed_users: ["wxid_operator"]
       allow_admin_from: ["wxid_operator"]
       group_allow_admin_from: ["wxid_operator"]
   ```

   Use the actual URL/path from the solwind endpoint and the matching token.
   Hermes is the client in this mode; reverse host/port/path settings are unused.
   The shared library owns authentication, reconnection and platform validation.
   Port `0` is permitted for automated tests; use a fixed port operationally.

5. Restart the existing gateway with its normal service/container mechanism.
   After the peer connects, the client queries `get_version_info` and
   `wechat_get_capabilities`. Optional tools become available for new sessions
   from that capability response. Enable toolset `wechat_onebot` in `hermes tools`
   if it is not already selected. The plugin provides `wechat_send_image`,
   `wechat_send_file`, `wechat_group_history`, and `wechat_recall`.
   No QQ tools or raw action pass-through are registered.
   Capability discovery controls agent tool exposure only. Adapter sends, media,
   replies, mentions and ID resolution call the gateway directly; an unsupported
   operation returns the gateway/library error (such as `1404`) for that call.

6. Confirm Hermes reports the separate platform and check logs for peer failures.
   In a separately authorized acceptance run, verify a DM and an explicitly
   mentioned group message. Groups default to mention-only; set
   `require_mention: false` only when replies to ordinary group messages are wanted.

Inbound media is downloaded through the shared client's gateway media URLs,
bounded by `max_media_bytes`, and cached using Hermes' profile-aware helpers.
Voice is already transcoded by solwind. An unavailable segment is skipped without
discarding the rest of the message. Local outbound files are encoded as base64
so solwind does not need access to Hermes' filesystem. The gateway owns native
text/mention/reply/media splitting.

Agent media tools require a stable `request_id`; reuse it verbatim for the same
business send. Adapter callers can supply `metadata.request_id`; text replies
otherwise derive it from the native reply anchor and payload. Unanchored proactive
sends without metadata have only invocation-scoped keys. For process-level retry
safety, proactive callers must persist and reuse `metadata.request_id`.
`1504/inflight` is polled by the library; `needs_review` is reported as uncertain,
non-retryable. Never generate a new key to retry an uncertain send. Confirmed
sends mean upstream acceptance, not proof of recipient delivery.

## Verification

Use the framework runner, with the pinned client importable in its interpreter:

```sh
HERMES_PYTHON=/path/to/test/python scripts/run_tests.sh tests/plugins/platforms/wechat_onebot/test_adapter.py -q
python scripts/check --staged
hermes plugins validate plugins/platforms/wechat_onebot
```

The tests use in-process WS/HTTP peers, temporary state and synthetic identities.
No real account, bot or gateway is needed. Real solwind interoperability, installed
container/service onboarding and end-to-end LLM tool exposure require deployment
acceptance; they are not established by these fake-peer tests.
