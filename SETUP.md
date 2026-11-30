# Enable WeChat (OneBot) in an existing Hermes deployment

This is a separate platform, `wechat_onebot`, displayed as **WeChat (OneBot)**.
The solwind peer must report `platform=wechat`. Existing QQ and `weixin`
configurations can coexist with it.

1. Install and enable the plugin:

   ```sh
   hermes plugins install VoidInTheShell/solwind#adapters/hermes/wechat_onebot --ref <commit-sha> --yes-deps --enable
   # Upgrade with a new 40-character commit SHA:
   hermes plugins install VoidInTheShell/solwind#adapters/hermes/wechat_onebot --force --ref <new-commit-sha> --yes-deps --enable
   ```

   Replace SHA placeholders with the commit from SolWind Release notes. Use
   `install --enable`, never a separate `plugins enable` (it adds tools to every
   platform). Do not use `plugins update`, tree URLs or `@tag`; see [README.md](README.md).
   If tools leaked, run `hermes tools disable wechat_onebot --platform <p>` for
   each affected platform, and `hermes tools disable qq --platform wechat_onebot`.
   Use `hermes plugins list` to check the installed key.

2. The client is bundled in `_vendor/`; no separate client install or Python
   path configuration is needed. Hermes PM installs the bounded index packages
   in `python_dependencies`. If dependencies need repair, run:

   ```sh
   hermes pm repair
   hermes plugins doctor
   ```

3. Put the endpoint's secret in the owning Hermes profile's `.env`:

   ```dotenv
   WECHAT_ONEBOT_ACCESS_TOKEN=replace-with-endpoint-token
   WECHAT_ONEBOT_ALLOWED_USERS=wxid_fixture_operator
   ```

   Add this platform to that profile's `config.yaml`:

   ```yaml
   platforms:
     wechat_onebot:
       enabled: true
       extra:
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
   API/event role. Non-loopback targets require `wss://` and a TLS listener/proxy;
   the `ws://` example applies to a loopback target. Prefer forward mode for a
   shared Docker network without TLS. The host must be reachable from solwind (container service
   names work only on a shared network). Hermes is the listener in this mode.
   The default bind is loopback; the example deliberately binds all interfaces.

   Alternatively create a solwind **wsServer** endpoint, then configure Hermes:

   ```yaml
   platforms:
     wechat_onebot:
       enabled: true
       extra:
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
   from that capability response. Select toolset `wechat_onebot` only for the `wechat_onebot` platform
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

Use the shared CI runner against a disposable framework checkout (see adapters/README.md):

```sh
ADAPTER_PYTHON=3.14 bash adapters/test-adapter.sh hermes <temporary-framework> <temporary-venv>
hermes plugins doctor <installed-plugin-directory>
```

The tests use in-process WS/HTTP peers, temporary state and synthetic identities.
No real account, bot or gateway is needed. Real solwind interoperability, installed
container/service onboarding and end-to-end LLM tool exposure require deployment
acceptance; they are not established by these fake-peer tests.
