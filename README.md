> 本插件源码维护在 [VoidInTheShell/solwind](https://github.com/VoidInTheShell/solwind) 的 `adapters/hermes/wechat_onebot/` 目录。
> 独立仓库 [solwind-adapter-hermes](https://github.com/VoidInTheShell/solwind-adapter-hermes) 仅在每次正式版发布时自动镜像同步，问题反馈与修改请提交到主仓库。

# Hermes 微信插件

支持 Hermes **>=0.22.5**；平台名 `wechat_onebot`，与 QQ 和 iLink `weixin` 独立。
从 SolWind Release notes 复制发布 tag 对应的 **40 位提交 SHA**，替换下面占位符：

```sh
hermes plugins install VoidInTheShell/solwind#adapters/hermes/wechat_onebot --ref <commit-sha> --yes-deps --enable
# 升级：换成新版本 SHA
hermes plugins install VoidInTheShell/solwind#adapters/hermes/wechat_onebot --force --ref <new-commit-sha> --yes-deps --enable
hermes plugins list
```

使用 `install --enable`，不要再单独运行 `hermes plugins enable`，后者会把工具集加入每个平台。
不要使用 `hermes plugins update`：v0.22.5 子目录重装在无交互模式下拒绝依赖同意，且子目录的 `check-updates` 会报告 provenance drift。
不要使用 tree URL 或 `@tag`；`--ref` 必须是提交 SHA。

按 [SETUP.md](SETUP.md) 写入所属 profile 的 `config.yaml` 和 `.env`，然后 `hermes gateway restart`（容器部署用正常的容器重启方式）。
若工具泄漏到其他平台，对每个受影响平台执行 `hermes tools disable wechat_onebot --platform <p>`；
在微信平台执行 `hermes tools disable qq --platform wechat_onebot`，避免 QQ 工具混入。
支持 `default_platforms` 的 Hermes 会默认只向微信平台开放本工具集；旧版仍需上述按平台关闭操作。

客户端随插件内置在 `_vendor/`，无需单独安装。普通索引依赖由 Hermes PM 管理；若缺失，执行 `hermes pm repair`，再运行 `hermes plugins doctor <installed-plugin-directory> --ci`。
测试、版本矩阵和发布流程见 [统一验证说明](../../README.md)。

## Disclosure

Connects only to the user's configured SolWind endpoint over a persistent WebSocket in the gateway process.
Tools can send images/files, recall own messages and read group history, subject to gateway permissions.
The access token is read through Hermes secret scopes. No telemetry is collected.
