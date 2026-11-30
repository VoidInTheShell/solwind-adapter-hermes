# D2 verification report

Historical report. D4 supersedes dependency installation below: the client now
ships in `_vendor/`, and Hermes PM installs bounded index dependencies. Follow
[SETUP.md](SETUP.md) for current installation and [D4 verification](../../VERIFICATION.md).

Implementation commit: `7eb25218b3` (`feat: add dedicated solwind WeChat OneBot platform plugin`).
The subsequent test/documentation commit is recorded in the worker completion receipt.

## Executed

- `HERMES_PYTHON="$PWD/.venv/bin/python" scripts/run_tests.sh tests/plugins/platforms/wechat_onebot/test_adapter.py -q`
  - Original implementation: `Summary: 1 files, 15 tests passed, 0 failed` (1.6 seconds).
- `.venv/bin/python scripts/check --staged`
  - `scripts/check: 14 checks, ok`.
  - `code health: 4 files ... 0 blocking, 0 advisory`.
- With an isolated temporary Hermes home:
  `.venv/bin/python -m hermes_cli.main plugins validate plugins/platforms/wechat_onebot`
  - `Validation passed.`
  - Warning: direct Git URL dependencies are not managed by normal plugin PM sync.
- Isolated `plugins show platforms/wechat_onebot` resolved the bundled plugin and key.

The test interpreter was built through `pm.build_env --group dev --group test`.
The client was built separately through `pm.build_env --requirements` from the pinned Git dependency,
then exposed through a worktree-local `.pth` file in the disposable test environment.
A combined requirements environment was attempted but its resolver found an existing
`browser-harness` / Pillow version conflict; the independently provisioned locked test environment
and pinned client environment were used for the passing tests instead.

## Behavior checked

Both real client WS modes against synthetic in-process peers; reverse token/path refusals;
native wxid/room/message mapping; default group mention filtering; missing-native-ID rejection;
outbound reply/at/text segments; stable keys for repeated business requests;
`1504/inflight` status polling and `1504/needs_review` non-retryable uncertainty without resend;
capability removal disabling tools; profile tool-state isolation;
native group-history output and numeric action-only recall mapping; local file base64 and filename
handling; inbound image/voice/file from fake `/media/` HTTP URLs; native admin policy; invalid config.

Review simplification: capability checks live in `tools.py` for agent tool exposure only.
Adapter sends and inbound/outbound reply/mention/ID resolution call the shared client
without checking advertisements. Regression cases cover absent/empty capabilities,
successful text and captioned-media calls, actual gateway `1404` propagation, and
a subsequent successful send on the same connection.
The review rerun reported `Summary: 1 files, 17 tests passed, 0 failed` (1.5 seconds).

The coordinator resolved the task's naming conflict: Hermes registry/config key is
`wechat_onebot`, display `WeChat (OneBot)`, gateway identity remains `wechat`.
No core or existing platform files were changed.

## Deployment enablement

Follow [SETUP.md](SETUP.md) in order:

1. Apply the plugin to the existing Hermes checkout and enable `platforms/wechat_onebot`.
2. Use the bundled client; run `hermes pm repair` if ordinary dependencies need repair.
3. Set profile-scoped `WECHAT_ONEBOT_ACCESS_TOKEN`, native `allowed_users`, native
   `allow_admin_from` / `group_allow_admin_from`, and optional native `allowed_groups`.
4. Default reverse mode: Hermes listens on `127.0.0.1:8644/wechat/ws`; choose a reachable
   bind for containers/remote peers, and configure solwind **wsClient** with URL
   `ws://<Hermes-host>:8644/wechat/ws`, matching token, Universal API/event role.
5. Alternative forward mode: solwind **wsServer** supplies the URL, Hermes sets
   `mode: forward`, `url: ws://<solwind-host>:<port>/<endpoint-path>`, matching token.
6. Restart the existing service, check connection logs, and enable `wechat_onebot` in
   `hermes tools` for new sessions as needed; capabilities gate the four named WeChat tools.

## Not verified

No real solwind endpoint, account, deployed container, live message or end-to-end LLM tool
session was used. Installed deployment onboarding remains an acceptance task.
Proactive sends without a native reply anchor must supply and persist `metadata.request_id`
for process-level retry safety. Agent send tools require that ID explicitly.
This historical run predates the bundled-client installation described in SETUP.md.
